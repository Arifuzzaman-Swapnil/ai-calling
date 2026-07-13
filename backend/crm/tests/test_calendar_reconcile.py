"""Calendar reconciliation durability sweep — repairs bookings whose Google push failed."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from crm.models import Appointment, EventType, Lead
from crm.services import scheduler
from tenants.models import Tenant, TenantConfig


def _fake_create(account, appt):
    appt.google_event_id = f"evt_{appt.id}"
    appt.meet_link = "https://meet.google.com/xyz"
    appt.save(update_fields=["google_event_id", "meet_link"])
    return appt.meet_link


class CalendarReconcileTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        u1 = get_user_model().objects.create(username="g_owner")
        u2 = get_user_model().objects.create(username="n_owner")
        self.g = Tenant.objects.create(owner=u1, name="G", slug="g-tenant")
        self.n = Tenant.objects.create(owner=u2, name="N", slug="n-tenant")
        TenantConfig.objects.create(tenant=self.g)
        TenantConfig.objects.create(tenant=self.n)
        self.lg = Lead.objects.create(tenant=self.g, first_name="A", lead_source="test")
        self.ln = Lead.objects.create(tenant=self.n, first_name="B", lead_source="test")

    def _appt(self, tenant, lead, *, start_days=2, age_min=30, is_test=False, gid=""):
        a = Appointment.objects.create(
            tenant=tenant, lead=lead, event_type=EventType.BUYER,
            start_time=self.now + timedelta(days=start_days), timezone="America/New_York",
            status="booked", is_test=is_test, google_event_id=gid)
        # created_at is auto_now_add — backdate it past the settle delay via a raw UPDATE
        Appointment.objects.filter(id=a.id).update(created_at=self.now - timedelta(minutes=age_min))
        a.refresh_from_db()
        return a

    def _run(self):
        with patch("crm.services.google_calendar.account_for_tenant",
                   side_effect=lambda t: object() if t and t.slug == "g-tenant" else None), \
             patch("crm.services.google_calendar.create_meet_event", side_effect=_fake_create) as cme:
            fixed = scheduler._reconcile_calendar(self.now)
        return fixed, cme

    def test_reconciles_google_tenant_appt(self):
        appt = self._appt(self.g, self.lg)
        fixed, cme = self._run()
        self.assertEqual(fixed, 1)
        cme.assert_called_once()
        appt.refresh_from_db()
        self.assertTrue(appt.google_event_id)
        self.assertTrue(appt.meet_link)

    def test_skips_non_google_tenant(self):
        appt = self._appt(self.n, self.ln)
        fixed, cme = self._run()
        self.assertEqual(fixed, 0)
        cme.assert_not_called()
        appt.refresh_from_db()
        self.assertEqual(appt.google_event_id, "")

    def test_query_excludes_recent_past_test_linked_and_far(self):
        self._appt(self.g, self.lg, age_min=2)       # too recent (settle delay)
        self._appt(self.g, self.lg, start_days=-1)   # already past
        self._appt(self.g, self.lg, is_test=True)    # test booking
        self._appt(self.g, self.lg, gid="already")   # already has an event
        self._appt(self.g, self.lg, start_days=90)   # beyond the 30-day horizon
        fixed, cme = self._run()
        self.assertEqual(fixed, 0)
        cme.assert_not_called()

    def test_per_pass_cap(self):
        for _ in range(scheduler.RECONCILE_CAP + 5):
            self._appt(self.g, self.lg)
        _, cme = self._run()
        self.assertLessEqual(cme.call_count, scheduler.RECONCILE_CAP)
