"""
Phase 1 regression gaps (workstream 1E) — scenarios NOT already covered by
api/tests/test_regression_scenarios.py:

(a) a DNC recorded MID-CALL (the real mark_dnc tool) survives post-call scoring —
    voice.postcall.save_call must never flip the lead back to a sales status;
(b) an unknown INBOUND caller gets NO marketing/outbound consent on ANY channel
    (scenario 9 already pins voice_consent/can_call at creation; here: sms/email
    consent, and the post-call pipeline's consent gate refusing the follow-up SMS);
(c) rescheduling an appointment to a time overlapping its OWN current slot must not
    falsely conflict with itself (the exclude_pk path in scheduling/reschedule);
(d) the generated pre-call script and the rendered system prompt reference no
    hallucinated/undefined tool names — everything referenced exists in
    voice.tools.OPENAI_TOOLS, and the advertised contract matches the handlers.

Deterministic — no network, no OpenAI:
- transcripts are kept under 80 chars so voice.postcall._ai_summary's LLM branch
  is never entered;
- script generation is forced onto its deterministic fallback by patching the
  OpenAI client factory;
- rag.context_for short-circuits before embedding when the tenant KB is empty;
- SMS dispatch is patched at the task boundary (no Celery broker dependency).
"""
import json
import re
from datetime import timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from crm.models import CallLog, Disposition, Lead, Message, UrgencyScore
from crm.services import scheduling
from crm.services.scheduling import EventType
from tenants.models import Tenant

TZ = "America/New_York"


def _tenant(slug):
    from django.contrib.auth.models import User

    user = User.objects.create_user(username=f"u_{slug}@t.com", email=f"{slug}@t.com",
                                    password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug,
                                 status=Tenant.Status.TRIAL)


def _lead(tenant, n, **over):
    fields = dict(tenant=tenant, phone=f"+1202556{n:04d}", voice_consent=True,
                  timezone=TZ)
    fields.update(over)
    return Lead.objects.create(**fields)


def _session(tenant, *, lead=None, phone="", **over):
    from voice.state import Session

    base = dict(call_sid=f"p1e-{tenant.id}-{phone or (lead.phone if lead else 'x')}",
                lead_id=(lead.id if lead else None), tenant_id=tenant.id,
                phone=(phone or (lead.phone if lead else "")), provider="telnyx",
                is_test=True)
    base.update(over)
    return Session(**base)


def _next_slot(tenant):
    now = timezone.now()
    slots = scheduling.get_slots(EventType.GENERAL, TZ, now, now + timedelta(days=14),
                                 limit=1, tenant=tenant)
    assert slots, "expected an open slot"
    return slots[0]


class MidCallDncSurvivesPostCallScoringTests(TestCase):
    """(a) 'Stop calling me' mid-call is authoritative: the generic post-call scoring in
    save_call previously flipped the lead's status back to a sales status right after the
    mark_dnc tool had set it."""

    def test_post_call_scoring_does_not_overwrite_mid_call_dnc(self):
        from crm.utils.consent import can_call
        from voice import postcall, tools

        tenant = _tenant("p1e-dnc")
        lead = _lead(tenant, 1, status="contacted")
        session = _session(tenant, lead=lead, is_test=False, direction="outbound")

        # Mid-call: the caller asks to stop — the REAL tool runs (revoke_all + audit).
        out = json.loads(tools.run_tool(session, "mark_dnc",
                                        {"reason": "asked to stop"}, tool_call_id="tc-1"))
        self.assertEqual(out["status"], "success")
        lead.refresh_from_db()
        self.assertEqual(lead.status, "dnc")
        self.assertTrue(lead.is_dnc)

        # Call ends → post-call scoring runs. Transcript stays < 80 chars so the
        # LLM-summary branch is never entered (no network).
        session.transcript = [("assistant", "Hi"), ("user", "stop calling me"),
                              ("assistant", "Understood, goodbye.")]
        with patch("crm.tasks.send_sms_task") as sms_task:
            postcall.save_call(session)

        lead.refresh_from_db()
        # The regression: status must still be dnc — not contacted/nurture/booked.
        self.assertEqual(lead.status, "dnc")
        self.assertTrue(lead.is_dnc)
        self.assertEqual(lead.disposition, Disposition.DO_NOT_CONTACT)
        self.assertEqual(lead.urgency_score, UrgencyScore.UNQUALIFIED)
        self.assertFalse(lead.voice_consent)
        allowed, _ = can_call(lead)
        self.assertFalse(allowed)

        # A DNC outcome gets silence — no post-call SMS dispatch of any kind.
        self.assertFalse(sms_task.delay.called)
        log = CallLog.objects.get(lead=lead)
        self.assertEqual(log.disposition, Disposition.DO_NOT_CONTACT)
        self.assertTrue(any(e.get("tool") == "mark_dnc"
                            for e in log.trace.get("tool_events", [])))


class InboundCallerNoMarketingConsentTests(TestCase):
    """(b) An unknown INBOUND caller must not be auto-granted marketing consent on ANY
    channel. Scenario 9 pins voice_consent/can_call at lead creation; this covers the
    sms/email side and the post-call pipeline, where the follow-up SMS attempt must be
    refused by the consent gate rather than sent."""

    def test_inbound_lead_has_no_sms_or_email_consent(self):
        from crm.utils.consent import can_email, can_sms
        from voice.tools import get_lead

        tenant = _tenant("p1e-inb1")
        session = _session(tenant, phone="+12025560177", is_test=False,
                           direction="inbound")

        lead = get_lead(session)
        self.assertFalse(lead.voice_consent)
        self.assertFalse(lead.sms_consent)
        self.assertFalse(lead.email_consent)
        ok_sms, reason_sms = can_sms(lead)
        self.assertFalse(ok_sms)
        self.assertIn("consent", reason_sms)
        ok_email, _ = can_email(lead)
        self.assertFalse(ok_email)

    def test_post_call_pipeline_does_not_text_unconsented_inbound_caller(self):
        from crm.tasks import send_sms_task
        from crm.utils.consent import can_call
        from voice import postcall
        from voice.tools import get_lead

        tenant = _tenant("p1e-inb2")
        session = _session(tenant, phone="+12025560178", is_test=False,
                           direction="inbound")
        lead = get_lead(session)

        # They talked (< 80 chars total, so no LLM summary) → the pipeline routes a
        # qualified_manual_followup toward a follow-up SMS dispatch…
        session.transcript = [("assistant", "Hi!"), ("user", "I had a question.")]
        with patch("crm.tasks.send_sms_task") as sms_task:
            postcall.save_call(session)
        self.assertTrue(sms_task.delay.called)  # the attempt happens…
        _, kind, _, _ = sms_task.delay.call_args[0]
        self.assertEqual(kind, Message.Kind.FOLLOWUP)

        # …and the task body's consent gate is what stops it: run it for real.
        with patch("crm.tasks.send_sms") as sender:
            send_sms_task(lead.id, Message.Kind.FOLLOWUP, {"first_name": ""})
        self.assertFalse(sender.called)
        self.assertEqual(Message.objects.filter(lead=lead).count(), 0)

        # The whole pipeline granted nothing: still unconsented, still not dialable.
        lead.refresh_from_db()
        self.assertFalse(lead.voice_consent)
        self.assertFalse(lead.sms_consent)
        self.assertFalse(lead.email_consent)
        allowed, _ = can_call(lead)
        self.assertFalse(allowed)


class RescheduleNearOwnSlotTests(TestCase):
    """(c) Moving an appointment to a time that overlaps its OWN current window must not
    be rejected as a conflict with itself (exclude_pk on the reschedule path)."""

    def test_service_reschedule_overlapping_own_window_succeeds(self):
        tenant = _tenant("p1e-res1")
        lead = _lead(tenant, 31)
        slot = _next_slot(tenant)
        appt = scheduling.create_booking(lead=lead, start=slot,
                                         event_type=EventType.GENERAL, tz=TZ)

        # +15 min overlaps the appointment's own 30-min GENERAL window…
        new_start = slot + timedelta(minutes=15)
        # …the overlap is real: WITHOUT excluding its own row this time reads busy…
        self.assertFalse(scheduling.is_free(EventType.GENERAL, new_start, TZ,
                                            tenant=tenant))
        # …and yet rescheduling THAT appointment there must succeed.
        scheduling.reschedule_booking(appt, new_start, TZ)
        appt.refresh_from_db()
        self.assertEqual(appt.status, "booked")
        self.assertEqual(appt.start_time, new_start.astimezone(ZoneInfo("UTC")))

    def test_voice_reschedule_tool_near_own_slot_succeeds(self):
        from voice.tools import _reschedule_appointment

        tenant = _tenant("p1e-res2")
        lead = _lead(tenant, 32)
        session = _session(tenant, lead=lead)  # is_test → no notification dispatch
        slot = _next_slot(tenant)
        appt = scheduling.create_booking(lead=lead, start=slot,
                                         event_type=EventType.GENERAL, tz=TZ)

        new_start = slot + timedelta(minutes=15)
        result = _reschedule_appointment(session,
                                         date=new_start.strftime("%Y-%m-%d"),
                                         time=new_start.strftime("%I:%M %p"))
        self.assertEqual(result.status, "success")
        self.assertEqual(result.code, "rescheduled")
        appt.refresh_from_db()
        self.assertEqual(appt.start_time, new_start.astimezone(ZoneInfo("UTC")))


class NoHallucinatedToolNamesTests(TestCase):
    """(d) Every tool the rendered system prompt / pre-call script references must exist
    in voice.tools.OPENAI_TOOLS — a prompt telling the model to call a tool that isn't
    defined produces silent dead-ends on live calls."""

    _SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
    # snake_case tokens legitimately in the prompt that are NOT tool references. Add here
    # (or add the tool) if this test fails after a prompt edit.
    _NON_TOOL_TOKENS = {
        "tomorrow_date",  # literal "{{tomorrow_date}}" anti-example in agent._date_context
    }

    def _advertised(self):
        from voice.tools import OPENAI_TOOLS

        names = [t["function"]["name"] for t in OPENAI_TOOLS]
        self.assertEqual(len(names), len(set(names)), "duplicate tool names advertised")
        return set(names)

    def test_extractor_catches_undefined_toolish_names(self):
        # Guard the guard: the token extractor must flag a made-up tool name.
        self.assertEqual(self._SNAKE.findall("use fake_tool then hold_appointment_slot"),
                         ["fake_tool", "hold_appointment_slot"])

    def test_every_advertised_tool_has_a_handler_and_schema(self):
        from voice import tools

        advertised = self._advertised()
        self.assertEqual(advertised, set(tools._HANDLERS),
                         "OPENAI_TOOLS and run_tool handlers disagree")
        self.assertEqual(advertised, set(tools._ARG_SCHEMAS),
                         "OPENAI_TOOLS and argument schemas disagree")

    def test_prompt_and_precall_script_reference_only_defined_tools(self):
        from voice import agent
        from voice import script as call_script

        advertised = self._advertised()
        tenant = _tenant("p1e-prompt")
        lead = _lead(tenant, 41, first_name="Sam", email="sam@example.com")

        # Force the deterministic fallback script through the PUBLIC generator (the
        # OpenAI client factory raises, as it does when no key is configured).
        with patch("voice.script._client", side_effect=RuntimeError("no LLM in tests")):
            script = call_script.generate_call_script(lead, tenant=tenant)
        for key in call_script.SCRIPT_KEYS:
            self.assertIn(key, script)

        prompt = agent.system_prompt(lead, tenant, script=script, direction="outbound")
        referenced = set(self._SNAKE.findall(prompt)) - self._NON_TOOL_TOKENS
        unknown = referenced - advertised
        self.assertFalse(
            unknown,
            f"prompt references undefined tool-like names: {sorted(unknown)} — every tool "
            f"the prompt names must exist in voice.tools.OPENAI_TOOLS (or be added to "
            f"_NON_TOOL_TOKENS if it is not a tool reference)")

        # The prompt genuinely references the core tools (guards the extraction itself).
        for name in ("check_availability", "hold_appointment_slot",
                     "finalize_appointment", "mark_dnc", "lookup_info"):
            self.assertIn(name, referenced)

        # The pre-call script text must not smuggle in undefined tool-ish names either.
        script_tokens = (set(self._SNAKE.findall(json.dumps(script)))
                         - self._NON_TOOL_TOKENS - set(call_script.SCRIPT_KEYS))
        self.assertFalse(script_tokens - advertised,
                         f"pre-call script references undefined tool-like names: "
                         f"{sorted(script_tokens - advertised)}")
