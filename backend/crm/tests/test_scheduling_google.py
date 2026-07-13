"""Availability must respect the tenant's synced Google Calendar (no double-booking real meetings)."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from crm.models import EventType, GoogleCalendarEvent
from crm.services import scheduling
from tenants.models import Tenant

TZ = "America/New_York"
UTC = ZoneInfo("UTC")


class GoogleBusyTests(TestCase):
    def setUp(self):
        u = get_user_model().objects.create(username="g_sched")
        self.tenant = Tenant.objects.create(owner=u, name="G", slug="g-sched")
        self.other = Tenant.objects.create(
            owner=get_user_model().objects.create(username="g_sched2"), name="O", slug="o-sched")
        # a window a few weekdays out (clears the 2h booking buffer), starting at 9:00 local
        start = (timezone.now() + timedelta(days=4)).astimezone(ZoneInfo(TZ)).replace(
            hour=9, minute=0, second=0, microsecond=0)
        while start.weekday() >= 5:  # land on a weekday
            start += timedelta(days=1)
        self.start, self.end = start, start + timedelta(days=1)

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

        self._gcal(self.tenant, first)  # a real meeting over that slot
        after = self._slots()
        self.assertNotIn(first, after)  # no longer offered
        self.assertFalse(scheduling.is_free(EventType.BUYER, first, TZ, tenant=self.tenant))

    def test_all_day_event_does_not_block(self):
        first = self._slots()[0]
        self._gcal(self.tenant, self.start, dur_min=24 * 60, all_day=True)  # e.g. a birthday
        self.assertIn(first, self._slots())

    def test_cancelled_event_does_not_block(self):
        first = self._slots()[0]
        self._gcal(self.tenant, first, status="cancelled")
        self.assertIn(first, self._slots())

    def test_other_tenants_calendar_does_not_block(self):
        first = self._slots()[0]
        self._gcal(self.other, first)  # a DIFFERENT tenant's meeting
        self.assertIn(first, self._slots())
