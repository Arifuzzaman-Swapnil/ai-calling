"""
Phase 2 (2G) feature-flag / kill-switch tests: resolver precedence, emergency stop,
chokepoint enforcement (calls, messaging, functions, scheduler), tenant suspension (#5),
SMS suppression, and the audited staff API.
"""
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from crm.models import Lead, SuppressedNumber
from crm.utils.consent import can_call, can_email, can_sms
from tenants import flags
from tenants.models import AuditLog, FeatureFlag, Tenant


def _tenant(slug, **over):
    from django.contrib.auth.models import User

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    defaults = dict(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)
    defaults.update(over)
    return Tenant.objects.create(**defaults)


def _lead(tenant, n, **over):
    defaults = dict(tenant=tenant, phone=f"+1555050{n:04d}", voice_consent=True,
                    sms_consent=True, email_consent=True, email=f"l{n}@t.com",
                    timezone="America/New_York")
    defaults.update(over)
    return Lead.objects.create(**defaults)


class FlagResolverTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.tenant = _tenant("fl")

    def tearDown(self):
        flags.clear_cache()

    def test_default_on_with_no_rows(self):
        self.assertTrue(flags.is_enabled("outbound_calls", tenant=self.tenant))

    def test_global_off_row_wins(self):
        FeatureFlag.objects.create(key="outbound_calls", enabled=False)
        flags.clear_cache()
        self.assertFalse(flags.is_enabled("outbound_calls", tenant=self.tenant))

    def test_tenant_row_beats_global(self):
        FeatureFlag.objects.create(key="outbound_calls", enabled=False)
        FeatureFlag.objects.create(key="outbound_calls", tenant=self.tenant, enabled=True)
        flags.clear_cache()
        self.assertTrue(flags.is_enabled("outbound_calls", tenant=self.tenant))
        self.assertFalse(flags.is_enabled("outbound_calls"))  # other scopes stay off

    def test_environment_scoped_row_ignored_in_other_env(self):
        FeatureFlag.objects.create(key="outbound_calls", enabled=False,
                                   environment="production")
        flags.clear_cache()
        # Test env is "local" → the production-only row must not apply.
        self.assertTrue(flags.is_enabled("outbound_calls", tenant=self.tenant))

    def test_emergency_stop_kills_every_key(self):
        FeatureFlag.objects.create(key=flags.EMERGENCY_STOP, enabled=True)
        flags.clear_cache()
        self.assertFalse(flags.is_enabled("outbound_calls", tenant=self.tenant))
        self.assertFalse(flags.is_enabled("messaging"))
        self.assertFalse(flags.is_enabled("recording_ingestion"))

    def test_rollout_percent_is_stable_and_bounded(self):
        FeatureFlag.objects.create(key="outbound_calls", enabled=True, rollout_percent=0)
        flags.clear_cache()
        self.assertFalse(flags.is_enabled("outbound_calls", tenant=self.tenant))
        FeatureFlag.objects.all().update(rollout_percent=100)
        flags.clear_cache()
        self.assertTrue(flags.is_enabled("outbound_calls", tenant=self.tenant))

    def test_set_flag_is_audited(self):
        flags.set_flag("messaging", False, note="incident")
        self.assertTrue(AuditLog.objects.filter(action="flag.set").exists())
        flags.clear_cache()
        self.assertFalse(flags.is_enabled("messaging"))


class ChokepointEnforcementTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.tenant = _tenant("choke")
        self.lead = _lead(self.tenant, 1)

    def tearDown(self):
        flags.clear_cache()

    def test_outbound_calls_kill_blocks_can_call(self):
        ok, _ = can_call(self.lead)
        self.assertTrue(ok)
        flags.set_flag("outbound_calls", False)
        ok, reason = can_call(self.lead)
        self.assertFalse(ok)
        self.assertIn("disabled by operator", reason)

    def test_messaging_kill_blocks_sms_and_email(self):
        flags.set_flag("messaging", False)
        self.assertFalse(can_sms(self.lead)[0])
        self.assertFalse(can_email(self.lead)[0])

    def test_suspended_tenant_cannot_call_or_message(self):
        self.tenant.status = Tenant.Status.SUSPENDED
        self.tenant.save(update_fields=["status"])
        self.assertFalse(can_call(self.lead)[0])
        self.assertFalse(can_sms(self.lead)[0])
        self.assertFalse(can_email(self.lead)[0])

    def test_suppressed_number_blocks_sms_too(self):
        import hashlib

        SuppressedNumber.objects.create(
            tenant=self.tenant, phone_hash=hashlib.sha256(self.lead.phone.encode()).hexdigest())
        self.assertFalse(can_call(self.lead)[0])
        self.assertFalse(can_sms(self.lead)[0])

    def test_provider_kill_blocks_dispatch(self):
        from crm.services.retell import trigger_outbound_call

        flags.set_flag("provider:twilio", False)
        with mock.patch("django.conf.settings.VOICE", {"PROVIDER": "twilio"}):
            result = trigger_outbound_call(self.lead)
        self.assertFalse(result["started"])
        self.assertIn("disabled by operator", result["reason"])

    def test_function_endpoints_kill_401s_fn_views(self):
        flags.set_flag("function_endpoints", False)
        resp = APIClient().post("/api/functions/check-availability", {}, format="json")
        self.assertEqual(resp.status_code, 401)

    def test_auto_retries_kill_stops_the_sweep(self):
        from django.utils import timezone

        from crm.services import scheduler

        Lead.objects.filter(pk=self.lead.pk).update(next_retry_at=timezone.now())
        flags.set_flag("auto_retries", False)
        with mock.patch("crm.services.retell.trigger_outbound_call") as m:
            dialed = scheduler._run_due_retries(timezone.now())
        self.assertEqual(dialed, 0)
        m.assert_not_called()

    def test_suspended_tenant_dashboard_403(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        self.tenant.status = Tenant.Status.SUSPENDED
        self.tenant.save(update_fields=["status"])
        client = APIClient()
        token = RefreshToken.for_user(self.tenant.owner).access_token
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        resp = client.get("/api/leads")
        self.assertEqual(resp.status_code, 403)


class StaffFlagApiTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        from django.contrib.auth.models import User

        self.staff = User.objects.create_user(username="ops", password="x", is_staff=True)
        self.client_api = APIClient()
        self.client_api.force_authenticate(self.staff)

    def tearDown(self):
        flags.clear_cache()

    def test_post_flag_and_list(self):
        # `confirm` is required for a platform-wide disable of a high-blast key (S8).
        resp = self.client_api.post("/api/admin/flags",
                                    {"key": "messaging", "enabled": False, "note": "drill",
                                     "confirm": "messaging"},
                                    format="json")
        self.assertEqual(resp.status_code, 200)
        listing = self.client_api.get("/api/admin/flags").json()["flags"]
        self.assertTrue(any(f["key"] == "messaging" and f["enabled"] is False
                            for f in listing))
        self.assertFalse(flags.is_enabled("messaging"))

    def test_suppress_number_add_and_remove(self):
        from crm.utils.dedupe import phone_hash

        t = _tenant("supp")
        resp = self.client_api.post("/api/admin/suppress-number",
                                    {"phone": "+15550509999", "tenant_slug": "supp"},
                                    format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(SuppressedNumber.is_suppressed("+15550509999", tenant=t))
        # Phase 3, P3-03: removal now requires the row's 12-char hash prefix as `confirm`
        # (un-suppressing is the higher-risk direction — it puts a number back in service).
        resp = self.client_api.delete("/api/admin/suppress-number",
                                      {"phone": "+15550509999", "tenant_slug": "supp",
                                       "confirm": phone_hash("+15550509999")[:12]},
                                      format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(SuppressedNumber.is_suppressed("+15550509999", tenant=t))

    def test_non_staff_cannot_flip_flags(self):
        from django.contrib.auth.models import User

        user = User.objects.create_user(username="pleb", password="x")
        client = APIClient()
        client.force_authenticate(user)
        resp = client.post("/api/admin/flags", {"key": "messaging", "enabled": False},
                           format="json")
        self.assertEqual(resp.status_code, 403)
