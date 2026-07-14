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


class SchedulerTests(TestCase):
    def setUp(self):
        self.tenant = _tenant("sched")
        self.lead = _lead(self.tenant, 40)

    def test_stale_call_marked_no_answer_with_retry(self):
        from datetime import timedelta

        from crm.models import CallLog
        from crm.services import scheduler

        self.lead.call_attempts = 1
        self.lead.save(update_fields=["call_attempts"])
        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="telnyx",
                                      retell_call_id="telnyx:stale1", status="ongoing")
        CallLog.objects.filter(id=call.id).update(
            created_at=timezone.now() - timedelta(minutes=10))

        scheduler._sweep_stale_calls(timezone.now())
        call.refresh_from_db(); self.lead.refresh_from_db()
        self.assertEqual(call.status, "no_answer")
        self.assertEqual(self.lead.status, "no_answer")
        self.assertIsNotNone(self.lead.next_retry_at)  # attempt 1 <= RETRY_MAX → retry queued

    def test_max_retries_stops_scheduling(self):
        from datetime import timedelta

        from crm.models import CallLog
        from crm.services import scheduler

        self.lead.call_attempts = 3  # first try + 2 retries already used
        self.lead.save(update_fields=["call_attempts"])
        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="telnyx",
                                      retell_call_id="telnyx:stale2", status="ongoing")
        CallLog.objects.filter(id=call.id).update(
            created_at=timezone.now() - timedelta(minutes=10))

        scheduler._sweep_stale_calls(timezone.now())
        self.lead.refresh_from_db()
        self.assertIsNone(self.lead.next_retry_at)
        self.assertEqual(self.lead.status, "no_answer")

    def test_live_call_not_swept(self):
        """A >3-min call with an ACTIVE relay session must not be marked no-answer:
        transcripts arrive only at hangup, so 'ongoing + empty transcript' alone
        cannot distinguish a live conversation from a never-answered dial."""
        from datetime import timedelta

        from crm.models import CallLog
        from crm.services import scheduler
        from voice import state

        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="telnyx",
                                      retell_call_id="telnyx:live1", status="ongoing")
        CallLog.objects.filter(id=call.id).update(
            created_at=timezone.now() - timedelta(minutes=10))

        # lead_id as a STRING — exactly how it arrives from TeXML customParameters
        # (regression: a string lead_id must still protect the live call from the sweep).
        session = state.get_or_create("relay-sid-live1", lead_id=str(self.lead.id))
        try:
            swept = scheduler._sweep_stale_calls(timezone.now())
            call.refresh_from_db()
            self.assertEqual(swept, 0)
            self.assertEqual(call.status, "ongoing")  # live call untouched
        finally:
            state.pop("relay-sid-live1")

    def test_30min_reminder_sent_once(self):
        from datetime import timedelta
        from unittest.mock import patch

        from crm.models import Appointment, Message
        from crm.services import scheduler

        appt = Appointment.objects.create(
            tenant=self.tenant, lead=self.lead, event_type=EventType.GENERAL,
            start_time=timezone.now() + timedelta(minutes=20), status="booked",
        )
        with patch("crm.tasks.send_email_task") as email, patch("crm.tasks.send_sms_task"):
            sent1 = scheduler._send_30min_reminders(timezone.now())
            # Simulate the email task recording its Message row (idempotency source).
            Message.objects.create(tenant=self.tenant, lead=self.lead, appointment=appt,
                                   kind=Message.Kind.REMINDER_30M, channel="email",
                                   status="sent")
            sent2 = scheduler._send_30min_reminders(timezone.now())
        self.assertEqual(sent1, 1)
        self.assertEqual(sent2, 0)  # Message row exists → never re-sent
        self.assertTrue(email.called)


class CallDirectionTests(TestCase):
    """Outbound calls must never behave like inbound ones — the agent placed the call,
    so 'how can I assist you today?' is forbidden and the OUTGOING flow leads."""

    def setUp(self):
        self.tenant = _tenant("dir")
        self.lead = _lead(self.tenant, 80)

    def test_outbound_prompt_forbids_receptionist_mode(self):
        from voice.agent import system_prompt

        p = system_prompt(self.lead, self.tenant, direction="outbound")
        self.assertIn("## THIS IS AN OUTBOUND CALL", p)
        self.assertIn("NEVER ask", p)
        self.assertNotIn("## THIS IS AN INBOUND CALL", p)

    def test_inbound_prompt_marks_inbound(self):
        from voice.agent import system_prompt

        p = system_prompt(self.lead, self.tenant, direction="inbound")
        self.assertIn("## THIS IS AN INBOUND CALL", p)
        self.assertNotIn("## THIS IS AN OUTBOUND CALL", p)

    def test_twiml_carries_direction(self):
        from voice.relay_server import _twiml

        out, _lead_id = _twiml(self.lead.id, self.tenant.id, provider="telnyx")
        self.assertIn('name="direction" value="outbound"', out)
        # Inbound: no lead_id param — lead resolved (or not) from the caller number.
        inbound, _lead_id2 = _twiml(None, None, to_number="", provider="telnyx",
                                    from_number=self.lead.phone)
        self.assertIn('name="direction" value="inbound"', inbound)


class BusinessTimezoneTests(TestCase):
    """Availability, spoken times, and bookings are anchored to the BUSINESS timezone;
    the lead's own timezone is display-only (a Dhaka caller's '11 AM' must never book
    a 1 AM Eastern appointment)."""

    def setUp(self):
        self.tenant = _tenant("btz")
        self.lead = _lead(self.tenant, 70)
        self.lead.timezone = "Asia/Dhaka"
        self.lead.save(update_fields=["timezone"])

    def test_tz_event_returns_business_tz_not_lead_tz(self):
        from voice.tools import _tz_event

        tz, _ = _tz_event(self.lead)
        self.assertEqual(tz, "America/New_York")

    def test_booking_stores_business_tz_instant(self):
        from zoneinfo import ZoneInfo

        slot = _next_business_slot()  # tz-aware, America/New_York
        appt = booking.book_for_lead(lead=self.lead, start=slot, event_type=EventType.GENERAL,
                                     tz="America/New_York")
        self.assertEqual(appt.timezone, "America/New_York")
        local = appt.start_time.astimezone(ZoneInfo("America/New_York"))
        self.assertEqual((local.hour, local.minute), (slot.hour, slot.minute))

    def test_speak_when_renders_both_zones(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from voice.tools import _speak_when

        dt = datetime(2026, 7, 17, 11, 0, tzinfo=ZoneInfo("America/New_York"))
        out = _speak_when(dt, "America/New_York", self.lead)
        self.assertIn("11:00 AM", out)
        self.assertIn("caller's local time", out)  # Dhaka equivalent included
        self.assertIn("9:00 PM", out)              # 11 AM EDT == 9 PM Dhaka
        # Same-zone lead → single rendering, no suffix.
        self.lead.timezone = "America/New_York"
        self.assertNotIn("local time", _speak_when(dt, "America/New_York", self.lead))

    def test_min_lead_days_enforced(self):
        from datetime import timedelta as td
        from zoneinfo import ZoneInfo

        # Tomorrow 11 AM ET is inside working hours but violates the day-after-tomorrow rule.
        ny = ZoneInfo("America/New_York")
        tomorrow = (timezone.now().astimezone(ny) + td(days=1)).replace(
            hour=11, minute=0, second=0, microsecond=0)
        # Skip if tomorrow is a weekend (would be rejected for another reason).
        if tomorrow.weekday() < 5:
            self.assertFalse(
                scheduling.is_free(EventType.GENERAL, tomorrow, "America/New_York",
                                   tenant=self.tenant))
            with self.assertRaises(scheduling.BookingError):
                scheduling.create_booking(lead=self.lead, start=tomorrow,
                                          event_type=EventType.GENERAL, tz="America/New_York")
        # get_slots never offers anything before the day after tomorrow.
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + td(days=10), limit=1, tenant=self.tenant)
        self.assertTrue(slots)
        self.assertGreaterEqual(slots[0], scheduling.min_start(self.tenant))

    def test_tenant_hours_override_respected(self):
        from datetime import timedelta as td
        from zoneinfo import ZoneInfo

        from tenants.models import TenantConfig

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.open_hour = 13
        cfg.close_hour = 15
        cfg.save()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + td(days=10), limit=3, tenant=self.tenant)
        self.assertTrue(slots)
        for s in slots:
            local = s.astimezone(ZoneInfo("America/New_York"))
            self.assertGreaterEqual(local.hour, 13)
            self.assertLess(local.hour, 15)


class PostCallSmsTests(TestCase):
    """The post-call recap SMS: AI summary + meeting time, sent to the lead after a call."""

    def setUp(self):
        self.tenant = _tenant("pcs")
        self.lead = _lead(self.tenant, 60)
        self.lead.first_name = "Sam"
        self.lead.sms_consent = True
        self.lead.save(update_fields=["first_name", "sms_consent"])

    def _session(self, **over):
        from types import SimpleNamespace

        base = dict(lead_id=self.lead.id, call_sid="cs1", provider="telnyx",
                    appointment_id=None, is_test=False, summary="",
                    transcript=[("assistant", "Hi, this is the assistant."),
                                ("user", "I want to buy a condo in Queens.")])
        base.update(over)
        return SimpleNamespace(**base)

    def test_recap_sms_includes_summary_and_meeting_time(self):
        from unittest.mock import patch
        from zoneinfo import ZoneInfo

        from crm.models import Message
        from voice.postcall import save_call

        slot = _next_business_slot()
        appt = Appointment.objects.create(
            tenant=self.tenant, lead=self.lead, event_type=EventType.GENERAL,
            start_time=slot, timezone="America/New_York", status="booked",
        )
        with patch("voice.postcall._ai_summary", return_value="Caller wants a condo in Queens."), \
             patch("crm.tasks.send_sms") as sms:
            save_call(self._session(appointment_id=appt.id))

        self.assertTrue(sms.called)
        kwargs = sms.call_args.kwargs
        self.assertEqual(kwargs["kind"], Message.Kind.POST_CALL)
        body = kwargs["body"]
        when = (slot.astimezone(ZoneInfo("America/New_York"))
                .strftime("%A %b %d, %I:%M %p").replace(" 0", " "))
        self.assertIn("Caller wants a condo in Queens.", body)
        self.assertIn(when, body)
        self.assertIn("STOP", body)

    def test_no_recap_without_sms_consent(self):
        from unittest.mock import patch

        from voice.postcall import save_call

        self.lead.sms_consent = False
        self.lead.save(update_fields=["sms_consent"])
        with patch("voice.postcall._ai_summary", return_value="x"), \
             patch("crm.tasks.send_sms") as sms:
            save_call(self._session())
        self.assertFalse(sms.called)

    def test_no_recap_for_test_session_or_silent_call(self):
        from unittest.mock import patch

        from voice.postcall import save_call

        with patch("voice.postcall._ai_summary", return_value="x"), \
             patch("crm.tasks.send_sms") as sms:
            save_call(self._session(is_test=True))
            save_call(self._session(transcript=[("assistant", "Hello?")]))
        self.assertFalse(sms.called)

    def test_post_call_template_renders(self):
        from templates_sms.messages import render

        body = render("post_call", {"first_name": "Sam", "summary": "Recap here.",
                                    "when": "Friday Jul 10, 2:00 PM",
                                    "event_type": "consultation",
                                    "meet_link": "https://meet.google.com/abc"})
        self.assertIn("Recap here.", body)
        self.assertIn("Friday Jul 10, 2:00 PM", body)
        self.assertIn("https://meet.google.com/abc", body)
        self.assertIn("Reply STOP to opt out.", body)
        # Defaults-only render must not raise (no booking on the call).
        self.assertIn("thanks for speaking", render("post_call", {}))


class ChunkingTests(TestCase):
    def test_chunks_filtered_and_deduped(self):
        from voice.rag import chunk_text

        text = "ok\n\n" + ("Real paragraph with plenty of useful words inside it. " * 3) + \
               "\n\n" + ("Real paragraph with plenty of useful words inside it. " * 3)
        chunks = chunk_text(text)
        self.assertTrue(all(len(c) >= 40 for c in chunks))       # junk dropped
        self.assertEqual(len(chunks), len(set(c.strip().lower() for c in chunks)))  # deduped

    def test_html_extracts_meta_for_spa(self):
        from voice.rag import html_to_text

        html = ('<html><head><title>Jahid Khan Realty</title>'
                '<meta name="description" content="Serving Queens and Long Island buyers."/>'
                '</head><body><div id="root"></div></body></html>')
        text = html_to_text(html)
        self.assertIn("Jahid Khan Realty", text)
        self.assertIn("Queens", text)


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
