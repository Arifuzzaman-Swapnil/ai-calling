"""
Phase 2 (2H) tenant-safety tests: for_tenant managers, tenant-scoped mid-call lead
resolution (finding #2), audited platform-admin bypass, and the integrity detector.
"""
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from crm.models import CallLog, Lead
from tenants.models import AuditLog, Tenant


def _tenant(slug):
    from django.contrib.auth.models import User

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


class ForTenantManagerTests(TestCase):
    def setUp(self):
        self.a = _tenant("mgr-a")
        self.b = _tenant("mgr-b")
        Lead.objects.create(tenant=self.a, phone="+15550601111")
        Lead.objects.create(tenant=self.b, phone="+15550602222")

    def test_for_tenant_scopes(self):
        self.assertEqual(Lead.objects.for_tenant(self.a).count(), 1)
        self.assertEqual(Lead.objects.for_tenant(self.a).first().tenant_id, self.a.id)

    def test_for_tenant_none_fails_closed(self):
        self.assertEqual(Lead.objects.for_tenant(None).count(), 0)


class ResolveLeadTenantScopingTests(TestCase):
    """Finding #2: same phone in two tenants — the live-call function must resolve within
    the calling tenant, never cross-tenant."""

    def setUp(self):
        self.a = _tenant("rl-a")
        self.b = _tenant("rl-b")
        # Valid-format NANP number (fictional 555-01xx range) — _resolve_lead runs
        # normalize_phone, which rejects invalid exchanges.
        self.phone = "+12125550188"
        self.lead_a = Lead.objects.create(tenant=self.a, phone=self.phone)
        self.lead_b = Lead.objects.create(tenant=self.b, phone=self.phone)  # newer row

    def test_scoped_resolution_stays_in_tenant(self):
        from api.views import _resolve_lead

        lead = _resolve_lead({"phone": self.phone, "_tenant_id": self.a.id})
        self.assertEqual(lead.id, self.lead_a.id)  # NOT tenant B's newer lead

    def test_unscoped_legacy_fallback_still_resolves(self):
        from api.views import _resolve_lead

        lead = _resolve_lead({"phone": self.phone, "_tenant_id": None})
        self.assertIsNotNone(lead)  # legacy/single-tenant calls keep working

    def test_created_lead_is_stamped_with_tenant(self):
        from api.views import _resolve_lead

        lead = _resolve_lead({"phone": "+12125550189", "_tenant_id": self.a.id}, create=True)
        self.assertEqual(lead.tenant_id, self.a.id)  # no more tenant-NULL orphans


class PlatformAdminBypassAuditTests(TestCase):
    def test_scope_all_is_audited(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        staff = User.objects.create_user(username="staff2h", password="x", is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        resp = client.get("/api/logs/system?scope=all")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action="platform.cross_tenant_view").exists())


class TenantIntegrityCommandTests(TestCase):
    def test_clean_state_passes(self):
        t = _tenant("int-ok")
        lead = Lead.objects.create(tenant=t, phone="+15550605555")
        CallLog.objects.create(tenant=t, lead=lead, status="ended")
        out = StringIO()
        call_command("check_tenant_integrity", stdout=out)
        self.assertIn("OK", out.getvalue())

    def test_drift_is_detected(self):
        a, b = _tenant("int-a"), _tenant("int-b")
        lead = Lead.objects.create(tenant=a, phone="+15550606666")
        CallLog.objects.create(tenant=b, lead=lead, status="ended")  # cross-tenant child!
        with self.assertRaises(SystemExit):
            call_command("check_tenant_integrity", stdout=StringIO(), stderr=StringIO())
