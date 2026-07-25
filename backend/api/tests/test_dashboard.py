"""
Dashboard endpoints (api/dashboard_views.py), wired in Tier-0 of the phase1b follow-up.

Covers the three routes the phase1b merge parked but never routed:
  GET /api/calls/live      — live_calls
  GET /api/metrics/funnel  — funnel_metrics
  GET /api/exports         — export_csv

These exercise the parked module against OUR schema (the merge wrote it against a
divergent one — e.g. it filtered a nonexistent `is_deleted`; the live field is
`is_archived`), so the tests also pin that reconciliation.

Run with:  python manage.py test api.tests.test_dashboard
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from api.tests.test_isolation import _auth_client, _make_lead, _make_tenant
from crm.models import Appointment, CallLog, Disposition, LeadStatus
from crm.services.scheduling import EventType


class DashboardLiveCallsTests(TestCase):
    """GET /api/calls/live returns only the tenant's currently-active calls."""

    def setUp(self):
        self.tenant_a, self.user_a = _make_tenant("dash_live_a")
        self.tenant_b, self.user_b = _make_tenant("dash_live_b")
        self.lead_a = _make_lead(self.tenant_a, 700)
        self.lead_b = _make_lead(self.tenant_b, 701)

        self.ongoing = CallLog.objects.create(
            tenant=self.tenant_a, lead=self.lead_a, call_type="qualify", status="ongoing"
        )
        # Ended call must NOT show as live; another tenant's live call must NOT leak.
        CallLog.objects.create(
            tenant=self.tenant_a, lead=self.lead_a, call_type="qualify", status="ended"
        )
        CallLog.objects.create(
            tenant=self.tenant_b, lead=self.lead_b, call_type="qualify", status="ongoing"
        )
        self.client_a = _auth_client(self.user_a)

    def test_live_calls_returns_only_active_own_calls(self):
        resp = self.client_a.get("/api/calls/live")
        self.assertEqual(resp.status_code, 200)
        ids = {c["id"] for c in resp.data["live_calls"]}
        self.assertEqual(ids, {self.ongoing.id})

    def test_live_calls_requires_auth(self):
        resp = APIClient().get("/api/calls/live")
        self.assertIn(resp.status_code, (401, 403))


class DashboardFunnelTests(TestCase):
    """GET /api/metrics/funnel aggregates the tenant's own leads/calls/appointments."""

    def setUp(self):
        self.tenant, self.user = _make_tenant("dash_funnel")
        self.other, self.other_user = _make_tenant("dash_funnel_other")

        # lead1: new (uncontacted) · lead2: contacted · lead3: booked + qualified disposition
        _make_lead(self.tenant, 710)  # NEW by default
        lead2 = _make_lead(self.tenant, 711)
        lead2.status = LeadStatus.CONTACTED
        lead2.save(update_fields=["status"])
        lead3 = _make_lead(self.tenant, 712)
        lead3.status = LeadStatus.BOOKED
        lead3.disposition = Disposition.BOOKED
        lead3.save(update_fields=["status", "disposition"])

        # An ended call for lead3 → counts as "answered".
        CallLog.objects.create(
            tenant=self.tenant, lead=lead3, call_type="qualify", status="ended"
        )
        # A booked appointment for lead3.
        Appointment.objects.create(
            tenant=self.tenant, lead=lead3,
            start_time=timezone.now() + timedelta(days=1),
            event_type=EventType.GENERAL,
        )
        # Noise in another tenant that must never be counted here.
        _make_lead(self.other, 720)
        _make_lead(self.other, 721)

        self.client = _auth_client(self.user)

    def test_funnel_counts_only_own_tenant(self):
        resp = self.client.get("/api/metrics/funnel")
        self.assertEqual(resp.status_code, 200)
        funnel = resp.data["funnel"]
        self.assertEqual(funnel["total_leads"], 3)
        self.assertEqual(funnel["contacted"], 2)   # lead2 + lead3 (non-"new")
        self.assertEqual(funnel["answered"], 1)     # lead3 via the ended call
        self.assertEqual(funnel["qualified"], 1)    # lead3 disposition booked_appointment
        self.assertEqual(funnel["booked"], 1)       # lead3 appointment
        self.assertIn("conversion_rates", resp.data)

    def test_funnel_requires_auth(self):
        resp = APIClient().get("/api/metrics/funnel")
        self.assertIn(resp.status_code, (401, 403))


class DashboardExportTests(TestCase):
    """GET /api/exports streams a CSV for leads / appointments / calls."""

    def setUp(self):
        self.tenant, self.user = _make_tenant("dash_export")
        self.lead = _make_lead(self.tenant, 730)
        CallLog.objects.create(
            tenant=self.tenant, lead=self.lead, call_type="qualify", status="ended"
        )
        Appointment.objects.create(
            tenant=self.tenant, lead=self.lead,
            start_time=timezone.now() + timedelta(days=1),
            event_type=EventType.GENERAL,
        )
        self.client = _auth_client(self.user)

    def _body(self, resp):
        return b"".join(resp.streaming_content).decode("utf-8")

    def test_export_leads_csv(self):
        resp = self.client.get("/api/exports?entity=leads")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("text/csv"))
        self.assertIn("attachment", resp["Content-Disposition"])
        body = self._body(resp)
        self.assertIn("Name", body)                 # header row
        self.assertIn(self.lead.full_name, body)    # the lead row

    def test_export_appointments_csv(self):
        resp = self.client.get("/api/exports?entity=appointments")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Event Type", self._body(resp))

    def test_export_calls_csv(self):
        resp = self.client.get("/api/exports?entity=calls")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Provider", self._body(resp))

    def test_export_invalid_entity_returns_400(self):
        resp = self.client.get("/api/exports?entity=bogus")
        self.assertEqual(resp.status_code, 400)

    def test_export_requires_auth(self):
        resp = APIClient().get("/api/exports?entity=leads")
        self.assertIn(resp.status_code, (401, 403))
