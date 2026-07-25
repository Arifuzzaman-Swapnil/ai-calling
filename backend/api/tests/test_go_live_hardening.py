"""Tier 0 go-live hardening (Phase 2): booking double-book guard, compliance disclosure,
calling-window tz safety, billing authz, and webhook replay freshness."""
import base64
from datetime import datetime, timedelta, timezone as pytz
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from crm.models import Appointment, EventType, Lead
from tenants.models import Subscription, Tenant, TenantConfig, TenantMembership

User = get_user_model()


def _auth(user):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {str(RefreshToken.for_user(user).access_token)}")
    return c


class BookingDoubleBookGuardTests(TestCase):
    """T0.2 — the DB unique constraint closes the empty-slot race a row lock can't cover."""

    def setUp(self):
        u = User.objects.create_user(username="bk@t.com", email="bk@t.com", password="x")
        self.tenant = Tenant.objects.create(owner=u, name="BK", slug="bk")
        self.lead = Lead.objects.create(tenant=self.tenant, first_name="A", phone="+15550100001",
                                        voice_consent=True)
        self.slot = datetime(2027, 3, 10, 17, 0, tzinfo=pytz.utc)

    def _book(self, is_test=False):
        return Appointment.objects.create(
            tenant=self.tenant, lead=self.lead, event_type=EventType.BUYER,
            start_time=self.slot, status="booked", is_test=is_test)

    def test_same_slot_twice_is_blocked(self):
        self._book()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._book()

    def test_test_booking_does_not_block_slot(self):
        self._book(is_test=True)
        self._book(is_test=True)  # test bookings excluded from the partial constraint → both allowed

    def test_rebook_allowed_after_cancel(self):
        a1 = self._book()
        a1.status = "cancelled"
        a1.save(update_fields=["status"])
        a2 = self._book()  # cancelled row leaves the partial index → slot is free again
        self.assertNotEqual(a1.id, a2.id)


class DisclosureTests(TestCase):
    """T0.1 — every call opens with a recording + AI-identity disclosure (default or custom)."""

    def setUp(self):
        u = User.objects.create_user(username="dis@t.com", email="dis@t.com", password="x")
        self.tenant = Tenant.objects.create(owner=u, name="Dis", slug="dis")
        self.cfg = TenantConfig.objects.create(tenant=self.tenant, business_name="Acme")
        self.lead = Lead.objects.create(tenant=self.tenant, first_name="Sam", phone="+15550100002")

    def test_default_disclosure_when_unset(self):
        from voice import tenancy
        g = tenancy.greeting(self.tenant, self.lead, "outbound")
        self.assertIn("recorded", g.lower())
        self.assertIn("ai assistant", g.lower())
        self.assertTrue(g.startswith(tenancy.DEFAULT_DISCLOSURE.split("—")[0].strip()[:10]))

    def test_custom_disclosure_wins_for_recording_wording(self):
        from voice import tenancy
        self.cfg.recording_disclosure = "This call is monitored for quality"
        self.cfg.save(update_fields=["recording_disclosure"])
        g = tenancy.greeting(self.tenant, self.lead, "outbound")
        self.assertIn("monitored for quality", g)

    def test_custom_disclosure_cannot_drop_ai_identity(self):
        """S0-2: a tenant may reword the recording notice, but not silently remove the
        AI-identity disclosure — this test previously asserted the opposite."""
        from voice import tenancy
        self.cfg.recording_disclosure = "This call is monitored for quality"
        self.cfg.save(update_fields=["recording_disclosure"])
        g = tenancy.greeting(self.tenant, self.lead, "outbound")
        self.assertIn("ai assistant", g.lower())

    def test_custom_disclosure_that_already_names_ai_is_not_duplicated(self):
        from voice import tenancy
        self.cfg.recording_disclosure = "Heads up: recorded call with a virtual assistant"
        self.cfg.save(update_fields=["recording_disclosure"])
        g = tenancy.greeting(self.tenant, self.lead, "outbound")
        self.assertIn("virtual assistant", g)
        self.assertNotIn(tenancy.AI_IDENTITY_NOTICE, g)


@override_settings(CALL_WINDOW_START_HOUR=9, CALL_WINDOW_END_HOUR=20)
class CallingWindowTests(TestCase):
    """T0.7 — an unknown timezone is treated conservatively, never assumed Eastern.
    (The dev .env opens the window to 0-24; pin 9-20 here to exercise the boundary logic.)"""

    def setUp(self):
        u = User.objects.create_user(username="cw@t.com", email="cw@t.com", password="x")
        self.tenant = Tenant.objects.create(owner=u, name="CW", slug="cw")
        # +1-000 area code won't infer a tz; no explicit lead.timezone
        self.lead = Lead.objects.create(tenant=self.tenant, first_name="U", phone="+10000000000")

    def _at(self, utc_dt):
        return mock.patch("crm.utils.hours.dj_tz.now", return_value=utc_dt)

    def test_unknown_tz_blocked_when_too_early_in_the_west(self):
        from crm.utils.hours import is_within_calling_window
        # 14:00 UTC in winter → 09:00 ET (ok) but 06:00 PT (too early) → conservative block
        with self._at(datetime(2027, 1, 15, 14, 0, tzinfo=pytz.utc)):
            allowed, reason = is_within_calling_window(self.lead)
        self.assertFalse(allowed, reason)

    def test_unknown_tz_allowed_when_safe_in_all_zones(self):
        from crm.utils.hours import is_within_calling_window
        # 20:00 UTC in winter → 15:00 ET and 12:00 PT → both inside 9-20 → allowed
        with self._at(datetime(2027, 1, 15, 20, 0, tzinfo=pytz.utc)):
            allowed, reason = is_within_calling_window(self.lead)
        self.assertTrue(allowed, reason)

    def test_known_tz_uses_that_zone(self):
        from crm.utils.hours import is_within_calling_window
        self.lead.timezone = "America/Los_Angeles"
        # 18:00 UTC winter → 10:00 PT (in window) even though it's early elsewhere
        with self._at(datetime(2027, 1, 15, 18, 0, tzinfo=pytz.utc)):
            allowed, reason = is_within_calling_window(self.lead)
        self.assertTrue(allowed, reason)


class BillingAuthzTests(TestCase):
    """T0.5 — only owner/admin can touch billing; a member is refused (403)."""

    def setUp(self):
        self.owner = User.objects.create_user(username="own@t.com", email="own@t.com", password="x")
        self.tenant = Tenant.objects.create(owner=self.owner, name="Bill", slug="bill")
        TenantMembership.objects.create(tenant=self.tenant, user=self.owner,
                                        role=TenantMembership.Role.OWNER)
        TenantConfig.objects.create(tenant=self.tenant)
        Subscription.objects.create(tenant=self.tenant, plan=Subscription.Plan.FREE,
                                    status=Subscription.Status.TRIALING)
        self.member = User.objects.create_user(username="mem@t.com", email="mem@t.com", password="x")
        TenantMembership.objects.create(tenant=self.tenant, user=self.member,
                                        role=TenantMembership.Role.MEMBER)

    def test_member_cannot_open_checkout(self):
        resp = _auth(self.member).post("/api/billing/checkout", {"price_id": "price_x"}, format="json")
        self.assertEqual(resp.status_code, 403)

    def test_anonymous_cannot_open_checkout(self):
        resp = APIClient().post("/api/billing/checkout", {"price_id": "price_x"}, format="json")
        self.assertIn(resp.status_code, (401, 403))

    def test_authz_gate_owner_yes_member_no(self):
        # Test the permission gate directly (avoids round-tripping a 500 through Django's DEBUG
        # error page, which trips a Python-3.14/Django-5.0 template bug — the T4.1 upgrade issue).
        from rest_framework.test import APIRequestFactory

        from tenants.permissions import IsTenantAdmin
        req = APIRequestFactory().post("/api/billing/checkout")
        req.user = self.owner
        self.assertTrue(IsTenantAdmin().has_permission(req, None))
        req.user = self.member
        self.assertFalse(IsTenantAdmin().has_permission(req, None))


class QuotaGateTests(TestCase):
    """T1.6 — outbound calls/SMS are gated by the tenant's monthly plan limits + subscription state."""

    def setUp(self):
        u = User.objects.create_user(username="q@t.com", email="q@t.com", password="x")
        self.tenant = Tenant.objects.create(owner=u, name="Q", slug="q-quota")
        TenantConfig.objects.create(tenant=self.tenant)
        self.sub = Subscription.objects.create(
            tenant=self.tenant, plan=Subscription.Plan.FREE,
            status=Subscription.Status.ACTIVE, monthly_call_minutes=10, monthly_sms=5)

    def test_call_allowed_under_limit(self):
        from tenants.usage import within_call_quota
        ok, _ = within_call_quota(self.tenant)
        self.assertTrue(ok)

    def test_call_blocked_over_limit(self):
        from tenants import usage
        usage.record(self.tenant, "call_minutes", 10)  # hit the 10-min cap
        ok, reason = usage.within_call_quota(self.tenant)
        self.assertFalse(ok, reason)

    def test_call_blocked_when_past_due(self):
        from tenants.usage import within_call_quota
        self.sub.status = Subscription.Status.PAST_DUE
        self.sub.save(update_fields=["status"])
        ok, reason = within_call_quota(self.tenant)
        self.assertFalse(ok, reason)

    def test_sms_blocked_over_limit(self):
        from tenants import usage
        usage.record(self.tenant, "sms", 5)
        ok, reason = usage.within_sms_quota(self.tenant)
        self.assertFalse(ok, reason)


class TelnyxWebhookFreshnessTests(TestCase):
    """T0.4 — a validly-signed webhook older than the tolerance window is rejected (replay guard)."""

    def _signed_request(self, ts):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        priv = Ed25519PrivateKey.generate()
        pub = priv.public_key()
        from cryptography.hazmat.primitives import serialization
        pub_raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        body = b'{"data":{"event_type":"call.hangup"}}'
        sig = priv.sign(f"{ts}|".encode() + body)
        req = RequestFactory().post("/api/webhooks/telnyx", data=body, content_type="application/json")
        req.META["HTTP_TELNYX_SIGNATURE_ED25519"] = base64.b64encode(sig).decode()
        req.META["HTTP_TELNYX_TIMESTAMP"] = str(ts)
        return req, base64.b64encode(pub_raw).decode()

    def test_fresh_signature_accepted(self):
        from api.auth import verify_telnyx_webhook
        import time
        req, pub_b64 = self._signed_request(int(time.time()))
        with override_settings(TELNYX={"PUBLIC_KEY": pub_b64, "WEBHOOK_TOLERANCE_SEC": 300}):
            self.assertTrue(verify_telnyx_webhook(req))

    def test_old_signature_rejected(self):
        from api.auth import verify_telnyx_webhook
        import time
        req, pub_b64 = self._signed_request(int(time.time()) - 3600)  # 1h old
        with override_settings(TELNYX={"PUBLIC_KEY": pub_b64, "WEBHOOK_TOLERANCE_SEC": 300}):
            self.assertFalse(verify_telnyx_webhook(req))
