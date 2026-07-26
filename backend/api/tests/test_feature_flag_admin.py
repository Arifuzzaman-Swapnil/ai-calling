"""
Phase 3, P3-02 — the staff surface behind /ops/flags.

Three gaps the census found in the pre-P3 API, all closed here:
  * no way to create a USER-scoped row, though the resolver has always ranked user > tenant,
  * no `updated_by`, so "who changed this" needed a fragile audit-feed join, and
  * no DELETE, so `set_flag`'s upsert meant a row could never return to its code default.
Plus the reason requirement, which was client-side only and therefore not a control.
"""
from django.test import TestCase
from django.urls import reverse

from api.tests.factories import auth_client, make_lead, make_staff, make_tenant, make_user
from tenants import flags
from tenants.models import AuditLog, FeatureFlag


class FlagWriteTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.url = reverse("admin-flags")
        self.staff = make_staff("flag-staff")
        self.client_ = auth_client(self.staff)
        self.tenant = make_tenant("flag-tenant")

    def _post(self, **body):
        return self.client_.post(self.url, body, format="json")

    def test_reason_is_enforced_server_side(self):
        """Client-side-only enforcement is a convention, not a control."""
        resp = self._post(key="outbound_calls", enabled=False)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "reason_required")
        self.assertFalse(FeatureFlag.objects.exists())

        # `confirm` too: a global disable of a high-blast key needs the typed key (S8).
        resp = self._post(key="outbound_calls", enabled=False, note="carrier incident",
                          confirm="outbound_calls")
        self.assertEqual(resp.status_code, 200)

    def test_whitespace_only_reason_is_rejected(self):
        self.assertEqual(self._post(key="messaging", enabled=False, note="   ").status_code, 400)

    def test_updated_by_is_recorded_on_the_row(self):
        self._post(key="messaging", enabled=False, note="spam wave", confirm="messaging")
        row = FeatureFlag.objects.get(key="messaging")
        self.assertEqual(row.updated_by, self.staff)
        self.assertEqual(self.client_.get(self.url).json()["flags"][0]["updated_by"],
                         self.staff.email)

    def test_user_scope_round_trips(self):
        target = make_user("flag-target")
        resp = self._post(key="outbound_calls", enabled=False, note="testing",
                          user_email=target.email)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["scope"], "user")
        row = FeatureFlag.objects.get(key="outbound_calls")
        self.assertEqual(row.user, target)

    def test_unknown_user_is_404(self):
        resp = self._post(key="outbound_calls", enabled=False, note="x",
                          user_email="nobody@example.test")
        self.assertEqual(resp.status_code, 404)

    def test_tenant_scope_round_trips(self):
        resp = self._post(key="calendar_writes", enabled=False, note="google outage",
                          tenant_slug=self.tenant.slug)
        self.assertEqual(resp.json()["scope"], "tenant")

    def test_rollout_percent_is_validated(self):
        self.assertEqual(self._post(key="k", enabled=True, note="n",
                                    rollout_percent=150).status_code, 400)
        self.assertEqual(self._post(key="k", enabled=True, note="n",
                                    rollout_percent="abc").status_code, 400)
        self.assertEqual(self._post(key="k", enabled=True, note="n",
                                    rollout_percent=25).status_code, 200)

    def test_every_write_is_audited_with_its_scope(self):
        self._post(key="messaging", enabled=False, note="spam wave", confirm="messaging")
        entry = AuditLog.objects.get(action="flag.set")
        self.assertEqual(entry.metadata["key"], "messaging")
        self.assertEqual(entry.metadata["scope"], "global")
        self.assertEqual(entry.metadata["note"], "spam wave")


class HighBlastConfirmationTests(TestCase):
    """Phase 3 remediation S8 — a platform-wide kill of a high-blast key needs the key typed.

    The reason requirement above is not a confirmation: it asks WHY, not WHETHER you meant
    it. The dashboard had two write paths into this endpoint and only one of them showed a
    typed dialog, so the guarantee could not live in the UI. It lives here now, which is
    also what makes it true for curl.
    """

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.url = reverse("admin-flags")
        self.client_ = auth_client(make_staff("blast-staff"))
        self.tenant = make_tenant("blast-tenant")

    def _post(self, **body):
        return self.client_.post(self.url, body, format="json")

    def test_global_disable_of_a_high_blast_key_requires_the_typed_key(self):
        resp = self._post(key="outbound_calls", enabled=False, note="incident")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "confirmation_required")
        self.assertFalse(FeatureFlag.objects.exists())

        resp = self._post(key="outbound_calls", enabled=False, note="incident",
                          confirm="outbound_calls")
        self.assertEqual(resp.status_code, 200)

    def test_a_wrong_confirmation_is_rejected(self):
        resp = self._post(key="messaging", enabled=False, note="x", confirm="outbound_calls")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(FeatureFlag.objects.exists())

    def test_a_tenant_scoped_disable_needs_no_confirmation(self):
        """Narrow on purpose — a prompt on every routine action is a prompt nobody reads."""
        resp = self._post(key="outbound_calls", enabled=False, note="noisy tenant",
                          tenant_slug=self.tenant.slug)
        self.assertEqual(resp.status_code, 200)

    def test_enabling_needs_no_confirmation(self):
        """Restoring service during an incident must not need ceremony."""
        self.assertEqual(
            self._post(key="outbound_calls", enabled=True, note="restored").status_code, 200)

    def test_a_low_blast_key_needs_no_confirmation(self):
        self.assertEqual(
            self._post(key="sample_twiml", enabled=False, note="tidy").status_code, 200)

    def test_every_high_blast_key_is_covered(self):
        for key in ("outbound_calls", "inbound_calls", "messaging", "sms", "email",
                    "provider:twilio", "provider:telnyx", "function_endpoints"):
            with self.subTest(key=key):
                FeatureFlag.objects.all().delete()
                self.assertEqual(self._post(key=key, enabled=False, note="x").status_code, 400)
                self.assertEqual(
                    self._post(key=key, enabled=False, note="x", confirm=key).status_code, 200)


class FlagDeleteTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.client_ = auth_client(make_staff("flag-del-staff"))
        self.row = flags.set_flag("outbound_calls", False, note="incident")
        flags.clear_cache()

    def url(self):
        return reverse("admin-flag-delete", args=[self.row.id])

    def test_delete_requires_the_key_as_confirmation(self):
        self.assertEqual(self.client_.delete(self.url(), {}, format="json").status_code, 400)
        self.assertEqual(
            self.client_.delete(self.url(), {"confirm": "wrong"}, format="json").status_code, 400)
        self.assertTrue(FeatureFlag.objects.filter(pk=self.row.pk).exists())

    def test_delete_returns_the_key_to_its_code_default(self):
        # With the row present the kill switch holds…
        flags.clear_cache()
        self.assertFalse(flags.is_enabled("outbound_calls"))

        resp = self.client_.delete(self.url(), {"confirm": "outbound_calls"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(FeatureFlag.objects.filter(pk=self.row.pk).exists())

        # …and with it gone the key falls back to the default (True), which is the whole
        # point: an override must be reversible, not just flippable.
        flags.clear_cache()
        self.assertTrue(flags.is_enabled("outbound_calls"))

    def test_delete_is_audited(self):
        self.client_.delete(self.url(), {"confirm": "outbound_calls"}, format="json")
        entry = AuditLog.objects.filter(action="flag.delete").latest("created_at")
        self.assertEqual(entry.metadata["key"], "outbound_calls")
        self.assertEqual(entry.metadata["scope"], "global")

    def test_delete_missing_row_is_404(self):
        resp = self.client_.delete(reverse("admin-flag-delete", args=[999999]),
                                   {"confirm": "x"}, format="json")
        self.assertEqual(resp.status_code, 404)


class MessagingChannelSplitTests(TestCase):
    """Phase 3, P3-02: SMS and email became independently killable, with `messaging`
    retained as the outer switch.

    The compatibility guarantee is the point: an operator who already has a
    `messaging=false` row deployed must keep getting the old behaviour. A split that
    silently stops honouring an existing kill switch is worse than not splitting.
    """

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("chan")
        self.lead = make_lead(self.tenant, 1)

    def _can(self):
        from crm.utils.consent import can_email, can_sms

        return can_sms(self.lead)[0], can_email(self.lead)[0]

    def test_both_channels_open_by_default(self):
        self.assertEqual(self._can(), (True, True))

    def test_legacy_messaging_row_still_stops_both(self):
        """The backward-compatibility assertion. This is what makes the split safe."""
        flags.set_flag("messaging", False, note="legacy kill")
        flags.clear_cache()
        self.assertEqual(self._can(), (False, False))

    def test_sms_can_be_stopped_without_stopping_email(self):
        flags.set_flag("sms", False, note="carrier incident")
        flags.clear_cache()
        self.assertEqual(self._can(), (False, True))

    def test_email_can_be_stopped_without_stopping_sms(self):
        flags.set_flag("email", False, note="smtp incident")
        flags.clear_cache()
        self.assertEqual(self._can(), (True, False))

    def test_the_outer_switch_wins_over_an_enabled_channel(self):
        """messaging=false must beat sms=true — otherwise the outer kill is not a kill."""
        flags.set_flag("messaging", False, note="all stop")
        flags.set_flag("sms", True, note="explicitly on")
        flags.clear_cache()
        self.assertEqual(self._can()[0], False)

    def test_the_refusal_reason_names_the_channel(self):
        from crm.utils.consent import can_sms

        flags.set_flag("sms", False, note="x")
        flags.clear_cache()
        self.assertIn("SMS", can_sms(self.lead)[1])

    def test_emergency_stop_still_beats_everything(self):
        """Compliance layering: the platform stop gates every key except itself."""
        flags.set_flag(flags.EMERGENCY_STOP, True, note="drill")
        flags.clear_cache()
        self.assertEqual(self._can(), (False, False))


class FlagAuthorizationTests(TestCase):
    """P3-02: 'prevent tenant admins from changing platform-wide flags'."""

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.row = flags.set_flag("messaging", False, note="x")
        flags.clear_cache()

    def test_non_staff_cannot_read_write_or_delete(self):
        client = auth_client(make_user("flag-pleb"))
        self.assertEqual(client.get(reverse("admin-flags")).status_code, 403)
        self.assertEqual(
            client.post(reverse("admin-flags"), {"key": "messaging", "enabled": True,
                                                 "note": "n"}, format="json").status_code, 403)
        self.assertEqual(
            client.delete(reverse("admin-flag-delete", args=[self.row.id]),
                          {"confirm": "messaging"}, format="json").status_code, 403)

    def test_anonymous_is_rejected(self):
        self.assertIn(self.client.get(reverse("admin-flags")).status_code, (401, 403))
