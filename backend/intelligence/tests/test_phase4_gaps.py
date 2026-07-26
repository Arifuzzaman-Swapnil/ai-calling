"""
Steps 2–6 — the Phase 4 requirement bullets the audit found unmet.

Grouped by the bullet each closes, so the audit doubles as the acceptance checklist. The
recurring theme is the same one Step 1 exposed: a feature is only real at its call site, so
these drive the actual entry points (a booking, `run_tool`, the export view) rather than the
services underneath.
"""
import json
from datetime import timedelta

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from api.tests.factories import (
    auth_client,
    make_appointment,
    make_call,
    make_lead,
    make_tenant,
    make_user,
)
from crm.models import Appointment, Consent, SlotHold, SlotHoldStatus
from crm.services import booking
from intelligence.models import (
    AnswerStatus,
    AnswerType,
    CallQuestionAnswer,
    FactCategory,
    LeadMemoryEvent,
    MemoryEventType,
    QuestionSet,
    QuestionSetItem,
    QuestionStatDaily,
)
from intelligence.services import analytics, answers as answer_service, briefs, facts, selection
from intelligence.tests.test_questions import make_question
from tenants.models import TenantConfig, TenantMembership, TenantWebhook
from voice import tools
from voice.state import Session


# ═══════════════════ Step 2 — P4-18 propagation ═══════════════════

class PropagationTests(TestCase):
    def setUp(self):
        self.owner = make_user("rep-owner", email="rep@agency.test")
        self.tenant = make_tenant("prop", owner=self.owner)
        self.lead = make_lead(self.tenant, 1, first_name="Dana")
        self.call = make_call(self.tenant, self.lead)
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="700k", category=FactCategory.BUDGET, source_call=self.call,
                          evidence_text="seven hundred k", confidence=0.95,
                          explicitly_confirmed=True)
        facts.record_fact(lead=self.lead, tenant=self.tenant,
                          fact_key="objection.commission", value="commission feels high",
                          category=FactCategory.OBJECTION, source_call=self.call,
                          evidence_text="that sounds high", confidence=0.9,
                          explicitly_confirmed=True)

    def book(self):
        return booking.book_for_lead(
            lead=self.lead, start=timezone.now() + timedelta(days=3),
            event_type="buyer_consultation", tz="America/New_York",
            summary="Wants to view 3 units", call_log=self.call)

    # ── Calendar description ──

    def test_the_calendar_description_carries_what_the_caller_told_us(self):
        from crm.services.google_calendar import _event_body

        appt = self.book()
        appt.refresh_from_db()
        description = _event_body(appt)["description"]

        self.assertIn("What you told us", description)
        self.assertIn("700k", description)

    def test_the_calendar_description_never_leaks_internal_detail(self):
        """The LEAD is an attendee on this event, so the description lands in THEIR calendar.
        Objections and confidences must never appear there."""
        from crm.services.google_calendar import _event_body

        appt = self.book()
        appt.refresh_from_db()
        description = _event_body(appt)["description"].lower()

        for forbidden in ("commission", "objection", "confidence", "brief",
                          "missing", "interpretation"):
            self.assertNotIn(forbidden, description,
                             f"the customer's calendar invite must not contain {forbidden!r}")

    def test_a_booking_with_nothing_collected_has_a_clean_description(self):
        from crm.services.google_calendar import _event_body

        bare = make_lead(self.tenant, 9)
        appt = booking.book_for_lead(
            lead=bare, start=timezone.now() + timedelta(days=4),
            event_type="buyer_consultation", tz="America/New_York")
        appt.refresh_from_db()
        self.assertNotIn("What you told us", _event_body(appt)["description"])

    # ── representative notification ──

    def test_the_representative_is_emailed(self):
        mail.outbox.clear()
        self.book()

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["rep@agency.test"])
        self.assertIn("Dana", message.subject)

    def test_the_rep_email_carries_the_internal_detail(self):
        """The one message in the booking flow whose only recipient is the business."""
        mail.outbox.clear()
        self.book()
        body = mail.outbox[0].body
        self.assertIn("700k", body)
        self.assertIn("commission feels high", body)

    def test_the_rep_email_names_what_the_ai_could_not_collect(self):
        make_question(self.tenant, "timeline", is_required=True)
        mail.outbox.clear()
        self.book()
        self.assertIn("collect these yourself", mail.outbox[0].body.lower())

    def test_no_owner_email_is_not_an_error(self):
        self.owner.email = ""
        self.owner.save(update_fields=["email"])
        mail.outbox.clear()
        appt = self.book()
        self.assertTrue(Appointment.objects.filter(id=appt.id).exists())

    # ── integration webhook ──

    def test_the_appointment_booked_webhook_fires_with_the_collected_payload(self):
        from unittest.mock import patch

        TenantWebhook.objects.create(tenant=self.tenant, url="https://hooks.test/x",
                                     event_types=["appointment.booked"], is_active=True)
        with patch("tenants.webhooks.fire_webhook") as spy:
            self.book()

        spy.assert_called_once()
        _tenant, event, payload = spy.call_args[0]
        self.assertEqual(event, "appointment.booked")
        self.assertEqual(payload["source_call_id"], self.call.id)
        self.assertEqual(payload["collected"]["budget"], "700k")

    def test_a_failing_webhook_never_costs_the_booking(self):
        from unittest.mock import patch

        with patch("tenants.webhooks.fire_webhook", side_effect=RuntimeError("boom")):
            appt = self.book()
        self.assertTrue(Appointment.objects.filter(id=appt.id).exists())


# ═══════════════════ Step 3 — P4-02 event coverage ═══════════════════

class EventCoverageTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("events")
        self.lead = make_lead(self.tenant, 1)

    def types_for_lead(self):
        return set(LeadMemoryEvent.objects.filter(lead=self.lead)
                   .values_list("event_type", flat=True))

    def test_booking_an_appointment_writes_a_timeline_event(self):
        with self.captureOnCommitCallbacks(execute=True):
            make_appointment(self.tenant, self.lead, status="booked")
        self.assertIn(MemoryEventType.APPOINTMENT_BOOKED, self.types_for_lead())

    def test_rescheduling_writes_its_own_event(self):
        with self.captureOnCommitCallbacks(execute=True):
            appt = make_appointment(self.tenant, self.lead, status="booked")
        with self.captureOnCommitCallbacks(execute=True):
            appt.start_time = timezone.now() + timedelta(days=9)
            appt.save(update_fields=["start_time"])
        self.assertIn(MemoryEventType.APPOINTMENT_RESCHEDULED, self.types_for_lead())

    def test_cancelling_writes_its_own_event(self):
        with self.captureOnCommitCallbacks(execute=True):
            appt = make_appointment(self.tenant, self.lead, status="booked")
        with self.captureOnCommitCallbacks(execute=True):
            appt.status = "cancelled"
            appt.save(update_fields=["status"])
        self.assertIn(MemoryEventType.APPOINTMENT_CANCELLED, self.types_for_lead())

    def test_a_test_booking_writes_no_timeline_event(self):
        with self.captureOnCommitCallbacks(execute=True):
            make_appointment(self.tenant, self.lead, status="booked", is_test=True)
        self.assertNotIn(MemoryEventType.APPOINTMENT_BOOKED, self.types_for_lead())

    def test_consent_changes_are_recorded(self):
        with self.captureOnCommitCallbacks(execute=True):
            Consent.objects.create(tenant=self.tenant, lead=self.lead,
                                   channel=Consent.Channel.SMS,
                                   action=Consent.Action.REVOKED, source="sms-stop")
        self.assertIn(MemoryEventType.CONSENT_CHANGED, self.types_for_lead())

    def test_correcting_a_contact_detail_is_its_own_event_type(self):
        """A changed email breaks every future confirmation — operationally different from a
        changed budget, so it reads differently on the timeline."""
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="identity.email",
                          value="old@example.test", category=FactCategory.IDENTITY,
                          evidence_text="o-l-d at example, yes", confidence=0.95,
                          explicitly_confirmed=True)
        facts.correct_fact(lead=self.lead, fact_key="identity.email",
                           value="new@example.test", evidence_text="actually it's new",
                           category=FactCategory.IDENTITY)

        self.assertIn(MemoryEventType.CONTACT_CORRECTED, self.types_for_lead())

    def test_a_non_contact_correction_stays_a_plain_fact_correction(self):
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="500k", category=FactCategory.BUDGET,
                          evidence_text="five hundred", confidence=0.95,
                          explicitly_confirmed=True)
        facts.correct_fact(lead=self.lead, fact_key="budget.max", value="650k",
                           evidence_text="six fifty", category=FactCategory.BUDGET)

        types = self.types_for_lead()
        self.assertIn(MemoryEventType.FACT_CORRECTED, types)
        self.assertNotIn(MemoryEventType.CONTACT_CORRECTED, types)

    def test_a_stage_change_is_recorded_once(self):
        from intelligence.services import snapshots

        snapshots.refresh_latest(self.lead)
        self.lead.status = "booked"
        self.lead.save(update_fields=["status"])
        snapshots.refresh_latest(self.lead)
        snapshots.refresh_latest(self.lead)  # no further transition

        stage_events = LeadMemoryEvent.objects.filter(
            lead=self.lead, event_type=MemoryEventType.STAGE_CHANGED)
        self.assertEqual(stage_events.count(), 1,
                         "refresh runs constantly — only real transitions may be recorded")
        self.assertEqual(stage_events.first().payload["new"], "booked")


# ═══════════════════ Step 4 — P4-12 rephrase & follow-up ═══════════════════

class RephraseAndFollowUpTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("rephrase")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, retell_call_id="twilio:rp-sid")
        self.question = make_question(
            self.tenant, "budget", answer_type=AnswerType.CURRENCY,
            spoken_variations=["Roughly what were you thinking of spending?",
                               "What sort of price range works for you?"])
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="S", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.question)

        self.session = Session(call_sid="rp-sid", lead_id=self.lead.id,
                               tenant_id=self.tenant.id, provider="twilio")
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.session.script = {"question_plan": plan}

    def call_tool(self, tool_name, /, **args):
        return json.loads(tools.run_tool(self.session, tool_name, args))

    def test_the_plan_carries_the_spoken_variations(self):
        entry = self.session.script["question_plan"]["to_ask"][0]
        self.assertEqual(len(entry["variations"]), 2)

    def test_a_rejected_answer_offers_a_different_wording(self):
        # NOT "not sure" — that is correctly classified as an UNKNOWN non-answer and never
        # reaches validation. This needs an answer that is unparseable, not one that is a
        # legitimate "I don't know".
        result = self.call_tool("record_question_answer", key="budget",
                                answer="a fish", evidence="a fish")
        self.assertIn("Try asking it a different way", result["user_message"])
        self.assertIn("Roughly what were you thinking", result["user_message"])

    def test_the_second_rejection_offers_the_second_wording(self):
        self.call_tool("record_question_answer", key="budget", answer="a fish", evidence="x")
        result = self.call_tool("record_question_answer", key="budget", answer="a whale",
                                evidence="x")
        self.assertIn("What sort of price range", result["user_message"])

    def test_a_question_with_no_variations_just_re_asks(self):
        plain = make_question(self.tenant, "notes", answer_type=AnswerType.CURRENCY)
        QuestionSetItem.objects.create(question_set=self.set, question=plain,
                                       display_order=2)
        self.session.script = {"question_plan": selection.build_plan(
            self.lead, tenant=self.tenant)}
        result = self.call_tool("record_question_answer", key="notes", answer="hmm",
                                evidence="hmm")
        self.assertNotIn("Try asking it a different way", result["user_message"])

    def test_an_incomplete_answer_gets_a_follow_up_not_a_re_ask(self):
        """P4-12: acknowledge what they gave, ask only for the missing part."""
        address = make_question(self.tenant, "address", answer_type=AnswerType.ADDRESS,
                                validation_rules={"min_length": 12})
        QuestionSetItem.objects.create(question_set=self.set, question=address,
                                       display_order=3)
        self.session.script = {"question_plan": selection.build_plan(
            self.lead, tenant=self.tenant)}

        result = self.call_tool("record_question_answer", key="address",
                                answer="12 Oak", evidence="12 Oak")

        self.assertIn("They partly answered", result["user_message"])
        self.assertIn("12 Oak", result["user_message"])
        self.assertIn("ONLY for the missing part", result["user_message"])

    def test_an_unusable_answer_gets_a_plain_re_ask(self):
        result = self.call_tool("record_question_answer", key="budget",
                                answer="a rhinoceros", evidence="a rhinoceros")
        self.assertNotIn("They partly answered", result["user_message"])


# ═══════════════ Step 5 — P4-16 / P4-15 / P4-14 ═══════════════

class SummaryExportAndReadbackTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("s5")
        self.user = make_user("s5-admin")
        TenantMembership.objects.create(tenant=self.tenant, user=self.user,
                                        role=TenantMembership.Role.ADMIN)
        self.client_api = auth_client(self.user)
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, retell_call_id="twilio:s5-sid")
        self.question = make_question(self.tenant, "budget", answer_type=AnswerType.CURRENCY)
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k", explicitly_confirmed=True)

    def test_the_post_call_summary_prompt_includes_the_answers(self):
        """P4-16 — CallLog.summary is what the dashboard row and follow-up SMS show."""
        from voice.postcall import _collected_answers_block

        session = Session(call_sid="s5-sid", lead_id=self.lead.id,
                          tenant_id=self.tenant.id, provider="twilio")
        block = _collected_answers_block(session)

        self.assertIn("COLLECTED ANSWERS", block)
        self.assertIn("Budget: 500k", block)

    def test_refused_answers_are_not_stated_in_the_summary(self):
        from voice.postcall import _collected_answers_block

        other = make_question(self.tenant, "timeline")
        answer_service.record_answer(
            question=other, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="I'd rather not say", evidence_text="rather not")

        session = Session(call_sid="s5-sid", lead_id=self.lead.id,
                          tenant_id=self.tenant.id, provider="twilio")
        self.assertNotIn("Timeline", _collected_answers_block(session))

    def test_answers_export_to_csv(self):
        resp = self.client_api.get("/api/exports?entity=answers")
        self.assertEqual(resp.status_code, 200)
        body = b"".join(resp.streaming_content).decode()
        self.assertIn("Answer", body)
        self.assertIn("500k", body)
        self.assertIn("five hundred k", body)

    def test_the_export_shows_the_wording_that_was_actually_asked(self):
        self.question.question_text = "What price range?"
        self.question.version = 2
        self.question.save()

        body = b"".join(
            self.client_api.get("/api/exports?entity=answers").streaming_content).decode()
        self.assertIn("What is your budget?", body)
        self.assertNotIn("What price range?", body)

    def test_the_export_is_tenant_scoped(self):
        other = make_tenant("s5-other")
        other_lead = make_lead(other, 1)
        other_call = make_call(other, other_lead)
        answer_service.record_answer(
            question=make_question(other, "budget"), call_log=other_call, lead=other_lead,
            tenant=other, raw_answer="SECRETVALUE", evidence_text="x")

        body = b"".join(
            self.client_api.get("/api/exports?entity=answers").streaming_content).decode()
        self.assertNotIn("SECRETVALUE", body)

    def test_an_answer_links_its_related_appointment(self):
        booking.book_for_lead(
            lead=self.lead, start=timezone.now() + timedelta(days=2),
            event_type="buyer_consultation", tz="America/New_York", call_log=self.call)

        body = self.client_api.get(f"/api/leads/{self.lead.id}/answers").json()
        related = body["results"][0]["related_appointment"]
        self.assertIsNotNone(related)
        self.assertEqual(related["status"], "booked")

    def test_consent_and_dnc_require_readback(self):
        """P4-14 names them explicitly — a wrong consent flag is a compliance failure."""
        for key in ("communication.consent", "communication.dnc"):
            with self.subTest(key=key):
                fact, _ = facts.record_fact(
                    lead=self.lead, tenant=self.tenant, fact_key=key, value="granted",
                    category=FactCategory.COMMUNICATION, evidence_text="",
                    confidence=0.99, explicitly_confirmed=True)
                self.assertFalse(fact.explicitly_confirmed)


# ═══════════════ Step 6 — P4-21 / P4-10 / P4-11 ═══════════════

class StalenessTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("stale")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        self.question = make_question(self.tenant, "budget",
                                      answer_type=AnswerType.CURRENCY, stale_after_days=90)
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="S", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.question)

    def answer_aged(self, days):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k", explicitly_confirmed=True)
        CallQuestionAnswer.objects.filter(lead=self.lead).update(
            answered_at=timezone.now() - timedelta(days=days))

    def test_a_fresh_answer_is_skipped(self):
        self.answer_aged(5)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertEqual([q["key"] for q in plan["to_ask"]], [])

    def test_an_aged_answer_is_re_asked(self):
        """A six-month-old budget is worse than no budget — it looks current and isn't."""
        self.answer_aged(120)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertEqual([q["key"] for q in plan["to_ask"]], ["budget"])

    def test_a_question_with_no_staleness_rule_never_expires(self):
        self.question.stale_after_days = 0
        self.question.save(update_fields=["stale_after_days"])
        self.answer_aged(9999)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertEqual([q["key"] for q in plan["to_ask"]], [])


class AgentAssignmentTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("agent")
        self.config = TenantConfig.objects.create(tenant=self.tenant, agent_name="Alex")
        self.lead = make_lead(self.tenant, 1)
        self.question = make_question(self.tenant, "budget")

    def make_set(self, name, **over):
        qs = QuestionSet.objects.create(tenant=self.tenant, name=name, is_active=True, **over)
        QuestionSetItem.objects.create(question_set=qs, question=self.question)
        return qs

    def test_a_set_for_this_agent_is_used(self):
        chosen = self.make_set("Alex's set", agent_name="Alex")
        self.assertEqual(
            selection.active_set_for(self.lead, tenant=self.tenant).id, chosen.id)

    def test_a_set_for_a_different_agent_is_not_used(self):
        self.make_set("Sam's set", agent_name="Sam")
        self.assertIsNone(selection.active_set_for(self.lead, tenant=self.tenant))

    def test_an_agent_specific_set_beats_a_generic_one(self):
        self.make_set("Generic")
        specific = self.make_set("Alex's", agent_name="Alex")
        self.assertEqual(
            selection.active_set_for(self.lead, tenant=self.tenant).id, specific.id)


class AnswerTimeAndOrderingTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("qtime")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        self.question = make_question(self.tenant, "budget", answer_type=AnswerType.CURRENCY)
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="S", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.question,
                                       display_order=3)

    def test_asked_at_is_stamped_on_first_touch(self):
        result = answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k")
        self.assertIsNotNone(result.answer.asked_at)
        self.assertIsNotNone(result.answer.answer_seconds)

    def test_re_answering_does_not_reset_the_clock(self):
        """Otherwise a caller correcting themselves makes a slow question look fast."""
        first = answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred")
        original = first.answer.asked_at

        second = answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="650k", evidence_text="six fifty")
        self.assertEqual(second.answer.asked_at, original)

    def test_the_rollup_records_answer_time_and_order(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k",
            question_set=self.set, explicitly_confirmed=True)
        analytics.rollup_day(timezone.now().date())

        stat = QuestionStatDaily.objects.get(question=self.question)
        self.assertEqual(stat.answer_seconds_count, 1)
        self.assertEqual(stat.display_order, 3)

    def test_the_report_exposes_average_answer_time_and_order(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k", question_set=self.set)
        row = analytics.report(self.tenant, days=7)["rows"][0]
        self.assertIn("avg_answer_seconds", row)
        self.assertIn("display_order", row)
