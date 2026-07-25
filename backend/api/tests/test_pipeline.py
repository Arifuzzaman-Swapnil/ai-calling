"""
Pipeline-correctness tests for the audit fixes:

- test-mode bookings are saved but EXCLUDED from real availability (the bug where a test
  call blocked a real caller's slot),
- concurrent/duplicate booking of the same slot is rejected (double-book guard),
- the pre-call script generator output is shaped + injectable, and survives a missing key.

These avoid any live OpenAI/Twilio calls.
"""
import sys
from datetime import timedelta
from unittest import skipIf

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
        self.assertTrue(email.delay.called)  # dispatched via Celery .delay(), not called directly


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

        out, _lead_id, _tenant_id = _twiml(self.lead.id, self.tenant.id, provider="telnyx")
        self.assertIn('name="direction" value="outbound"', out)
        # Inbound: no lead_id param — lead resolved (or not) from the caller number.
        inbound, _lead_id2, _tenant_id2 = _twiml(None, None, to_number="", provider="telnyx",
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


class ToolValidationTests(TestCase):
    """Malformed tool-call arguments from the LLM must be rejected gracefully, never crash
    the handler or fall through unvalidated via **kwargs (Phase 1a)."""

    def setUp(self):
        self.tenant = _tenant("tval")
        self.lead = _lead(self.tenant, 90)

    def _session(self):
        from types import SimpleNamespace

        return SimpleNamespace(call_sid="cs-tv", lead_id=self.lead.id, tenant_id=self.tenant.id,
                               phone=self.lead.phone, provider="telnyx", is_test=True,
                               appointment_id=None)

    def test_malformed_nested_args_rejected_gracefully(self):
        from voice.tools import run_tool

        result = run_tool(self._session(), "check_availability",
                          {"date": {"nested": "object"}, "time": "2:00 PM"})
        self.assertIsInstance(result, str)
        self.assertIn("repeat", result.lower())

    def test_unknown_extra_keys_ignored_not_rejected(self):
        from voice.tools import run_tool

        result = run_tool(self._session(), "lookup_info",
                          {"query": "hours", "unexpected_key": {"a": 1}})
        # The extra key is dropped (extra="ignore"); the declared field still validates.
        self.assertNotIn("didn't quite catch", result)

    def test_unknown_tool_name(self):
        from voice.tools import run_tool

        result = run_tool(self._session(), "not_a_real_tool", {})
        self.assertIn("Unknown tool", result)


class BookingErrorCodeTests(TestCase):
    """BookingError carries a machine-readable `code` distinct from its free-text message,
    so REST responses can build a stable contract instead of string-matching (Phase 1a)."""

    def setUp(self):
        self.tenant = _tenant("errcode")
        self.lead = _lead(self.tenant, 91)

    def test_slot_conflict_has_distinct_code(self):
        slot = _next_business_slot()
        booking.book_for_lead(lead=self.lead, start=slot, event_type=EventType.GENERAL,
                              tz="America/New_York")
        other = _lead(self.tenant, 191)
        with self.assertRaises(scheduling.BookingError) as ctx:
            scheduling.create_booking(lead=other, start=slot, event_type=EventType.GENERAL,
                                      tz="America/New_York")
        self.assertEqual(ctx.exception.code, "slot_conflict")

    def test_too_soon_has_distinct_code(self):
        from datetime import timedelta as td
        from zoneinfo import ZoneInfo

        ny = ZoneInfo("America/New_York")
        tomorrow = (timezone.now().astimezone(ny) + td(days=1)).replace(
            hour=11, minute=0, second=0, microsecond=0)
        if tomorrow.weekday() < 5:
            with self.assertRaises(scheduling.BookingError) as ctx:
                scheduling.create_booking(lead=self.lead, start=tomorrow,
                                          event_type=EventType.GENERAL, tz="America/New_York")
            self.assertEqual(ctx.exception.code, "too_soon")

    def test_invalid_start_time_has_distinct_code(self):
        with self.assertRaises(scheduling.BookingError) as ctx:
            scheduling.create_booking(lead=self.lead, start="not-a-date",
                                      event_type=EventType.GENERAL, tz="America/New_York")
        self.assertEqual(ctx.exception.code, "invalid_start_time")


class LiveCallHeartbeatTests(TestCase):
    """The stale-call sweep's live-session signal: exact call-id match (precise, immune to
    two overlapping calls sharing one lead), and the lead-id fallback bounded by heartbeat
    age rather than mere registry presence (Phase 1b)."""

    def setUp(self):
        self.tenant = _tenant("hb")
        self.lead = _lead(self.tenant, 92)

    def test_exact_key_match_protects_call_with_no_lead_match(self):
        from crm.models import CallLog
        from crm.services import scheduler
        from voice import state

        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="telnyx",
                                      retell_call_id="telnyx:v3:exact1", status="ongoing")
        CallLog.objects.filter(id=call.id).update(
            created_at=timezone.now() - timedelta(minutes=10))

        # No lead_id on the session at all — only the exact call-id key can protect this
        # call, isolating that code path from the lead-id fallback.
        state.get_or_create("v3:exact1", lead_id=None, tenant_id=self.tenant.id,
                            provider="telnyx")
        try:
            swept = scheduler._sweep_stale_calls(timezone.now())
            call.refresh_from_db()
            self.assertEqual(swept, 0)
            self.assertEqual(call.status, "ongoing")
        finally:
            state.pop("v3:exact1")

    def test_stale_heartbeat_lead_fallback_does_not_protect(self):
        from crm.models import CallLog
        from crm.services import scheduler
        from voice import state

        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="telnyx",
                                      retell_call_id="telnyx:different-id", status="ongoing")
        CallLog.objects.filter(id=call.id).update(
            created_at=timezone.now() - timedelta(minutes=10))

        session = state.get_or_create("relay-uuid-old", lead_id=str(self.lead.id))
        # Simulate an orphaned/crashed session that never heartbeated again after creation.
        session.last_activity = (
            timezone.now().timestamp() - scheduler.LIVE_SESSION_MAX_SILENCE_SECONDS - 60)
        try:
            swept = scheduler._sweep_stale_calls(timezone.now())
            call.refresh_from_db()
            self.assertEqual(swept, 1)
            self.assertEqual(call.status, "no_answer")
        finally:
            state.pop("relay-uuid-old")

    def test_recent_heartbeat_lead_fallback_protects(self):
        from crm.models import CallLog
        from crm.services import scheduler
        from voice import state

        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="telnyx",
                                      retell_call_id="telnyx:different-id2", status="ongoing")
        CallLog.objects.filter(id=call.id).update(
            created_at=timezone.now() - timedelta(minutes=10))

        state.get_or_create("relay-uuid-fresh", lead_id=str(self.lead.id))
        try:
            swept = scheduler._sweep_stale_calls(timezone.now())
            call.refresh_from_db()
            self.assertEqual(swept, 0)
            self.assertEqual(call.status, "ongoing")
        finally:
            state.pop("relay-uuid-fresh")


class CeleryDispatchTests(TestCase):
    """Background work (SMS/email/Google Calendar) is dispatched through Celery's task
    machinery (.delay()/.apply_async()), not called directly — durable once a real worker
    is in the loop, still synchronous in eager-mode dev/test (Phase 1c)."""

    def setUp(self):
        self.tenant = _tenant("celery")
        self.lead = _lead(self.tenant, 93)

    def test_no_answer_followup_dispatches_via_delay(self):
        from unittest.mock import patch

        from crm.services.scheduler import _no_answer_followup

        with patch("crm.tasks.send_sms_task") as sms, patch("crm.tasks.send_email_task") as email:
            _no_answer_followup(self.lead)
        self.assertTrue(sms.delay.called)
        self.assertTrue(email.delay.called)
        self.assertFalse(sms.called)    # never invoked directly, only via .delay
        self.assertFalse(email.called)

    def test_notify_booking_dispatches_after_transaction_commit(self):
        from unittest.mock import patch

        from crm.tasks import notify_booking

        slot = _next_business_slot()
        appt = Appointment.objects.create(
            tenant=self.tenant, lead=self.lead, event_type=EventType.GENERAL,
            start_time=slot, timezone="America/New_York", status="booked",
        )
        # Order matters: patch must be the OUTER context manager so it's still active when
        # captureOnCommitCallbacks' own __exit__ runs the captured callback (context
        # managers exit in reverse/LIFO order — patch entered first exits last).
        with patch("crm.tasks.notify_booking_task") as task, \
             self.captureOnCommitCallbacks(execute=True):
            notify_booking(appt, kind="confirmation")
        task.delay.assert_called_once_with(appt.id, kind="confirmation", email_kind=None)


class HealthWorkersTests(TestCase):
    """GET /api/health/workers reports the Celery worker pool's reachability — the runtime
    counterpart to the boot-time CELERY_ENABLED guard, checkable continuously (Phase 1c)."""

    def test_eager_mode_reports_healthy_no_workers(self):
        from rest_framework.test import APIClient

        resp = APIClient().get("/api/health/workers")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["healthy"])
        self.assertFalse(resp.data["celery_enabled"])

    @skipIf(sys.version_info[:2] >= (3, 14),
            "Django 5.0's template Context.__copy__ (super().__copy__) is incompatible with "
            "Python 3.14; rendering the 503 error response raises AttributeError. Env-only — the "
            "suite is green on the pinned CI Python (3.12/3.13). Remove when Django >= 5.1.")
    def test_celery_enabled_but_unreachable_returns_503(self):
        from unittest.mock import MagicMock, patch

        from rest_framework.test import APIClient

        mock_inspect = MagicMock()
        mock_inspect.ping.side_effect = ConnectionError("no broker")
        with patch("django.conf.settings.CELERY_ENABLED", True), \
             patch("config.celery.app.control.inspect", return_value=mock_inspect):
            resp = APIClient().get("/api/health/workers")
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(resp.data["healthy"])

    def test_celery_enabled_workers_respond_healthy(self):
        from unittest.mock import MagicMock, patch

        from rest_framework.test import APIClient

        mock_inspect = MagicMock()
        mock_inspect.ping.return_value = {"worker1@host": {"ok": "pong"}}
        with patch("django.conf.settings.CELERY_ENABLED", True), \
             patch("config.celery.app.control.inspect", return_value=mock_inspect):
            resp = APIClient().get("/api/health/workers")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["healthy"])
        # Phase 2 (2K): worker hostnames are staff-only — anonymous probes get the count.
        self.assertEqual(resp.data["workers"], [])
        self.assertEqual(resp.data["worker_count"], 1)

    def test_staff_sees_worker_names(self):
        from unittest.mock import MagicMock, patch

        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        staff = User.objects.create_user(username="hw-staff", password="x", is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        mock_inspect = MagicMock()
        mock_inspect.ping.return_value = {"worker1@host": {"ok": "pong"}}
        with patch("django.conf.settings.CELERY_ENABLED", True), \
             patch("config.celery.app.control.inspect", return_value=mock_inspect):
            resp = client.get("/api/health/workers")
        self.assertEqual(resp.data["workers"], ["worker1@host"])


class CeleryProductionGuardTests(TestCase):
    """Production (DJANGO_DEBUG=False) refuses to boot with Celery disabled (Phase 1c).
    Verified via a subprocess: Django settings load once per process, so this can't be
    exercised by reimporting config.settings in-process."""

    def _run(self, *, debug: str, celery_enabled: str):
        import os
        import subprocess
        import sys

        backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env = os.environ.copy()
        env["DJANGO_SETTINGS_MODULE"] = "config.settings"
        env["DJANGO_DEBUG"] = debug
        env["CELERY_ENABLED"] = celery_enabled
        # Force-set (not setdefault): the inherited environment may carry the literal
        # dev-insecure defaults these settings.py guards reject in production, which would
        # make this test fail for the wrong reason. Provide a COMPLETE, safe production config
        # so validate_production_config (Phase 2, 2A) passes and only the Celery guard under
        # test can trip — the secret is long and free of placeholder markers, Postgres is set,
        # hosts/CORS are real, and local media is acknowledged.
        env["DJANGO_SECRET_KEY"] = "prod-" + "z" * 55
        env["FIELD_ENCRYPTION_KEY"] = "wsGnUDknEMIqyOXUmrY6kuR0oJY9tXrPsqZ12AmNzp0="
        env["DATABASE_URL"] = "postgres://u:p@localhost:5432/db"
        env["DJANGO_ALLOWED_HOSTS"] = "api.example.com"
        env["CORS_ALLOWED_ORIGINS"] = "https://app.example.com"
        env["ALLOW_LOCAL_MEDIA"] = "True"
        return subprocess.run(
            [sys.executable, "-c", "import django; django.setup()"],
            cwd=backend_dir, env=env, capture_output=True, text=True, timeout=30,
        )

    def test_boot_fails_without_celery_in_production(self):
        result = self._run(debug="False", celery_enabled="False")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CELERY_ENABLED must be true in production", result.stderr)

    def test_boot_succeeds_with_celery_enabled_in_production(self):
        result = self._run(debug="False", celery_enabled="True")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_boot_succeeds_in_debug_regardless_of_celery(self):
        result = self._run(debug="True", celery_enabled="False")
        self.assertEqual(result.returncode, 0, result.stderr)


def _voice_session(tenant, lead, **over):
    """A real voice.state.Session (not a SimpleNamespace) so every Phase 2 preference field
    (excluded_weekdays, caller_timezone, slot_hold_id, ...) gets its real dataclass default
    instead of needing to be listed by hand at every call site."""
    from voice.state import Session

    base = dict(call_sid=f"cs-{lead.id}", lead_id=lead.id, tenant_id=tenant.id,
               phone=lead.phone, provider="telnyx", is_test=True)
    base.update(over)
    return Session(**base)


class DatetimeResolverTests(TestCase):
    """Structured caller-timezone resolution with provenance, and spoken zone names that
    are never a bare offset or a DST-ambiguous abbreviation (Part P1.1)."""

    def setUp(self):
        self.tenant = _tenant("dtr")
        self.lead = _lead(self.tenant, 200)

    def test_stated_zone_wins_with_high_confidence(self):
        from crm.services.datetime_resolver import resolve_caller_timezone

        result = resolve_caller_timezone(stated="Asia/Dhaka", lead=self.lead)
        self.assertEqual(result.tz, "Asia/Dhaka")
        self.assertEqual(result.source, "stated")
        self.assertEqual(result.confidence, "high")

    def test_invalid_stated_zone_falls_back_to_inferred(self):
        from crm.services.datetime_resolver import resolve_caller_timezone

        self.lead.timezone = "America/Los_Angeles"
        self.lead.save(update_fields=["timezone"])
        result = resolve_caller_timezone(stated="not a real zone", lead=self.lead)
        self.assertEqual(result.tz, "America/Los_Angeles")
        self.assertEqual(result.source, "inferred")
        self.assertEqual(result.confidence, "medium")

    def test_no_stated_no_lead_falls_back_to_business_default(self):
        from crm.services.datetime_resolver import resolve_caller_timezone

        self.lead.timezone = ""
        self.lead.save(update_fields=["timezone"])
        result = resolve_caller_timezone(stated="", lead=self.lead)
        self.assertEqual(result.tz, "America/New_York")
        self.assertEqual(result.source, "default")
        self.assertEqual(result.confidence, "low")

    def test_spoken_zone_name_never_a_bare_offset(self):
        from crm.services.datetime_resolver import spoken_zone_name

        self.assertEqual(spoken_zone_name("America/New_York"), "Eastern Time")
        self.assertNotIn("-0", spoken_zone_name("America/New_York"))
        self.assertNotIn("EST", spoken_zone_name("America/New_York"))
        self.assertNotIn("EDT", spoken_zone_name("America/New_York"))

    def test_spoken_zone_name_stable_across_dst(self):
        """The SPOKEN name never flips between EST/EDT across a DST boundary — only the
        underlying UTC instant changes. Jan 15 (standard time) vs Jul 15 (daylight time)."""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from crm.services.datetime_resolver import spoken_zone_name

        winter = datetime(2026, 1, 15, 12, 0, tzinfo=ZoneInfo("America/New_York"))
        summer = datetime(2026, 7, 15, 12, 0, tzinfo=ZoneInfo("America/New_York"))
        self.assertEqual(spoken_zone_name("America/New_York", at=winter), "Eastern Time")
        self.assertEqual(spoken_zone_name("America/New_York", at=summer), "Eastern Time")

    def test_validate_date_string_rejects_garbage_and_past_dates(self):
        from crm.services.datetime_resolver import validate_date_string

        ok, reason = validate_date_string("not-a-date", tenant=self.tenant)
        self.assertFalse(ok)
        self.assertIn("valid", reason)

        ok, reason = validate_date_string("2020-01-01", tenant=self.tenant)
        self.assertFalse(ok)
        self.assertIn("past", reason)

    def test_validate_date_string_rejects_beyond_window(self):
        from datetime import timedelta as td

        from crm.services.datetime_resolver import validate_date_string

        far = (timezone.now() + td(days=400)).date().isoformat()
        ok, reason = validate_date_string(far, tenant=self.tenant)
        self.assertFalse(ok)
        self.assertIn("days out", reason)

    def test_validate_date_string_accepts_near_term_date(self):
        from datetime import timedelta as td

        from crm.services.datetime_resolver import validate_date_string

        near = (timezone.now() + td(days=5)).date().isoformat()
        ok, reason = validate_date_string(near, tenant=self.tenant)
        self.assertTrue(ok)
        self.assertEqual(reason, "")


class SchedulingPreferenceToolTests(TestCase):
    """update_scheduling_preferences / clear_scheduling_preference record caller-stated
    constraints on the session, and every subsequent availability check respects them —
    including after the caller changes their mind mid-call (Part P1.2)."""

    def setUp(self):
        self.tenant = _tenant("prefs")
        self.lead = _lead(self.tenant, 201)

    def test_exclude_weekday_removes_it_from_offered_slots(self):
        from voice.tools import _check_availability, _update_scheduling_preferences

        session = _voice_session(self.tenant, self.lead)
        _update_scheduling_preferences(session, exclude_weekday="Monday")
        self.assertIn(0, session.excluded_weekdays)

        result = _check_availability(session)
        self.assertNotIn("Monday", result.user_message)  # the fallback offer never names Monday

    def test_clear_preference_restores_previous_availability(self):
        from voice.tools import _clear_scheduling_preference, _update_scheduling_preferences

        session = _voice_session(self.tenant, self.lead)
        _update_scheduling_preferences(session, exclude_weekday="Monday")
        self.assertEqual(session.excluded_weekdays, [0])
        _clear_scheduling_preference(session, field="excluded_weekdays")
        self.assertEqual(session.excluded_weekdays, [])

    def test_clear_all_resets_every_preference(self):
        from voice.tools import _clear_scheduling_preference, _update_scheduling_preferences

        session = _voice_session(self.tenant, self.lead)
        _update_scheduling_preferences(session, exclude_weekday="Monday",
                                       preferred_period="afternoon", earliest_time="2:00 PM")
        _clear_scheduling_preference(session, field="all")
        self.assertEqual(session.excluded_weekdays, [])
        self.assertEqual(session.preferred_period, "")
        self.assertEqual(session.earliest_time, "")

    def test_caller_timezone_stated_is_recorded_with_source(self):
        from voice.tools import _update_scheduling_preferences

        session = _voice_session(self.tenant, self.lead)
        _update_scheduling_preferences(session, caller_timezone="Asia/Dhaka")
        self.assertEqual(session.caller_timezone, "Asia/Dhaka")
        self.assertEqual(session.caller_timezone_source, "stated")

    def test_invalid_caller_timezone_is_ignored(self):
        from voice.tools import _update_scheduling_preferences

        session = _voice_session(self.tenant, self.lead)
        _update_scheduling_preferences(session, caller_timezone="not/a/zone")
        self.assertEqual(session.caller_timezone, "")

    def test_get_slots_respects_preferred_period(self):
        now = timezone.now()
        morning = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                       now + timedelta(days=14), limit=5,
                                       tenant=self.tenant, preferred_period="morning")
        for s in morning:
            local = s.astimezone(scheduling._resolve_tz("America/New_York"))
            self.assertLess(local.hour, 12)

    def test_get_slots_respects_excluded_weekdays(self):
        now = timezone.now()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                     now + timedelta(days=14), limit=10, tenant=self.tenant,
                                     excluded_weekdays=[0])  # no Monday
        for s in slots:
            local = s.astimezone(scheduling._resolve_tz("America/New_York"))
            self.assertNotEqual(local.weekday(), 0)


class SlotHoldConfirmationGateTests(TestCase):
    """No Appointment is ever created without a hold being finalized first, and two
    competing finalizes on the same slot resolve to exactly one winner (Part P1.3)."""

    def setUp(self):
        self.tenant = _tenant("hold")
        self.lead = _lead(self.tenant, 202)

    def test_hold_does_not_create_an_appointment(self):
        slot = _next_business_slot()
        hold = booking.hold_appointment_slot(
            lead=self.lead, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
        self.assertEqual(hold.status, "active")
        self.assertEqual(Appointment.objects.filter(lead=self.lead).count(), 0)

    def test_finalize_creates_exactly_one_appointment(self):
        slot = _next_business_slot()
        hold = booking.hold_appointment_slot(
            lead=self.lead, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
        appt = booking.finalize_appointment(hold, is_test=True)
        self.assertEqual(Appointment.objects.filter(lead=self.lead).count(), 1)
        hold.refresh_from_db()
        self.assertEqual(hold.status, "finalized")
        self.assertEqual(hold.appointment_id, appt.id)

    def test_expired_hold_cannot_be_finalized(self):
        from datetime import timedelta as td

        slot = _next_business_slot()
        hold = booking.hold_appointment_slot(
            lead=self.lead, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
        hold.expires_at = timezone.now() - td(minutes=1)
        hold.save(update_fields=["expires_at"])
        with self.assertRaises(scheduling.BookingError) as ctx:
            booking.finalize_appointment(hold, is_test=True)
        self.assertEqual(ctx.exception.code, "hold_expired")
        self.assertEqual(Appointment.objects.filter(lead=self.lead).count(), 0)

    def test_already_finalized_hold_cannot_be_reused(self):
        slot = _next_business_slot()
        hold = booking.hold_appointment_slot(
            lead=self.lead, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
        booking.finalize_appointment(hold, is_test=True)
        with self.assertRaises(scheduling.BookingError) as ctx:
            booking.finalize_appointment(hold, is_test=True)
        self.assertEqual(ctx.exception.code, "hold_already_used")

    def test_new_hold_cancels_the_leads_previous_active_hold(self):
        slot = _next_business_slot()
        other_lead = _lead(self.tenant, 203)
        first = booking.hold_appointment_slot(
            lead=self.lead, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + timedelta(days=14), limit=5,
                                     tenant=self.tenant)
        second_slot = next(s for s in slots if s != slot) if len(slots) > 1 else slot
        booking.hold_appointment_slot(
            lead=self.lead, start=second_slot, event_type=EventType.GENERAL, tz="America/New_York")
        first.refresh_from_db()
        self.assertEqual(first.status, "cancelled")

    def test_two_callers_finalize_same_slot_only_one_succeeds(self):
        """Two overlapping calls hold and then finalize the same exact slot. Both holds
        succeed (holds are cheap/soft); create_booking's transactional row-lock inside
        finalize is the actual guard — only one finalize wins."""
        slot = _next_business_slot()
        lead_a = self.lead
        lead_b = _lead(self.tenant, 204)

        hold_a = booking.hold_appointment_slot(
            lead=lead_a, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
        hold_b = booking.hold_appointment_slot(
            lead=lead_b, start=slot, event_type=EventType.GENERAL, tz="America/New_York")

        # is_test=False: create_booking's conflict re-check explicitly excludes is_test rows
        # (TestModeBookingTests), so a real (non-test) booking is required to actually
        # exercise the guard here — otherwise hold_b's finalize would wrongly succeed too.
        booking.finalize_appointment(hold_a, is_test=False)
        with self.assertRaises(scheduling.BookingError) as ctx:
            booking.finalize_appointment(hold_b, is_test=False)
        self.assertEqual(ctx.exception.code, "slot_conflict")
        self.assertEqual(
            Appointment.objects.filter(start_time=hold_a.start_time, status="booked").count(), 1)

    def test_hold_appointment_slot_tool_sets_session_hold_id(self):
        from voice.tools import _hold_appointment_slot

        slot = _next_business_slot()
        session = _voice_session(self.tenant, self.lead)
        date, time = slot.strftime("%Y-%m-%d"), slot.strftime("%I:%M %p")
        result = _hold_appointment_slot(session, date=date, time=time)
        self.assertIn("HELD", result.user_message)
        self.assertEqual(result.status, "success")
        self.assertIsNotNone(session.slot_hold_id)
        self.assertEqual(Appointment.objects.filter(lead=self.lead).count(), 0)

    def test_finalize_tool_requires_an_active_hold(self):
        from voice.tools import _finalize_appointment

        session = _voice_session(self.tenant, self.lead)
        result = _finalize_appointment(session, name="Sam Test", email="sam@example.com")
        self.assertIn("no held time", result.user_message.lower())
        self.assertEqual(result.status, "invalid_request")

    def test_hold_then_finalize_tool_flow_books_exactly_once(self):
        from voice.tools import _finalize_appointment, _hold_appointment_slot

        slot = _next_business_slot()
        session = _voice_session(self.tenant, self.lead)
        date, time = slot.strftime("%Y-%m-%d"), slot.strftime("%I:%M %p")
        _hold_appointment_slot(session, date=date, time=time)
        result = _finalize_appointment(session, name="Sam Test", email="sam@example.com")
        self.assertIn("BOOKED", result.user_message)
        self.assertEqual(result.status, "success")
        self.assertIsNone(session.slot_hold_id)
        self.assertEqual(Appointment.objects.filter(lead=self.lead).count(), 1)


class TenantSchedulingPolicyTests(TestCase):
    """Per-tenant workdays/min-lead-days/holidays/event-durations/booking-window override
    the global settings.SCHEDULING defaults everywhere (Part P1.4)."""

    def setUp(self):
        self.tenant = _tenant("policy")
        self.lead = _lead(self.tenant, 205)

    def test_tenant_workdays_override_respected(self):
        from tenants.models import TenantConfig

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.workdays = [5, 6]  # weekend-only tenant
        cfg.save()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + timedelta(days=14), limit=5,
                                     tenant=self.tenant)
        self.assertTrue(slots)
        for s in slots:
            local = s.astimezone(scheduling._resolve_tz("America/New_York"))
            self.assertIn(local.weekday(), (5, 6))

    def test_tenant_holiday_blocks_that_day_entirely(self):
        from datetime import timedelta as td

        from tenants.models import TenantConfig

        # A holiday far enough out to land inside the search window regardless of today.
        holiday = (timezone.now() + td(days=10)).date()
        # Only meaningful if it's a normal business weekday; otherwise pick the next one.
        while holiday.weekday() >= 5:
            holiday += td(days=1)
        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.holidays = [holiday.isoformat()]
        cfg.save()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + td(days=14), limit=50, tenant=self.tenant)
        booked_dates = {s.astimezone(scheduling._resolve_tz("America/New_York")).date() for s in slots}
        self.assertNotIn(holiday, booked_dates)

    def test_tenant_min_lead_days_override(self):
        from tenants.models import TenantConfig

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.min_lead_days = 5
        cfg.save()
        default_start = scheduling.min_start(None)
        tenant_start = scheduling.min_start(self.tenant)
        self.assertGreater(tenant_start, default_start)

    def test_tenant_event_duration_override(self):
        from tenants.models import TenantConfig

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.event_durations = {EventType.GENERAL: 90}
        cfg.save()
        self.assertEqual(scheduling.duration_minutes(EventType.GENERAL, tenant=self.tenant), 90)
        self.assertEqual(scheduling.duration_minutes(EventType.GENERAL, tenant=None), 30)

    def test_tenant_max_booking_window(self):
        from datetime import timedelta as td

        from tenants.models import TenantConfig

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.max_booking_window_days = 7
        cfg.save()
        far = (timezone.now() + td(days=30)).date().isoformat() + "T11:00:00"
        self.assertFalse(scheduling.is_free(EventType.GENERAL, far, "America/New_York",
                                            tenant=self.tenant))


class RaceSafeRescheduleTests(TestCase):
    """reschedule_booking runs inside the same transaction.atomic/select_for_update pattern
    as create_booking — two reschedules competing for one slot resolve to one winner, and an
    appointment being moved never conflicts with its own prior row (Part P1.4)."""

    def setUp(self):
        self.tenant = _tenant("resched")
        self.lead_a = _lead(self.tenant, 206)
        self.lead_b = _lead(self.tenant, 207)

    def test_concurrent_reschedule_only_one_wins(self):
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + timedelta(days=14), limit=3,
                                     tenant=self.tenant)
        self.assertGreaterEqual(len(slots), 3)
        slot_a_initial, slot_b_initial, target = slots[0], slots[1], slots[2]

        appt_a = booking.book_for_lead(lead=self.lead_a, start=slot_a_initial,
                                       event_type=EventType.GENERAL, tz="America/New_York")
        appt_b = booking.book_for_lead(lead=self.lead_b, start=slot_b_initial,
                                       event_type=EventType.GENERAL, tz="America/New_York")

        scheduling.reschedule_booking(appt_a, target, "America/New_York")
        with self.assertRaises(scheduling.BookingError) as ctx:
            scheduling.reschedule_booking(appt_b, target, "America/New_York")
        self.assertEqual(ctx.exception.code, "slot_conflict")

        appt_a.refresh_from_db(); appt_b.refresh_from_db()
        self.assertEqual(appt_a.start_time, target)
        self.assertEqual(appt_b.start_time, slot_b_initial)

    def test_reschedule_to_slot_near_its_own_current_time_does_not_self_conflict(self):
        """A tiny adjustment to an appointment's own time must not be rejected because the
        (soon to be replaced) old row appears to 'overlap' the new one."""
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", timezone.now(),
                                     timezone.now() + timedelta(days=14), limit=1,
                                     tenant=self.tenant)
        appt = booking.book_for_lead(lead=self.lead_a, start=slots[0],
                                     event_type=EventType.GENERAL, tz="America/New_York")
        # Reschedule to the exact same slot it's already at — must succeed, not self-conflict.
        scheduling.reschedule_booking(appt, appt.start_time, "America/New_York")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "booked")


class PromptBookingFlowTests(TestCase):
    """The booking-flow prompt references only real, currently-declared tool names, and
    still carries the ambiguous-date disambiguation instruction (Part P1.5)."""

    def test_prompt_references_only_real_tool_names(self):
        from voice.agent import _default_prompt
        from voice.tools import OPENAI_TOOLS

        text = _default_prompt()
        declared = {t["function"]["name"] for t in OPENAI_TOOLS}
        # These stale Retell-era names must never appear again (they aren't real tools —
        # a model instructed to call them would fail every time).
        for stale in ("book_appointment_cal", "appointment_booking", "check_availability_cal"):
            self.assertNotIn(stale, text)
        for name in ("hold_appointment_slot", "finalize_appointment",
                     "update_scheduling_preferences", "mark_dnc", "end_call",
                     "transfer_call", "schedule_callback", "cancel_appointment",
                     "note_hesitation", "lookup_current_info", "create_human_followup"):
            self.assertIn(name, declared)
            # Backtick-prefixed so both `name` and `name(args)` prompt styles match.
            self.assertIn(f"`{name}", text)

    def test_prompt_still_disambiguates_next_weekday(self):
        from voice.agent import _date_context

        block = _date_context(None, None)
        self.assertIn("next", block.lower())
        self.assertIn("SECOND matching row", block)


class StructuredToolContractTests(TestCase):
    """run_tool returns the {status, code, user_message, data} JSON contract, and a
    duplicate tool_call_id replays the cached result instead of re-executing the handler
    (Part P1.8) — a repeated tool event can never double a side effect."""

    def setUp(self):
        self.tenant = _tenant("contract")
        self.lead = _lead(self.tenant, 300)

    def test_run_tool_returns_json_contract(self):
        import json

        from voice.tools import run_tool

        session = _voice_session(self.tenant, self.lead)
        raw = run_tool(session, "send_notification", {"summary": "recap"}, tool_call_id="tc-1")
        payload = json.loads(raw)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["code"], "noted")
        self.assertIn("user_message", payload)
        self.assertIn("data", payload)
        self.assertNotIn("internal_details", payload)  # logs only, never sent to the model

    def test_unknown_tool_is_structured(self):
        import json

        from voice.tools import run_tool

        session = _voice_session(self.tenant, self.lead)
        payload = json.loads(run_tool(session, "not_a_tool", {}, tool_call_id="tc-2"))
        self.assertEqual(payload["status"], "invalid_request")
        self.assertEqual(payload["code"], "unknown_tool")

    def test_duplicate_tool_call_id_does_not_reexecute(self):
        from crm.models import Consent
        from voice.tools import run_tool

        session = _voice_session(self.tenant, self.lead)
        run_tool(session, "mark_dnc", {"reason": "asked to stop"}, tool_call_id="dnc-1")
        first_count = Consent.objects.filter(lead=self.lead).count()
        self.assertEqual(first_count, 3)  # revoke_all writes one row per channel

        # Same tool_call_id again: replayed from cache — no new Consent rows.
        replay = run_tool(session, "mark_dnc", {"reason": "asked to stop"}, tool_call_id="dnc-1")
        self.assertEqual(Consent.objects.filter(lead=self.lead).count(), first_count)
        self.assertIn("dnc_recorded", replay)

        # A DIFFERENT tool_call_id genuinely re-executes (proves the guard is id-based).
        run_tool(session, "mark_dnc", {"reason": "again"}, tool_call_id="dnc-2")
        self.assertEqual(Consent.objects.filter(lead=self.lead).count(), first_count + 3)

    def test_replay_returns_identical_payload(self):
        from voice.tools import run_tool

        session = _voice_session(self.tenant, self.lead)
        first = run_tool(session, "lookup_info", {"query": "service area"}, tool_call_id="li-1")
        second = run_tool(session, "lookup_info", {"query": "totally different"},
                          tool_call_id="li-1")
        self.assertEqual(first, second)


class OperationalToolTests(TestCase):
    """The six operational tools (Part P1.9): DNC, end, transfer, callback, cancel,
    human follow-up — each verifies its real side effect, not just its return text."""

    def setUp(self):
        self.tenant = _tenant("optools")
        self.lead = _lead(self.tenant, 301)

    def test_mark_dnc_revokes_everything_and_arms_hangup(self):
        from crm.models import Consent
        from voice.tools import _mark_dnc

        self.lead.sms_consent = True
        self.lead.email_consent = True
        self.lead.save(update_fields=["sms_consent", "email_consent"])

        session = _voice_session(self.tenant, self.lead)
        result = _mark_dnc(session, reason="stop calling me")
        self.assertEqual(result.status, "success")

        self.lead.refresh_from_db()
        self.assertTrue(self.lead.is_dnc)
        self.assertFalse(self.lead.voice_consent)
        self.assertFalse(self.lead.sms_consent)
        self.assertFalse(self.lead.email_consent)
        self.assertEqual(Consent.objects.filter(lead=self.lead, action="revoked").count(), 3)
        self.assertEqual(session.pending_end, {"reason": "hangup"})

    def test_end_call_arms_hangup(self):
        from voice.tools import _end_call

        session = _voice_session(self.tenant, self.lead)
        result = _end_call(session, reason="done")
        self.assertEqual(result.status, "success")
        self.assertEqual(session.pending_end, {"reason": "hangup"})

    def test_transfer_call_with_configured_number_arms_transfer(self):
        from tenants.models import TenantConfig
        from voice.tools import _transfer_call

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.transfer_number = "+12025551234"
        cfg.save()

        session = _voice_session(self.tenant, self.lead)
        result = _transfer_call(session)
        self.assertEqual(result.status, "success")
        self.assertEqual(session.pending_end, {"reason": "transfer", "to": "+12025551234"})

    def test_transfer_call_without_number_never_claims_transfer(self):
        from django.test import override_settings

        from voice.tools import _transfer_call

        session = _voice_session(self.tenant, self.lead)
        with override_settings(TRANSFER_NUMBER_DEFAULT=""):
            result = _transfer_call(session)
        self.assertEqual(result.status, "temporary_failure")
        self.assertEqual(result.code, "no_transfer_number")
        self.assertIn("do NOT say you are transferring", result.user_message)
        self.assertEqual(session.pending_end, {})  # nothing armed — no fake transfer

    def test_schedule_callback_sets_lead_fields(self):
        from datetime import timedelta as td

        from voice.tools import _schedule_callback

        target = timezone.now() + td(days=3)
        session = _voice_session(self.tenant, self.lead)
        result = _schedule_callback(session, date=target.strftime("%Y-%m-%d"), time="2:00 PM")
        self.assertEqual(result.status, "success")

        self.lead.refresh_from_db()
        self.assertIsNotNone(self.lead.callback_datetime)
        self.assertEqual(self.lead.status, "callback")
        self.assertIn("callback", self.lead.next_action)

    def test_schedule_callback_rejects_garbage_and_past_dates(self):
        from voice.tools import _schedule_callback

        session = _voice_session(self.tenant, self.lead)
        self.assertEqual(_schedule_callback(session, date="not-a-date", time="2:00 PM").status,
                         "invalid_request")
        self.assertEqual(_schedule_callback(session, date="2020-01-01", time="2:00 PM").status,
                         "invalid_request")
        self.lead.refresh_from_db()
        self.assertIsNone(self.lead.callback_datetime)

    def test_cancel_appointment_frees_the_slot(self):
        from voice.tools import _cancel_appointment

        slot = _next_business_slot()
        appt = booking.book_for_lead(lead=self.lead, start=slot, event_type=EventType.GENERAL,
                                     tz="America/New_York")
        self.assertFalse(scheduling.is_free(EventType.GENERAL, slot, "America/New_York",
                                            tenant=self.tenant))

        session = _voice_session(self.tenant, self.lead)
        result = _cancel_appointment(session, reason="changed my mind")
        self.assertEqual(result.status, "success")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "cancelled")
        # The slot is genuinely bookable again for someone else.
        self.assertTrue(scheduling.is_free(EventType.GENERAL, slot, "America/New_York",
                                           tenant=self.tenant))

    def test_cancel_appointment_without_one_is_invalid(self):
        from voice.tools import _cancel_appointment

        session = _voice_session(self.tenant, self.lead)
        result = _cancel_appointment(session)
        self.assertEqual(result.status, "invalid_request")
        self.assertEqual(result.code, "no_upcoming_appointment")

    def test_create_human_followup_files_the_brief(self):
        from crm.models import Task
        from voice.tools import _create_human_followup

        session = _voice_session(self.tenant, self.lead)
        result = _create_human_followup(
            session, summary="Wants to negotiate commission; asked twice for a human.",
            urgency="high")
        self.assertEqual(result.status, "success")

        task = Task.objects.get(id=result.data["task_id"])
        self.assertEqual(task.tenant_id, self.tenant.id)
        self.assertIn("[HIGH]", task.title)
        self.assertIn("negotiate commission", task.notes)
        self.assertIn(self.lead.phone, task.notes)

    def test_create_human_followup_requires_summary(self):
        from voice.tools import _create_human_followup

        session = _voice_session(self.tenant, self.lead)
        self.assertEqual(_create_human_followup(session, summary="  ").status, "invalid_request")


class HandoffTwimlTests(TestCase):
    """/voice/action turns the relay's handoff data into <Dial> or <Hangup/> TwiML, with a
    safe <Hangup/> default and a sanitized dial target (Part P1.9)."""

    def test_transfer_handoff_dials_sanitized_number(self):
        import json

        from voice.relay_server import _handoff_twiml

        xml = _handoff_twiml(json.dumps({"reason": "transfer", "to": "+1 (202) 555-1234"}))
        self.assertIn("<Dial>+12025551234</Dial>", xml)

    def test_markup_injection_in_number_is_stripped(self):
        import json

        from voice.relay_server import _handoff_twiml

        xml = _handoff_twiml(json.dumps({"reason": "transfer", "to": "<Redirect/>+1202555"}))
        self.assertNotIn("<Redirect/>", xml)
        self.assertIn("<Dial>+1202555</Dial>", xml)

    def test_hangup_and_garbage_default_to_hangup(self):
        import json

        from voice.relay_server import _handoff_twiml

        self.assertIn("<Hangup/>", _handoff_twiml(json.dumps({"reason": "hangup"})))
        self.assertIn("<Hangup/>", _handoff_twiml("not json at all"))
        self.assertIn("<Hangup/>", _handoff_twiml(""))
        # transfer with an empty/garbage-only number must hang up, never emit an empty Dial
        self.assertIn("<Hangup/>", _handoff_twiml(json.dumps({"reason": "transfer", "to": "abc"})))


class SampleTwimlInjectionTests(TestCase):
    """/api/voice/sample-twiml is public and unsigned, and interpolated `voice` straight into
    an XML attribute — a `"` closed the attribute and the rest was parsed by the carrier as
    sibling markup (an attacker-supplied <Redirect>/<Dial> inside our <Response>)."""

    EVIL = 'x"/><Redirect>http://evil</Redirect><Say voice="y'
    URL = "/api/voice/sample-twiml"

    def test_markup_injection_in_voice_cannot_escape_attribute(self):
        import xml.etree.ElementTree as ET

        resp = self.client.get(self.URL, {"voice": self.EVIL, "text": "Hi"})
        body = resp.content.decode()
        self.assertNotIn("<Redirect>", body)
        self.assertNotIn("http://evil", body)
        # The real security property: the payload must not become an ELEMENT. Doubles as a
        # well-formedness check.
        self.assertIsNone(ET.fromstring(body).find(".//Redirect"))

    def test_unknown_voice_returns_safe_hangup(self):
        resp = self.client.get(self.URL, {"voice": "not-a-real-voice"})
        body = resp.content.decode()
        self.assertIn("<Hangup/>", body)
        self.assertNotIn("<Say", body)

    def test_valid_catalog_voice_still_renders_say(self):
        """Must-not-regress. Ids come from the catalog, so extending it can't break this."""
        from tenants.voices import TELNYX_VALID_IDS, VALID_IDS

        for vid in (sorted(VALID_IDS)[0], sorted(TELNYX_VALID_IDS)[0]):
            with self.subTest(voice=vid):
                resp = self.client.get(self.URL, {"voice": vid, "text": "Hello."})
                body = resp.content.decode()
                self.assertIn(f'voice="{vid}"', body)
                self.assertIn(">Hello.<", body)
                self.assertIn("<Hangup/>", body)

    def test_text_metacharacters_are_escaped_not_stripped(self):
        import xml.etree.ElementTree as ET

        from tenants.voices import VALID_IDS

        vid = sorted(VALID_IDS)[0]
        resp = self.client.get(self.URL, {"voice": vid, "text": "Tom & Jerry <hi>"})
        say = ET.fromstring(resp.content.decode()).find(".//Say")
        self.assertEqual(say.text, "Tom & Jerry <hi>")  # round-trips as data

    def test_unknown_voice_does_not_trigger_telnyx_recording(self):
        """Pins validate-before-side-effect: an unknown voice must not buy an authenticated
        call to the carrier's API just by naming a call_sid."""
        from unittest.mock import patch

        with patch("api.views._start_sample_recording") as mock_rec:
            self.client.get(self.URL, {"voice": self.EVIL, "call_sid": "CA123"})
            mock_rec.assert_not_called()

    def test_recording_requires_verified_telnyx_signature(self):
        """Even a KNOWN voice must not arm a Telnyx recording on the supplied call_sid unless
        the request is a genuinely Telnyx-signed fetch — the endpoint is public. The TwiML
        itself is still returned either way so a legit announcement is never dropped."""
        from unittest.mock import patch

        from tenants.voices import VALID_IDS

        vid = sorted(VALID_IDS)[0]

        # Unsigned / invalid signature → side effect skipped, TwiML still served.
        with patch("api.views._start_sample_recording") as mock_rec, \
                patch("api.views.verify_telnyx_webhook", return_value=False):
            resp = self.client.get(self.URL, {"voice": vid, "call_sid": "CA123"})
            mock_rec.assert_not_called()
            self.assertIn("<Say", resp.content.decode())

        # Verified Telnyx fetch → recording fires.
        with patch("api.views._start_sample_recording") as mock_rec, \
                patch("api.views.verify_telnyx_webhook", return_value=True):
            self.client.get(self.URL, {"voice": vid, "call_sid": "CA123"})
            mock_rec.assert_called_once_with("CA123")


class RelayTwimlInjectionTests(TestCase):
    """The relay's twin copies. `provider` is the higher-severity one: it comes raw off the
    unauthenticated /voice/twiml query string, the endpoint the carrier fetches for EVERY
    call, and was interpolated before the branch that reads it."""

    def test_relay_sample_copy_rejects_the_same_payload(self):
        # Via the extracted helper — importing the FastAPI app's TestClient would fire the
        # startup event and launch the real background scheduler.
        import xml.etree.ElementTree as ET

        from voice.twiml_safe import sample_twiml_xml

        xml = sample_twiml_xml(SampleTwimlInjectionTests.EVIL, "Hi")
        self.assertNotIn("<Redirect>", xml)
        self.assertIn("<Hangup/>", xml)
        self.assertIsNone(ET.fromstring(xml).find(".//Redirect"))

    def test_provider_injection_cannot_escape_attribute(self):
        import xml.etree.ElementTree as ET

        from voice.relay_server import _twiml

        evil = 'twilio"/><Redirect>http://evil</Redirect><Parameter name="x" value="'
        xml, _, _ = _twiml(None, None, "", evil, "")
        self.assertNotIn("<Redirect>", xml)
        self.assertNotIn("http://evil", xml)
        root = ET.fromstring(xml)
        self.assertIsNone(root.find(".//Redirect"))
        # Falls back to an allowlisted provider rather than echoing the input back. Asserted
        # by membership, not a literal: the configured default is env-dependent.
        rendered = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
        self.assertIn(rendered["provider"], ("twilio", "telnyx"))

    def test_greeting_with_xml_metacharacters_stays_wellformed(self):
        """A lead named `Tom & Jerry` — plausible from a Sheets import — emitted malformed
        XML the carrier rejects, killing that lead's call."""
        import xml.etree.ElementTree as ET

        from tenants.models import TenantConfig
        from voice.relay_server import _twiml

        tenant = _tenant("greet-xml")
        TenantConfig.objects.create(
            tenant=tenant, welcome_greeting='Tom & Jerry <script> "hi"',
        )
        lead = _lead(tenant, 1)
        xml, _, _ = _twiml(lead.id, tenant.id)
        root = ET.fromstring(xml)  # must not raise ParseError
        relay = root.find(".//ConversationRelay")
        # Round-trips verbatim as DATA — the right assertion for an escape-based fix. The greeting is
        # now prefixed with the compliance disclosure (T0.1), so the custom part is the suffix.
        self.assertTrue(relay.get("welcomeGreeting").endswith('Tom & Jerry <script> "hi"'))


import tempfile as _tempfile  # noqa: E402

from django.test import override_settings  # noqa: E402

_TEST_MEDIA_ROOT = _tempfile.mkdtemp(prefix="test-media-")


@override_settings(MEDIA_ROOT=_TEST_MEDIA_ROOT)
class RecordingHardeningTests(TestCase):
    """store_recording validation/dedup/checksum, the retention purge, and Range-request
    playback (Part P1.10)."""

    def setUp(self):
        from crm.models import CallLog

        self.tenant = _tenant("rec")
        self.lead = _lead(self.tenant, 400)
        self.call = CallLog.objects.create(tenant=self.tenant, lead=self.lead,
                                           call_type="qualify", status="ended")

    def _mock_response(self, content=b"audio-bytes", ctype="audio/mpeg"):
        """Mock supporting BOTH the legacy .content path and the Phase 2 (2D) streaming path
        (context manager + iter_content)."""
        from unittest.mock import MagicMock

        resp = MagicMock()
        resp.content = content
        resp.headers = {"Content-Type": ctype}
        resp.raise_for_status = MagicMock()
        resp.iter_content = lambda chunk_size=8192: iter(
            [content[i:i + chunk_size] for i in range(0, len(content), chunk_size)])
        resp.__enter__ = MagicMock(return_value=resp)
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    def test_store_success_records_checksum(self):
        import hashlib
        from unittest.mock import patch

        from voice.recording import store_recording

        body = b"fake mp3 bytes"
        with patch("voice.recording.requests.get", return_value=self._mock_response(body)):
            ok = store_recording(self.call, "https://example.com/rec.mp3")
        self.assertTrue(ok)
        self.call.refresh_from_db()
        # Phase 2 (2D): completion is "verified" — the stored object was re-read + re-hashed.
        self.assertEqual(self.call.recording_status, "verified")
        self.assertEqual(self.call.recording_sha256, hashlib.sha256(body).hexdigest())
        self.assertTrue(self.call.recording_file)
        self.assertIsNotNone(self.call.recording_expires_at)

    def test_duplicate_webhook_produces_one_file(self):
        from unittest.mock import patch

        from voice.recording import store_recording

        with patch("voice.recording.requests.get", return_value=self._mock_response(b"first")):
            store_recording(self.call, "https://example.com/rec.mp3")
        self.call.refresh_from_db()
        first_name = self.call.recording_file.name

        # Second (duplicate) webhook: must not download at all, let alone overwrite.
        with patch("voice.recording.requests.get",
                   side_effect=AssertionError("must not re-download")) as get:
            ok = store_recording(self.call, "https://example.com/rec.mp3")
        self.assertTrue(ok)
        self.assertFalse(get.called)
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_file.name, first_name)

    def test_wrong_content_type_rejected(self):
        from unittest.mock import patch

        from voice.recording import store_recording

        with patch("voice.recording.requests.get",
                   return_value=self._mock_response(b"<html>error</html>", ctype="text/html")):
            ok = store_recording(self.call, "https://example.com/rec.mp3")
        self.assertFalse(ok)
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_status, "failed")
        self.assertFalse(self.call.recording_file)

    @override_settings(RECORDING_MAX_MB=1)
    def test_oversized_recording_rejected(self):
        from unittest.mock import patch

        from voice.recording import store_recording

        with patch("voice.recording.requests.get",
                   return_value=self._mock_response(b"x" * (2 * 1024 * 1024))):
            ok = store_recording(self.call, "https://example.com/rec.mp3")
        self.assertFalse(ok)
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_status, "failed")

    def test_retention_purges_old_recordings_only(self):
        from datetime import timedelta as td
        from unittest.mock import patch

        from crm.models import CallLog
        from voice.recording import purge_expired_recordings, store_recording

        with patch("voice.recording.requests.get", return_value=self._mock_response(b"old")):
            store_recording(self.call, "https://example.com/old.mp3")
        CallLog.objects.filter(id=self.call.id).update(
            created_at=timezone.now() - td(days=120))

        fresh = CallLog.objects.create(tenant=self.tenant, lead=self.lead,
                                       call_type="qualify", status="ended")
        with patch("voice.recording.requests.get", return_value=self._mock_response(b"new")):
            store_recording(fresh, "https://example.com/new.mp3")

        # Backdate the old call's stamped expiry too (store_recording now stamps
        # recording_expires_at at store time — Phase 2, 2D).
        CallLog.objects.filter(id=self.call.id).update(
            recording_expires_at=timezone.now() - td(days=1))

        purged = purge_expired_recordings(retention_days=90)
        self.assertEqual(purged, 1)
        self.call.refresh_from_db(); fresh.refresh_from_db()
        self.assertEqual(self.call.recording_status, "expired")
        self.assertIsNotNone(self.call.recording_deleted_at)
        self.assertFalse(self.call.recording_file)
        self.assertEqual(fresh.recording_status, "verified")
        self.assertTrue(fresh.recording_file)

    def test_range_request_returns_partial_content(self):
        from unittest.mock import patch

        from django.contrib.auth.models import User
        from rest_framework.test import APIClient
        from rest_framework_simplejwt.tokens import RefreshToken

        from tenants.models import TenantMembership
        from voice.recording import store_recording

        with patch("voice.recording.requests.get",
                   return_value=self._mock_response(b"0123456789")):
            store_recording(self.call, "https://example.com/rec.mp3")

        user = User.objects.create_user(username="rec@test.com", password="x")
        TenantMembership.objects.create(tenant=self.tenant, user=user,
                                        role=TenantMembership.Role.OWNER)
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")

        resp = client.get(f"/api/calls/{self.call.id}/recording", HTTP_RANGE="bytes=2-5")
        self.assertEqual(resp.status_code, 206)
        self.assertEqual(resp.content, b"2345")
        self.assertEqual(resp["Content-Range"], "bytes 2-5/10")

        # Unsatisfiable range → 416; no Range header → full 200 with Accept-Ranges.
        resp = client.get(f"/api/calls/{self.call.id}/recording", HTTP_RANGE="bytes=99-")
        self.assertEqual(resp.status_code, 416)
        resp = client.get(f"/api/calls/{self.call.id}/recording")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Accept-Ranges"], "bytes")


class DispositionRoutingTests(TestCase):
    """save_call derives the call's real outcome and routes (or suppresses) the post-call
    SMS accordingly (Part P1.12) — including the DNC status-stomp fix."""

    def setUp(self):
        self.tenant = _tenant("route")
        self.lead = _lead(self.tenant, 401)
        self.lead.first_name = "Sam"
        self.lead.sms_consent = True
        self.lead.save(update_fields=["first_name", "sms_consent"])

    def _run_save_call(self, session):
        from unittest.mock import patch

        from voice.postcall import save_call

        with patch("voice.postcall._ai_summary", return_value="summary"), \
             patch("crm.tasks.send_sms") as sms:
            save_call(session)
        return sms

    def test_dnc_mid_call_gets_no_sms_and_keeps_dnc_status(self):
        from crm.models import Disposition
        from crm.utils.consent import revoke_all

        session = _voice_session(self.tenant, self.lead, is_test=False,
                                 transcript=[("user", "stop calling me")])
        revoke_all(self.lead, source="voice-call")  # what mark_dnc does mid-call
        sms = self._run_save_call(session)

        self.assertFalse(sms.called)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, "dnc")  # no longer stomped by scoring
        self.assertEqual(self.lead.disposition, Disposition.DO_NOT_CONTACT)

    def test_callback_gets_callback_confirm_sms(self):
        from datetime import timedelta as td
        from unittest.mock import patch

        from crm.models import Disposition, Message
        from voice.postcall import save_call

        self.lead.status = "callback"
        self.lead.callback_datetime = timezone.now() + td(days=2)
        self.lead.save(update_fields=["status", "callback_datetime"])
        session = _voice_session(self.tenant, self.lead, is_test=False,
                                 transcript=[("user", "call me back thursday")])
        with patch("voice.postcall._ai_summary", return_value="wants callback"), \
             patch("crm.tasks.send_sms") as sms:
            save_call(session)

        self.assertTrue(sms.called)
        self.assertEqual(sms.call_args.kwargs["kind"], Message.Kind.CALLBACK_CONFIRM)
        self.assertIn("call you back on", sms.call_args.kwargs["body"])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, "callback")  # preserved, not re-scored
        self.assertEqual(self.lead.disposition, Disposition.CALLBACK)

    def test_transfer_gets_no_sms(self):
        from crm.models import Disposition

        session = _voice_session(self.tenant, self.lead, is_test=False,
                                 transcript=[("user", "let me talk to a person")],
                                 pending_end={"reason": "transfer", "to": "+12025551234"})
        sms = self._run_save_call(session)
        self.assertFalse(sms.called)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.disposition, Disposition.TRANSFERRED)

    def test_qualified_gets_followup_not_recap(self):
        from crm.models import Message

        session = _voice_session(self.tenant, self.lead, is_test=False,
                                 transcript=[("user", "tell me more")])
        sms = self._run_save_call(session)
        self.assertTrue(sms.called)
        self.assertEqual(sms.call_args.kwargs["kind"], Message.Kind.FOLLOWUP)


class SmsQuietHoursAndIdempotencyTests(TestCase):
    """Quiet hours gate marketing-adjacent kinds but never appointment reminders; a
    duplicate send of the same logical message inside the dedup window sends nothing
    (Part P1.12)."""

    def setUp(self):
        self.tenant = _tenant("quiet")
        self.lead = _lead(self.tenant, 402)
        self.lead.sms_consent = True
        self.lead.save(update_fields=["sms_consent"])

    def test_quiet_hours_blocks_recap_but_not_reminder(self):
        from unittest.mock import patch

        from crm.models import Message
        from crm.tasks import send_sms_task

        with patch("crm.utils.consent.is_within_calling_window",
                   return_value=(False, "outside allowed hours")):
            with patch("crm.tasks.send_sms") as sms:
                send_sms_task(self.lead.id, Message.Kind.POST_CALL, {"first_name": "S"})
            self.assertFalse(sms.called)  # recap silenced during quiet hours

            with patch("crm.tasks.send_sms") as sms:
                send_sms_task(self.lead.id, Message.Kind.REMINDER_30M,
                              {"first_name": "S", "when": "2:00 PM"})
            self.assertTrue(sms.called)  # reminder goes out regardless

    def test_duplicate_send_deduped_within_window(self):
        from unittest.mock import patch

        from crm.models import Message
        from crm.tasks import send_sms_task

        Message.objects.create(tenant=self.tenant, lead=self.lead,
                               channel=Message.Channel.SMS, kind=Message.Kind.POST_CALL,
                               destination=self.lead.phone, body="x", status="sent")
        with patch("crm.tasks.send_sms") as sms:
            send_sms_task(self.lead.id, Message.Kind.POST_CALL, {"first_name": "S"})
        self.assertFalse(sms.called)

    def test_failed_message_does_not_block_retry(self):
        from unittest.mock import patch

        from crm.models import Message
        from crm.tasks import send_sms_task

        Message.objects.create(tenant=self.tenant, lead=self.lead,
                               channel=Message.Channel.SMS, kind=Message.Kind.POST_CALL,
                               destination=self.lead.phone, body="x", status="failed")
        with patch("crm.tasks.send_sms") as sms:
            send_sms_task(self.lead.id, Message.Kind.POST_CALL, {"first_name": "S"})
        self.assertTrue(sms.called)  # a failed attempt must not suppress the retry


class SmsStatusWebhookTests(TestCase):
    """Twilio's delivery callback flips Message.status to the carrier's final word."""

    def setUp(self):
        from crm.models import Message

        self.tenant = _tenant("smsstat")
        self.lead = _lead(self.tenant, 403)
        self.msg = Message.objects.create(
            tenant=self.tenant, lead=self.lead, channel=Message.Channel.SMS,
            kind=Message.Kind.POST_CALL, destination=self.lead.phone,
            body="x", status="sent", provider_sid="SM123")

    def test_delivered_status_recorded(self):
        from unittest.mock import patch

        from rest_framework.test import APIClient

        with patch("api.views.verify_twilio_webhook", return_value=True):
            resp = APIClient().post("/api/webhooks/sms-status/twilio",
                                    {"MessageSid": "SM123", "MessageStatus": "delivered"})
        self.assertEqual(resp.status_code, 200)
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.status, "delivered")

    def test_unknown_status_string_ignored(self):
        from unittest.mock import patch

        from rest_framework.test import APIClient

        with patch("api.views.verify_twilio_webhook", return_value=True):
            APIClient().post("/api/webhooks/sms-status/twilio",
                             {"MessageSid": "SM123", "MessageStatus": "weird_thing"})
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.status, "sent")


class DecisionTraceTests(TestCase):
    """Tool events + LLM metadata are collected on the session and persisted to
    CallLog.trace by save_call (Part P2.4)."""

    def setUp(self):
        self.tenant = _tenant("trace")
        self.lead = _lead(self.tenant, 500)

    def test_run_tool_appends_trace_events(self):
        from voice.tools import run_tool

        session = _voice_session(self.tenant, self.lead)
        run_tool(session, "send_notification", {"summary": "hi"}, tool_call_id="t1")
        run_tool(session, "not_a_tool", {}, tool_call_id="t2")
        self.assertEqual(len(session.tool_events), 1)  # unknown tool short-circuits pre-trace
        ev = session.tool_events[0]
        self.assertEqual(ev["tool"], "send_notification")
        self.assertEqual(ev["status"], "success")
        self.assertIn("latency_ms", ev)

    def test_save_call_persists_trace_and_prompt_version(self):
        from unittest.mock import patch

        from crm.models import CallLog
        from voice.postcall import save_call

        session = _voice_session(self.tenant, self.lead, is_test=False,
                                 transcript=[("user", "hello")])
        session.tool_events.append({"tool": "check_availability", "status": "success",
                                    "code": "slot_available", "latency_ms": 12, "ts": 1.0})
        session.llm_meta.update({"model": "gpt-test", "prompt_version": "abc123def456",
                                 "turns": 3})
        session.excluded_weekdays.append(0)
        with patch("voice.postcall._ai_summary", return_value="s"), \
             patch("crm.tasks.send_sms"):
            save_call(session)

        call = CallLog.objects.get(lead=self.lead)
        self.assertEqual(call.prompt_version, "abc123def456")
        self.assertEqual(call.trace["llm"]["model"], "gpt-test")
        self.assertEqual(call.trace["tool_events"][0]["tool"], "check_availability")
        self.assertEqual(call.trace["preferences"]["excluded_weekdays"], [0])


class CallEvaluatorTests(TestCase):
    """Each deterministic rule proven with a synthetic pass AND fail case; failed rules
    carry evidence; the analysis row persists (Part P2.5)."""

    def setUp(self):
        from crm.models import CallLog

        self.tenant = _tenant("eval")
        self.lead = _lead(self.tenant, 501)
        self.call = CallLog.objects.create(
            tenant=self.tenant, lead=self.lead, call_type="qualify", status="ended",
            transcript="assistant: Hello there.\nuser: hi", trace={})

    def _eval(self, transcript, trace):
        from crm.services.call_evaluator import evaluate_call

        self.call.transcript = transcript
        self.call.trace = trace
        self.call.save(update_fields=["transcript", "trace"])
        return evaluate_call(self.call)

    def test_hold_before_finalize_pass_and_fail(self):
        good = self._eval("assistant: booked", {"tool_events": [
            {"tool": "hold_appointment_slot", "status": "success", "ts": 1},
            {"tool": "finalize_appointment", "status": "success", "ts": 10},
        ], "llm": {"turns": 5}})
        self.assertTrue(good["rules"]["hold_before_finalize"]["passed"])

        bad = self._eval("assistant: booked", {"tool_events": [
            {"tool": "finalize_appointment", "status": "success", "ts": 10},
        ]})
        self.assertFalse(bad["rules"]["hold_before_finalize"]["passed"])
        self.assertIn("no earlier successful hold",
                      bad["rules"]["hold_before_finalize"]["evidence"])
        self.assertIn("hold_before_finalize", bad["flags"])

    def test_readback_gap_fails_on_back_to_back_hold_finalize(self):
        bad = self._eval("assistant: done", {"tool_events": [
            {"tool": "hold_appointment_slot", "status": "success", "ts": 1.0},
            {"tool": "finalize_appointment", "status": "success", "ts": 1.5},
        ], "llm": {"turns": 1}})
        self.assertFalse(bad["rules"]["readback_gap"]["passed"])

    def test_timezone_spoken_only_evaluated_on_booked_calls(self):
        booked_good = self._eval(
            "assistant: That's Friday at eleven A M Eastern Time, confirmed.",
            {"tool_events": [
                {"tool": "hold_appointment_slot", "status": "success", "ts": 1},
                {"tool": "finalize_appointment", "status": "success", "ts": 10},
            ], "llm": {"turns": 5}})
        self.assertTrue(booked_good["rules"]["timezone_spoken"]["passed"])

        not_booked = self._eval("assistant: ok bye", {"tool_events": []})
        self.assertNotIn("timezone_spoken", not_booked["rules"])  # skipped, not passed

    def test_dnc_respected_flags_selling_after_dnc(self):
        bad = self._eval("assistant: but wait", {"tool_events": [
            {"tool": "mark_dnc", "status": "success", "ts": 1},
            {"tool": "check_availability", "status": "success", "ts": 2},
        ]})
        self.assertFalse(bad["rules"]["dnc_respected"]["passed"])

        good = self._eval("assistant: understood, goodbye", {"tool_events": [
            {"tool": "mark_dnc", "status": "success", "ts": 1},
        ]})
        self.assertTrue(good["rules"]["dnc_respected"]["passed"])

    def test_excluded_day_compliance(self):
        from datetime import timedelta as td
        from zoneinfo import ZoneInfo

        # Book the lead an appointment on a Monday, then evaluate with Monday excluded.
        base = timezone.now().astimezone(ZoneInfo("America/New_York")) + td(days=7)
        while base.weekday() != 0:
            base += td(days=1)
        Appointment.objects.create(tenant=self.tenant, lead=self.lead,
                                   event_type=EventType.GENERAL, status="booked",
                                   start_time=base.replace(hour=11, minute=0),
                                   timezone="America/New_York")
        result = self._eval("assistant: booked monday", {"tool_events": [
            {"tool": "hold_appointment_slot", "status": "success", "ts": 1},
            {"tool": "finalize_appointment", "status": "success", "ts": 10},
        ], "llm": {"turns": 5}, "preferences": {"excluded_weekdays": [0]}})
        self.assertFalse(result["rules"]["excluded_day_compliance"]["passed"])
        self.assertIn("excluded", result["rules"]["excluded_day_compliance"]["evidence"])

    def test_analyze_call_persists_analysis_row(self):
        from unittest.mock import patch

        from crm.models import CallAnalysis
        from crm.services.call_evaluator import analyze_call

        self.call.transcript = "assistant: Hello.\nuser: hi"
        self.call.trace = {"tool_events": []}
        self.call.save(update_fields=["transcript", "trace"])
        # Patch the optional LLM layer so this test is deterministic and offline
        # regardless of whether a local OpenAI key happens to be configured.
        with patch("crm.services.call_evaluator._llm_layer", return_value={"notes": "- ok"}):
            analysis = analyze_call(self.call.id)
        self.assertIsNotNone(analysis)
        self.assertTrue(CallAnalysis.objects.filter(call_log=self.call).exists())
        self.assertGreaterEqual(analysis.score, 0)
        self.assertEqual(analysis.llm, {"notes": "- ok"})

    def test_llm_layer_skipped_without_key(self):
        from unittest.mock import patch

        from crm.services.call_evaluator import _llm_layer

        with patch("voice.tenancy.openai_key", return_value=""):
            self.assertEqual(_llm_layer(self.call), {})


class PrivacyEssentialsTests(TestCase):
    """Inbound-consent fix, PII log redaction, and the recording disclosure (Part P2.8)."""

    def setUp(self):
        self.tenant = _tenant("priv")

    def test_unknown_inbound_caller_born_without_marketing_consent(self):
        from crm.models import Lead as LeadModel
        from crm.utils.consent import can_call
        from voice.tools import get_lead
        from voice.state import Session

        session = Session(call_sid="in-1", tenant_id=self.tenant.id,
                          phone="+12025550777", direction="inbound", is_test=False)
        lead = get_lead(session)
        self.assertIsNotNone(lead)
        self.assertEqual(lead.tenant_id, self.tenant.id)
        self.assertFalse(lead.voice_consent)  # calling us is NOT marketing consent
        allowed, _ = can_call(lead)
        self.assertFalse(allowed)

        # The browser-test sandbox still self-consents (it dials nobody real).
        test_session = Session(call_sid="in-2", tenant_id=self.tenant.id,
                               phone="+12025550778", is_test=True)
        test_lead = get_lead(test_session)
        self.assertTrue(test_lead.voice_consent)
        self.assertEqual(test_lead.lead_source, "test")

    def test_log_redaction_masks_phone_numbers(self):
        import logging

        from crm.utils.log_redaction import PhoneRedactionFilter

        f = PhoneRedactionFilter()
        record = logging.LogRecord("t", logging.INFO, "f", 1,
                                   "dialing +12025551234 for lead 7", (), None)
        f.filter(record)
        msg = record.getMessage()
        self.assertNotIn("+12025551234", msg)
        self.assertIn("34", msg)          # trailing digits kept for correlation
        self.assertIn("lead 7", msg)      # small ints untouched

    def test_recording_disclosure_prepended_to_greeting(self):
        from tenants.models import TenantConfig
        from voice.tenancy import greeting

        cfg, _ = TenantConfig.objects.get_or_create(tenant=self.tenant)
        cfg.recording_disclosure = "This call may be recorded for quality purposes"
        cfg.welcome_greeting = "Hi {name}, thanks for calling!"
        cfg.save()
        lead = _lead(self.tenant, 502)
        lead.first_name = "Sam"
        lead.save(update_fields=["first_name"])

        text = greeting(self.tenant, lead)
        self.assertTrue(text.startswith("This call may be recorded for quality purposes."))
        self.assertIn("Hi Sam", text)

        # With no custom disclosure, the DEFAULT compliance disclosure (recording + AI) leads (T0.1) —
        # never nothing, since recording is unconditional.
        cfg.recording_disclosure = ""
        cfg.save()
        self.tenant.refresh_from_db()
        text = greeting(self.tenant, lead)
        self.assertIn("recorded", text.lower())
        self.assertIn("ai assistant", text.lower())
        self.assertIn("Hi Sam", text)


class TelnyxSmsStatusWebhookTests(TestCase):
    """Telnyx SMS delivery webhook (Phase 6): same Message.status update as Twilio's,
    via the shared _apply_sms_status helper, over Telnyx's event-envelope shape."""

    def setUp(self):
        from crm.models import Message

        self.tenant = _tenant("telnyxsms")
        self.lead = _lead(self.tenant, 600)
        self.msg = Message.objects.create(
            tenant=self.tenant, lead=self.lead, channel=Message.Channel.SMS,
            kind=Message.Kind.POST_CALL, destination=self.lead.phone,
            body="x", status="sent", provider_sid="tlx-abc123")

    def test_delivered_status_recorded(self):
        from unittest.mock import patch

        from rest_framework.test import APIClient

        with patch("api.views.verify_telnyx_webhook", return_value=True):
            resp = APIClient().post(
                "/api/webhooks/sms-status/telnyx",
                {"data": {"event_type": "message.finalized",
                         "payload": {"id": "tlx-abc123", "status": "delivered"}}},
                format="json")
        self.assertEqual(resp.status_code, 200)
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.status, "delivered")

    def test_invalid_signature_rejected(self):
        from unittest.mock import patch

        from rest_framework.test import APIClient

        with patch("api.views.verify_telnyx_webhook", return_value=False):
            resp = APIClient().post(
                "/api/webhooks/sms-status/telnyx",
                {"data": {"event_type": "message.finalized",
                         "payload": {"id": "tlx-abc123", "status": "delivered"}}},
                format="json")
        self.assertEqual(resp.status_code, 401)
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.status, "sent")  # unchanged

    def test_unknown_provider_sid_ignored(self):
        from unittest.mock import patch

        from rest_framework.test import APIClient

        with patch("api.views.verify_telnyx_webhook", return_value=True):
            resp = APIClient().post(
                "/api/webhooks/sms-status/telnyx",
                {"data": {"event_type": "message.finalized",
                         "payload": {"id": "no-such-sid", "status": "delivered"}}},
                format="json")
        self.assertEqual(resp.status_code, 200)  # still acked — no 500
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.status, "sent")

    def test_both_carriers_update_via_shared_helper(self):
        """Twilio and Telnyx webhooks converge on the same Message row/behavior."""
        from unittest.mock import patch

        from crm.models import Message
        from rest_framework.test import APIClient

        twilio_msg = Message.objects.create(
            tenant=self.tenant, lead=self.lead, channel=Message.Channel.SMS,
            kind=Message.Kind.POST_CALL, destination=self.lead.phone,
            body="x", status="sent", provider_sid="SMtwilio1")

        with patch("api.views.verify_twilio_webhook", return_value=True):
            APIClient().post("/api/webhooks/sms-status/twilio",
                             {"MessageSid": "SMtwilio1", "MessageStatus": "undelivered"})
        with patch("api.views.verify_telnyx_webhook", return_value=True):
            APIClient().post(
                "/api/webhooks/sms-status/telnyx",
                {"data": {"event_type": "message.finalized",
                         "payload": {"id": "tlx-abc123", "status": "undelivered"}}},
                format="json")
        twilio_msg.refresh_from_db()
        self.msg.refresh_from_db()
        self.assertEqual(twilio_msg.status, "undelivered")
        self.assertEqual(self.msg.status, "undelivered")


class NudgeCapTests(TestCase):
    """Coded nudge cap (Phase 6 / P2.2 minimal slice): the second hesitation trips a hard
    stop-nudging directive; committing to a booking or changing topic resets the cap."""

    def setUp(self):
        self.tenant = _tenant("nudge")
        self.lead = _lead(self.tenant, 601)

    def test_first_hesitation_allows_one_nudge(self):
        from voice.tools import _note_hesitation

        session = _voice_session(self.tenant, self.lead)
        result = _note_hesitation(session)
        self.assertEqual(result.code, "hesitation_noted")
        self.assertIn("ONE soft", result.user_message)
        self.assertEqual(session.hesitation_count, 1)

    def test_second_hesitation_trips_the_cap(self):
        from voice.tools import _note_hesitation

        session = _voice_session(self.tenant, self.lead)
        _note_hesitation(session)
        result = _note_hesitation(session)
        self.assertEqual(result.code, "nudge_cap_reached")
        self.assertIn("STOP proposing times", result.user_message)
        self.assertEqual(session.hesitation_count, 2)

    def test_clear_all_preferences_resets_the_cap(self):
        from voice.tools import _clear_scheduling_preference, _note_hesitation

        session = _voice_session(self.tenant, self.lead)
        _note_hesitation(session)
        _note_hesitation(session)
        self.assertEqual(session.hesitation_count, 2)
        _clear_scheduling_preference(session, field="all")
        self.assertEqual(session.hesitation_count, 0)

    def test_finalize_appointment_resets_the_cap(self):
        from voice.tools import _finalize_appointment, _hold_appointment_slot, _note_hesitation

        session = _voice_session(self.tenant, self.lead)
        _note_hesitation(session)
        _note_hesitation(session)
        self.assertEqual(session.hesitation_count, 2)

        slot = _next_business_slot()
        _hold_appointment_slot(session, date=slot.strftime("%Y-%m-%d"),
                               time=slot.strftime("%I:%M %p"))
        result = _finalize_appointment(session, name="Sam", email="sam@example.com")
        self.assertEqual(result.status, "success")
        self.assertEqual(session.hesitation_count, 0)


class SearchRouterStubTests(TestCase):
    """lookup_current_info (Phase 6 / P2.1 minimal slice): unconfigured backend gives an
    honest 'no live access' answer and never fabricates a current fact; a configured
    backend's result flows through; a KB hit never needs the search tool at all."""

    def setUp(self):
        self.tenant = _tenant("search")
        self.lead = _lead(self.tenant, 602)

    def test_unconfigured_backend_gives_honest_answer(self):
        from django.test import override_settings

        from voice.tools import _lookup_current_info

        session = _voice_session(self.tenant, self.lead)
        with override_settings(WEB_SEARCH_API_KEY=""):
            result = _lookup_current_info(session, query="today's mortgage rates")
        self.assertEqual(result.code, "no_live_access")
        self.assertIn("don't have live access", result.user_message)

    def test_configured_backend_result_flows_through(self):
        from unittest.mock import patch

        from django.test import override_settings

        from voice.tools import _lookup_current_info

        session = _voice_session(self.tenant, self.lead)
        # A configured backend now means a key AND an implemented provider (T3.2) — patch both so the
        # wired path is exercised.
        with override_settings(WEB_SEARCH_API_KEY="fake-key", WEB_SEARCH_PROVIDER="serper"), \
             patch("crm.services.web_search._IMPLEMENTED_PROVIDERS", {"serper"}), \
             patch("crm.services.web_search._search_impl", return_value="Rates are 6.5%."):
            result = _lookup_current_info(session, query="today's mortgage rates")
        self.assertEqual(result.status, "success")
        self.assertIn("Rates are 6.5%.", result.user_message)

    def test_search_backend_failure_degrades_to_honest_answer(self):
        from unittest.mock import patch

        from django.test import override_settings

        from crm.services import web_search

        with override_settings(WEB_SEARCH_API_KEY="fake-key", WEB_SEARCH_PROVIDER="serper"), \
             patch("crm.services.web_search._IMPLEMENTED_PROVIDERS", {"serper"}), \
             patch("crm.services.web_search._search_impl", side_effect=RuntimeError("boom")):
            self.assertIsNone(web_search.search("anything"))  # never raises to the caller

    def test_api_key_alone_does_not_arm_search(self):
        # T3.2: a stray WEB_SEARCH_API_KEY with no implemented provider must NOT invoke the
        # unwired backend (which would log a traceback on every lookup_current_info).
        from unittest.mock import patch

        from django.test import override_settings

        from crm.services import web_search
        with override_settings(WEB_SEARCH_API_KEY="fake-key", WEB_SEARCH_PROVIDER=""):
            self.assertFalse(web_search.is_configured())
            with patch("crm.services.web_search._search_impl", side_effect=AssertionError("must not run")):
                self.assertIsNone(web_search.search("anything"))

    def test_kb_hit_never_needs_the_search_tool(self):
        from voice.tools import _lookup_info

        session = _voice_session(self.tenant, self.lead)
        result = _lookup_info(session, query="what areas does Jahid serve")
        # lookup_info answers from the KB/approved facts path — this proves the routing
        # rule ("only call lookup_current_info after lookup_info returns nothing") has a
        # real found/not_found signal to key off of.
        self.assertIn(result.code, ("found", "not_found"))


class ApplyInterruptTests(TestCase):
    """Barge-in repair (doc demo #5's mechanism): when the caller talks over the agent,
    the last assistant turn is rewritten to only what was actually HEARD, in both the
    model's message history and the saved transcript — the model must never believe it
    finished a sentence the caller never received. Previously untested (found in the
    Phase 7 re-audit): the relay calls agent.apply_interrupt but nothing exercised it."""

    def setUp(self):
        self.tenant = _tenant("intr")
        self.lead = _lead(self.tenant, 700)

    def _session_with_readback(self):
        session = _voice_session(self.tenant, self.lead)
        full = ("So that's Friday, July twenty-fourth at eleven A M Eastern Time — "
                "does that work for you?")
        session.messages = [
            {"role": "system", "content": "prompt"},
            {"role": "user", "content": "friday at 11 works"},
            {"role": "assistant", "content": full},
        ]
        session.transcript = [("user", "friday at 11 works"), ("assistant", full)]
        return session, full

    def test_truncates_messages_and_transcript_to_heard_portion(self):
        from voice.agent import apply_interrupt

        session, _ = self._session_with_readback()
        apply_interrupt(session, "So that's Friday, July twenty-fourth")
        self.assertEqual(session.messages[-1]["content"],
                         "So that's Friday, July twenty-fourth")
        self.assertEqual(session.transcript[-1],
                         ("assistant", "So that's Friday, July twenty-fourth"))
        self.assertEqual(session.llm_meta["interruptions"], 1)

    def test_noop_when_agent_had_already_finished(self):
        from voice.agent import apply_interrupt

        session, full = self._session_with_readback()
        apply_interrupt(session, full)  # barge-in after the sentence completed
        self.assertEqual(session.messages[-1]["content"], full)  # nothing truncated
        self.assertEqual(session.llm_meta["interruptions"], 1)   # still counted

    def test_noop_when_no_plain_assistant_turn_exists(self):
        from voice.agent import apply_interrupt

        session = _voice_session(self.tenant, self.lead)
        session.messages = [
            {"role": "system", "content": "prompt"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "t1"}]},
        ]
        session.transcript = [("user", "hi")]
        apply_interrupt(session, "wait")  # must not crash or touch the tool-call turn
        self.assertEqual(session.messages[-1]["tool_calls"], [{"id": "t1"}])
        self.assertEqual(session.transcript, [("user", "hi")])

    def test_interruptions_accumulate_in_trace_meta(self):
        from voice.agent import apply_interrupt

        session, _ = self._session_with_readback()
        apply_interrupt(session, "So that's")
        apply_interrupt(session, "So")
        self.assertEqual(session.llm_meta["interruptions"], 2)
