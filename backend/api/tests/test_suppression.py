"""
Phase 3, P3-03 — platform-wide number suppression.

Two halves:
  * enforcement — a `SuppressedNumber` row with `tenant=NULL` is the platform-wide list the
    operator dashboard writes to; before this phase `is_suppressed` filtered `tenant=tenant`,
    so a global row matched nothing and every tenant kept dialing the number.
  * the staff API behind the dashboard — list/search/check/remove, with the PII rules
    (never the raw number, never the full hash) asserted on the wire.
"""
from django.test import TestCase
from django.urls import reverse

from api.tests.factories import auth_client, make_lead, make_staff, make_tenant, make_user
from crm.models import SuppressedNumber
from crm.utils.consent import can_call, can_email, can_sms
from crm.utils.dedupe import phone_hash
from tenants import flags


class GlobalSuppressionEnforcementTests(TestCase):
    """A platform-wide row must block every tenant, on every channel."""

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.t1 = make_tenant("supp-a")
        self.t2 = make_tenant("supp-b")
        self.lead1 = make_lead(self.t1, 1)
        self.lead2 = make_lead(self.t2, 1)  # same phone shape, different tenant

    def _suppress(self, phone, tenant=None):
        return SuppressedNumber.objects.create(
            tenant=tenant, phone_hash=phone_hash(phone), reason="test",
        )

    def test_global_row_blocks_a_tenant_call(self):
        self.assertTrue(can_call(self.lead1)[0])
        self._suppress(self.lead1.phone, tenant=None)
        allowed, reason = can_call(self.lead1)
        self.assertFalse(allowed)
        self.assertIn("suppression", reason)

    def test_global_row_blocks_sms_and_email(self):
        self._suppress(self.lead1.phone, tenant=None)
        self.assertFalse(can_sms(self.lead1)[0])
        self.assertFalse(can_email(self.lead1)[0])

    def test_global_row_blocks_every_tenant(self):
        """The point of a platform-wide list: one row, all tenants."""
        self._suppress(self.lead1.phone, tenant=None)
        self._suppress(self.lead2.phone, tenant=None)
        self.assertFalse(can_call(self.lead1)[0])
        self.assertFalse(can_call(self.lead2)[0])

    def test_tenant_row_does_not_leak_across_tenants(self):
        """The converse invariant — a tenant's own suppression stays scoped to that tenant."""
        self._suppress(self.lead2.phone, tenant=self.t2)
        self.assertFalse(can_call(self.lead2)[0])
        self.assertTrue(can_call(self.lead1)[0])

    def test_system_context_matches_any_row(self):
        self._suppress(self.lead2.phone, tenant=self.t2)
        self.assertTrue(SuppressedNumber.is_suppressed(self.lead2.phone))
        self.assertFalse(SuppressedNumber.is_suppressed("+15559999999"))

    def test_blank_phone_is_never_suppressed(self):
        self.assertFalse(SuppressedNumber.is_suppressed(""))
        self.assertFalse(SuppressedNumber.is_suppressed(None))

    def test_email_without_a_phone_is_unaffected(self):
        """Suppression is keyed on the phone hash; an email-only lead has nothing to match."""
        lead = make_lead(self.t1, 9, phone="")
        self._suppress(self.lead1.phone, tenant=None)
        self.assertTrue(can_email(lead)[0])


class SuppressionAdminApiTests(TestCase):
    """The staff surface the /ops/suppression dashboard drives."""

    PHONE = "+15550101234"

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("supp-api")
        self.staff = make_staff("supp-staff")
        self.client_ = auth_client(self.staff)
        self.hash = phone_hash(self.PHONE)

    # ── create ──
    def test_global_create_requires_the_typed_confirmation(self):
        url = reverse("admin-suppress-number")
        resp = self.client_.post(url, {"phone": self.PHONE, "reason": "carrier complaint"},
                                 format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "confirmation_required")
        self.assertFalse(SuppressedNumber.objects.exists())

        resp = self.client_.post(
            url, {"phone": self.PHONE, "reason": "carrier complaint", "confirm": "GLOBAL"},
            format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["scope"], "global")
        row = SuppressedNumber.objects.get()
        self.assertIsNone(row.tenant_id)
        self.assertEqual(row.source, SuppressedNumber.Source.OPERATOR)
        self.assertEqual(row.created_by, self.staff)

    def test_tenant_scoped_create_needs_no_confirmation(self):
        resp = self.client_.post(
            reverse("admin-suppress-number"),
            {"phone": self.PHONE, "tenant_slug": self.tenant.slug, "reason": "complaint"},
            format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["scope"], "tenant")

    # ── list ──
    def test_list_never_leaks_the_number_or_the_full_hash(self):
        SuppressedNumber.objects.create(tenant=None, phone_hash=self.hash, reason="r",
                                        source=SuppressedNumber.Source.OPERATOR)
        resp = self.client_.get(reverse("admin-suppressions"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertNotIn(self.PHONE, body)
        self.assertNotIn(self.hash, body)                    # full 64-char digest withheld
        self.assertIn(self.hash[:12], body)                  # 12-char prefix is the contract
        self.assertEqual(resp.json()["results"][0]["scope"], "global")

    def test_list_filters_by_scope_and_counts_the_whole_ledger(self):
        SuppressedNumber.objects.create(tenant=None, phone_hash=phone_hash("+15550000001"))
        SuppressedNumber.objects.create(tenant=self.tenant, phone_hash=phone_hash("+15550000002"))
        url = reverse("admin-suppressions")

        self.assertEqual(self.client_.get(url, {"scope": "global"}).json()["count"], 1)
        self.assertEqual(self.client_.get(url, {"scope": "tenant"}).json()["count"], 1)
        # counts are a standing summary of the whole ledger, not of the current filter
        counts = self.client_.get(url, {"scope": "global"}).json()["counts"]
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["global"], 1)
        self.assertEqual(counts["tenant"], 1)

    def test_list_ignores_an_unparseable_date_rather_than_500ing(self):
        resp = self.client_.get(reverse("admin-suppressions"), {"from": "not-a-date"})
        self.assertEqual(resp.status_code, 200)

    # ── check ──
    def test_check_reports_every_blocking_row_and_never_echoes_the_number(self):
        SuppressedNumber.objects.create(tenant=None, phone_hash=self.hash, reason="global")
        SuppressedNumber.objects.create(tenant=self.tenant, phone_hash=self.hash, reason="tenant")

        resp = self.client_.post(reverse("admin-suppressions-check"),
                                 {"phone": self.PHONE}, format="json")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["suppressed"])
        # Unscoped on purpose: both the global row and the tenant row must come back.
        self.assertEqual(len(data["matches"]), 2)
        self.assertNotIn(self.PHONE, resp.content.decode())

    def test_check_reports_a_clean_number(self):
        resp = self.client_.post(reverse("admin-suppressions-check"),
                                 {"phone": "+15559998888"}, format="json")
        self.assertFalse(resp.json()["suppressed"])
        self.assertEqual(resp.json()["matches"], [])

    def test_check_writes_an_audit_row(self):
        from tenants.models import AuditLog

        self.client_.post(reverse("admin-suppressions-check"), {"phone": self.PHONE},
                          format="json")
        entry = AuditLog.objects.get(action="number.suppress_lookup")
        self.assertEqual(entry.metadata["phone_hash"], self.hash[:12])

    # ── delete ──
    def test_delete_by_id_requires_the_hash_prefix(self):
        row = SuppressedNumber.objects.create(tenant=None, phone_hash=self.hash)
        url = reverse("admin-suppression-delete", args=[row.id])

        self.assertEqual(self.client_.delete(url, {}, format="json").status_code, 400)
        self.assertEqual(self.client_.delete(url, {"confirm": "wrong"}, format="json").status_code, 400)
        self.assertTrue(SuppressedNumber.objects.filter(pk=row.pk).exists())

        resp = self.client_.delete(url, {"confirm": self.hash[:12], "reason": "resolved"},
                                   format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(SuppressedNumber.objects.filter(pk=row.pk).exists())

    def test_delete_audits_the_reason(self):
        from tenants.models import AuditLog

        row = SuppressedNumber.objects.create(tenant=None, phone_hash=self.hash)
        self.client_.delete(reverse("admin-suppression-delete", args=[row.id]),
                            {"confirm": self.hash[:12], "reason": "false positive"},
                            format="json")
        entry = AuditLog.objects.filter(action="number.unsuppress").latest("created_at")
        self.assertEqual(entry.metadata["reason"], "false positive")
        self.assertEqual(entry.metadata["scope"], "global")

    def test_delete_missing_row_is_404(self):
        resp = self.client_.delete(reverse("admin-suppression-delete", args=[99999]),
                                   {"confirm": "x"}, format="json")
        self.assertEqual(resp.status_code, 404)

    def test_legacy_phone_delete_still_works_with_confirmation(self):
        SuppressedNumber.objects.create(tenant=None, phone_hash=self.hash)
        resp = self.client_.delete(reverse("admin-suppress-number"),
                                   {"phone": self.PHONE, "confirm": self.hash[:12]},
                                   format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["removed"], 1)

    # ── authorization ──
    def test_non_staff_cannot_reach_any_suppression_route(self):
        client = auth_client(make_user("plain-user"))
        SuppressedNumber.objects.create(tenant=None, phone_hash=self.hash)
        self.assertEqual(client.get(reverse("admin-suppressions")).status_code, 403)
        self.assertEqual(
            client.post(reverse("admin-suppressions-check"), {"phone": self.PHONE},
                        format="json").status_code, 403)
        self.assertEqual(
            client.post(reverse("admin-suppress-number"),
                        {"phone": self.PHONE, "confirm": "GLOBAL"}, format="json").status_code, 403)
