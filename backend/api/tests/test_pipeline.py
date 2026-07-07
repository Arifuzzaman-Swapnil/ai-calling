"""
Pipeline-correctness tests for the audit fixes:

- test-mode bookings are saved but EXCLUDED from real availability (the bug where a test
  call blocked a real caller's slot),
- concurrent/duplicate booking of the same slot is rejected (double-book guard),
- the pre-call script generator output is shaped + injectable, and survives a missing key.

These avoid any live OpenAI/Twilio calls.
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from crm.models import Appointment, Lead
from crm.services import booking, scheduling
from crm.services.scheduling import EventType
from tenants.models import Tenant


def _tenant(slug):
    from django.contrib.auth.models import User

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


def _lead(tenant, n):
    return Lead.objects.create(tenant=tenant, phone=f"+1555000{n:04d}", voice_consent=True,
                               timezone="America/New_York")


def _next_business_slot():
    """A bookable slot ~2 days out at 11:00 local, on a weekday, past the lead-time buffer."""
    tz = "America/New_York"
    now = timezone.now()
    slots = scheduling.get_slots(EventType.GENERAL, tz, now, now + timedelta(days=10), limit=1)
    assert slots, "expected at least one open slot in the next 10 days"
    return slots[0]


class TestModeBookingTests(TestCase):
    def setUp(self):
        self.tenant = _tenant("tm")
        self.lead = _lead(self.tenant, 1)

    def test_test_booking_does_not_block_availability(self):
        slot = _next_business_slot()
        appt = booking.book_for_lead(
            lead=self.lead, start=slot, event_type=EventType.GENERAL,
            tz="America/New_York", is_test=True,
        )
        self.assertTrue(appt.is_test)
        # The exact slot must still be free for a real caller.
        self.assertTrue(
            scheduling.is_free(EventType.GENERAL, slot, "America/New_York", tenant=self.tenant),
            "test booking must not block the real slot",
        )

    def test_real_booking_blocks_and_double_book_rejected(self):
        slot = _next_business_slot()
        booking.book_for_lead(lead=self.lead, start=slot, event_type=EventType.GENERAL,
                              tz="America/New_York")
        self.assertFalse(
            scheduling.is_free(EventType.GENERAL, slot, "America/New_York", tenant=self.tenant)
        )
        other = _lead(self.tenant, 2)
        with self.assertRaises(scheduling.BookingError):
            booking.book_for_lead(lead=other, start=slot, event_type=EventType.GENERAL,
                                  tz="America/New_York")


class CallScriptShapeTests(TestCase):
    def test_normalize_coerces_shape(self):
        from voice.script import _normalize

        out = _normalize({
            "opening": "  hi  ",
            "goals": ["a", "", "b"],
            "questions": "not-a-list",
            "objections": [{"trigger": "busy", "response": "ok"}, "plain", {}],
            "talking_points": ["x"],
        })
        self.assertEqual(out["opening"], "hi")
        self.assertEqual(out["goals"], ["a", "b"])
        self.assertEqual(out["questions"], [])  # non-list dropped
        self.assertEqual(out["objections"][0], {"trigger": "busy", "response": "ok"})
        self.assertEqual(out["objections"][1], {"trigger": "", "response": "plain"})
        self.assertEqual(out["talking_points"], ["x"])

    def test_fallback_script_is_valid(self):
        from voice.script import _fallback_script

        s = _fallback_script(None)
        self.assertTrue(s["questions"])
        self.assertTrue(s["goals"])

    def test_script_context_renders_into_prompt(self):
        from voice.agent import _script_context

        block = _script_context({
            "opening": "Hello", "goals": ["Qualify"], "questions": ["When?"],
            "objections": [{"trigger": "busy", "response": "later"}], "talking_points": ["tp"],
        })
        self.assertIn("Call plan for this lead", block)
        self.assertIn("When?", block)
        self.assertIn("busy", block)
        self.assertEqual(_script_context({}), "")
        self.assertEqual(_script_context(None), "")
