"""Availability must respect the tenant's synced Google Calendar (no double-booking real meetings).

Ported from fbnayem/feat/scheduling-google-busy onto the swapnil scheduling engine — their
_busy_intervals combined only booked appointments + TimeOff, so the AI could book over an
externally-created meeting on the owner's calendar.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from crm.models import Appointment, EventType, GoogleCalendarEvent, Lead
from crm.services import scheduling
from tenants.models import Tenant

TZ = "America/New_York"
UTC = ZoneInfo("UTC")


class GoogleBusyTests(TestCase):
    def setUp(self):
        u1 = get_user_model().objects.create(username="g_sched")
        u2 = get_user_model().objects.create(username="g_sched2")
        self.tenant = Tenant.objects.create(owner=u1, name="G", slug="g-sched")
        self.other = Tenant.objects.create(owner=u2, name="O", slug="o-sched")
        start = (timezone.now() + timedelta(days=4)).astimezone(ZoneInfo(TZ)).replace(
            hour=9, minute=0, second=0, microsecond=0)
        while start.weekday() >= 5:
            start += timedelta(days=1)
        self.start, self.end = start, start + timedelta(days=1)
        self.lead = Lead.objects.create(tenant=self.tenant, first_name="A", lead_source="test")
        self.lead_o = Lead.objects.create(tenant=self.other, first_name="B", lead_source="test")

    def _slots(self, tenant=None):
        return scheduling.get_slots(EventType.BUYER, TZ, self.start, self.end, limit=3,
                                    tenant=tenant or self.tenant)

    def _gcal(self, tenant, s, dur_min=45, *, all_day=False, status="confirmed"):
        return GoogleCalendarEvent.objects.create(
            tenant=tenant, start=s.astimezone(UTC), end=(s + timedelta(minutes=dur_min)).astimezone(UTC),
            all_day=all_day, status=status, summary="Personal", google_event_id=f"g{s.isoformat()}")

    def test_timed_google_event_blocks_the_slot(self):
        base = self._slots()
        self.assertTrue(base, "expected baseline availability")
        first = base[0]
        self.assertTrue(scheduling.is_free(EventType.BUYER, first, TZ, tenant=self.tenant))
        self._gcal(self.tenant, first)
        self.assertNotIn(first, self._slots())
        self.assertFalse(scheduling.is_free(EventType.BUYER, first, TZ, tenant=self.tenant))

    def test_all_day_event_does_not_block(self):
        first = self._slots()[0]
        self._gcal(self.tenant, self.start, dur_min=24 * 60, all_day=True)
        self.assertIn(first, self._slots())

    def test_cancelled_event_does_not_block(self):
        first = self._slots()[0]
        self._gcal(self.tenant, first, status="cancelled")
        self.assertIn(first, self._slots())

    def test_other_tenants_calendar_does_not_block(self):
        first = self._slots()[0]
        self._gcal(self.other, first)
        self.assertIn(first, self._slots())
