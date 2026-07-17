"""
Tests for `manage.py audit_tenant_integrity` (Phase 1D migration-reconciliation guard).

The tenant FKs are deliberately nullable (docs/MIGRATION_GRAPH.md); the audit command is
the drift detector that keeps that decision safe. These tests seed a clean tenant plus
deliberately broken rows (a NULL-tenant Lead, a cross-tenant CallLog) and assert the
command reports exactly the bad rows, reports zero on clean data, and never writes.

Run with:  python manage.py test api.tests.test_tenant_integrity
"""
import io
import json

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from crm.models import Appointment, CallLog, Consent, Lead
from tenants.models import Tenant


def _make_tenant(suffix: str):
    user = User.objects.create_user(
        username=f"audit_{suffix}@test.com",
        email=f"audit_{suffix}@test.com",
        password="testpass123",
    )
    return Tenant.objects.create(
        owner=user, name=f"Audit Tenant {suffix}", slug=f"audit-{suffix}",
        status=Tenant.Status.TRIAL,
    )


def _run_audit(*flags):
    """Run the command with --json (plus any extra flags) and return the parsed report."""
    out = io.StringIO()
    call_command("audit_tenant_integrity", "--json", *flags, stdout=out)
    return json.loads(out.getvalue())


class AuditCleanDataTests(TestCase):
    """A fully consistent tenant produces a clean report."""

    def setUp(self):
        self.tenant = _make_tenant("clean")
        self.lead = Lead.objects.create(
            tenant=self.tenant, phone="+12025550001", first_name="Clean",
        )
        CallLog.objects.create(
            tenant=self.tenant, lead=self.lead, call_type="qualify", status="ended",
        )
        Consent.objects.create(
            tenant=self.tenant, lead=self.lead, channel="voice", action="granted",
            source="test",
        )
        Appointment.objects.create(tenant=self.tenant, lead=self.lead)

    def test_clean_data_reports_zero_issues(self):
        report = _run_audit()
        self.assertTrue(report["totals"]["clean"])
        self.assertEqual(report["totals"]["issues"], 0)
        self.assertEqual(report["totals"]["null_tenant_rows"], 0)
        self.assertEqual(report["totals"]["cross_tenant_rows"], 0)
        for label, entry in report["models"].items():
            self.assertEqual(entry["null_tenant"]["count"], 0, label)
            self.assertEqual(entry["cross_tenant"], [], label)

    def test_all_fourteen_models_are_scanned(self):
        report = _run_audit()
        expected = {
            "crm.Lead", "crm.Consent", "crm.CallLog", "crm.Appointment",
            "crm.SlotHold", "crm.CallAnalysis", "crm.Message", "crm.SheetSource",
            "crm.KnowledgeChunk", "crm.Task", "crm.TimeOff", "crm.GoogleAccount",
            "crm.GoogleCalendarEvent", "crm.SuppressedNumber",
        }
        self.assertEqual(set(report["models"].keys()), expected)

    def test_human_output_says_clean(self):
        out = io.StringIO()
        call_command("audit_tenant_integrity", stdout=out)
        self.assertIn("clean", out.getvalue())

    def test_strict_on_clean_data_does_not_raise(self):
        report = _run_audit("--strict")
        self.assertTrue(report["totals"]["clean"])


class AuditNullTenantRowTests(TestCase):
    """A deliberately NULL-tenant Lead is reported, with its id in the samples."""

    def setUp(self):
        self.tenant = _make_tenant("null")
        self.good = Lead.objects.create(
            tenant=self.tenant, phone="+12025550002", first_name="Good",
        )
        self.orphan = Lead.objects.create(
            tenant=None, phone="+12025550003", first_name="Orphan",
        )

    def test_reports_the_null_tenant_lead(self):
        report = _run_audit()
        lead_entry = report["models"]["crm.Lead"]
        self.assertEqual(lead_entry["null_tenant"]["count"], 1)
        self.assertIn(self.orphan.id, lead_entry["null_tenant"]["sample_ids"])
        self.assertNotIn(self.good.id, lead_entry["null_tenant"]["sample_ids"])
        self.assertFalse(report["totals"]["clean"])
        self.assertEqual(report["totals"]["null_tenant_rows"], 1)

    def test_strict_flag_raises_on_findings(self):
        with self.assertRaises(CommandError):
            call_command("audit_tenant_integrity", "--strict", stdout=io.StringIO())

    def test_command_makes_no_writes(self):
        lead_count = Lead.objects.count()
        with CaptureQueriesContext(connection) as ctx:
            _run_audit()
        for query in ctx.captured_queries:
            sql = query["sql"].strip().upper()
            self.assertFalse(
                sql.startswith(("INSERT", "UPDATE", "DELETE")),
                f"audit_tenant_integrity must be read-only, but ran: {query['sql']}",
            )
        self.orphan.refresh_from_db()
        self.assertIsNone(self.orphan.tenant_id)  # no silent backfill
        self.assertEqual(Lead.objects.count(), lead_count)


class AuditCrossTenantFkTests(TestCase):
    """Rows whose tenant disagrees with their parent record's tenant are reported."""

    def setUp(self):
        self.tenant_a = _make_tenant("cross-a")
        self.tenant_b = _make_tenant("cross-b")
        self.lead_a = Lead.objects.create(
            tenant=self.tenant_a, phone="+12025550004", first_name="A",
        )
        # Deliberately inconsistent: tenant B's CallLog pointing at tenant A's lead.
        self.bad_log = CallLog.objects.create(
            tenant=self.tenant_b, lead=self.lead_a, call_type="qualify", status="ended",
        )

    def test_reports_cross_tenant_calllog(self):
        report = _run_audit()
        entry = report["models"]["crm.CallLog"]
        self.assertEqual(len(entry["cross_tenant"]), 1)
        finding = entry["cross_tenant"][0]
        self.assertEqual(finding["via"], "lead")
        self.assertEqual(finding["count"], 1)
        self.assertIn(self.bad_log.id, finding["sample_ids"])
        self.assertFalse(report["totals"]["clean"])
        self.assertEqual(report["totals"]["cross_tenant_rows"], 1)

    def test_consistent_sibling_rows_not_flagged(self):
        good_log = CallLog.objects.create(
            tenant=self.tenant_a, lead=self.lead_a, call_type="qualify", status="ended",
        )
        report = _run_audit()
        finding = report["models"]["crm.CallLog"]["cross_tenant"][0]
        self.assertNotIn(good_log.id, finding["sample_ids"])
        self.assertEqual(finding["count"], 1)

    def test_child_claiming_tenant_while_parent_has_none_is_flagged(self):
        orphan_lead = Lead.objects.create(tenant=None, phone="+12025550005")
        Consent.objects.create(
            tenant=self.tenant_a, lead=orphan_lead, channel="voice", action="granted",
        )
        report = _run_audit()
        entry = report["models"]["crm.Consent"]
        self.assertEqual(len(entry["cross_tenant"]), 1)
        self.assertEqual(entry["cross_tenant"][0]["via"], "lead")
        self.assertEqual(entry["cross_tenant"][0]["count"], 1)
