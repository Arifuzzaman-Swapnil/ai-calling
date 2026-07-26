"""
Phase 4, P4-13 / P4-14 — answer recording, and the tool the live agent calls.

The invariant under test throughout: **editing a question must never change what a stored
answer says was asked.** Everything else here supports that or the read-back rule.
"""
import json

from django.test import TestCase

from api.tests.factories import make_call, make_lead, make_tenant
from intelligence.questions import (
    AIQuestion,
    AnswerStatus,
    AnswerType,
    AnswerValidationAttempt,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import answers as answer_service
from intelligence.services import facts
from intelligence.tests.test_questions import make_question
from voice import tools
from voice.state import Session


class RecordAnswerTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ans-a")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        self.question = make_question(self.tenant, "budget",
                                      answer_type=AnswerType.CURRENCY, is_required=True)

    def _record(self, raw, **over):
        return answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead,
            tenant=self.tenant, raw_answer=raw, **over)

    def test_a_valid_answer_is_normalised_and_stored(self):
        """The caller's words are kept; the machine form is derived. Hedging is tolerated —
        "about 500k" and "around $750,000 or so" both carry a figure."""
        result = self._record("about 500k", evidence_text="around five hundred k")
        self.assertTrue(result.ok)
        self.assertEqual(result.answer.normalised_answer, "500000")
        self.assertEqual(result.answer.raw_answer, "about 500k")

    def test_hedged_amounts_still_parse(self):
        for text, expected in (("around $750,000 or so", "750000"),
                               ("maybe 1.2M", "1200000"),
                               ("somewhere near 650k", "650000")):
            with self.subTest(text=text):
                result = self._record(text, evidence_text=text)
                self.assertTrue(result.ok, f"{text!r} should parse")
                self.assertEqual(result.answer.normalised_answer, expected)

    def test_a_fully_spelled_out_amount_asks_again_rather_than_guessing(self):
        """KNOWN LIMIT: amounts written entirely in words ("five hundred thousand") are not
        parsed. Speech-to-text emits digits for figures in practice, and a half-built English
        number parser would mis-read "two hundred and fifty thousand" — recording a wrong
        budget is far worse than spending one more conversational turn."""
        result = self._record("five hundred thousand", evidence_text="five hundred thousand")
        self.assertFalse(result.ok)
        self.assertIn("figure", result.message)

    def test_a_readback_type_is_not_confirmed_until_read_back(self):
        result = self._record("500k", evidence_text="five hundred k")
        self.assertEqual(result.status, AnswerStatus.NEEDS_CONFIRMATION)
        self.assertTrue(result.needs_readback)
        self.assertIn("read that back", result.message)

    def test_confirming_promotes_the_answer_to_a_lead_fact(self):
        """Without this the same question gets asked on every future call."""
        self._record("500k", evidence_text="five hundred k", explicitly_confirmed=True)
        self.assertEqual(facts.fact_map(self.lead)["budget.max"].normalised_value, "500000")

    def test_confirm_afterwards_also_promotes(self):
        result = self._record("500k", evidence_text="five hundred k")
        answer_service.confirm_answer(answer=result.answer, evidence_text="yes, five hundred")
        self.assertIn("budget.max", facts.fact_map(self.lead))

    def test_an_invalid_answer_is_not_stored_and_returns_a_speakable_prompt(self):
        result = self._record("sometime soon", evidence_text="sometime soon")
        self.assertFalse(result.ok)
        self.assertIn("figure", result.message)
        self.assertFalse(CallQuestionAnswer.objects.filter(call_log=self.call).exists())

    def test_failed_attempts_are_logged_and_counted(self):
        for _ in range(3):
            self._record("not a number", evidence_text="mumble")
        self.assertEqual(
            AnswerValidationAttempt.objects.filter(question=self.question).count(), 3)

    def test_refusal_is_recorded_as_an_outcome_and_confirmed(self):
        result = self._record("I'd rather not say", evidence_text="I'd rather not say")
        self.assertTrue(result.ok)
        self.assertEqual(result.status, AnswerStatus.REFUSED)
        self.assertTrue(result.answer.explicitly_confirmed)
        self.assertIn("won't ask about that again", result.message)

    def test_dont_know_is_distinct_from_refusal(self):
        result = self._record("I honestly don't know", evidence_text="I don't know")
        self.assertEqual(result.status, AnswerStatus.UNKNOWN)

    def test_explicit_skipped_status_needs_no_value(self):
        result = self._record("", status=AnswerStatus.SKIPPED)
        self.assertTrue(result.ok)
        self.assertEqual(result.answer.answer_status, AnswerStatus.SKIPPED)

    def test_re_answering_updates_rather_than_duplicating(self):
        self._record("500k", evidence_text="five hundred")
        self._record("650k", evidence_text="sorry, six fifty")
        rows = CallQuestionAnswer.objects.filter(call_log=self.call, question=self.question)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().normalised_answer, "650000")


class SnapshotImmutabilityTests(TestCase):
    """P4-13: "Never allow later question edits to change historical answer records."."""

    def setUp(self):
        self.tenant = make_tenant("ans-b")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        self.question = make_question(self.tenant, "timeline",
                                      question_text="When are you hoping to move?")

    def test_the_asked_wording_is_snapshotted(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="three months", evidence_text="about three months")
        answer = CallQuestionAnswer.objects.get(call_log=self.call)
        self.assertEqual(answer.question_text_snapshot, "When are you hoping to move?")
        self.assertEqual(answer.question_version, 1)

    def test_rewording_the_question_does_not_rewrite_the_answer(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="three months", evidence_text="about three months")

        self.question.snapshot_revision(reason="reworded")
        self.question.question_text = "What's your timeframe for moving?"
        self.question.version = 2
        self.question.save()

        answer = CallQuestionAnswer.objects.get(call_log=self.call)
        self.assertEqual(answer.question_text_snapshot, "When are you hoping to move?",
                         "the stored answer must still say what was actually asked")
        self.assertEqual(answer.question_version, 1)

    def test_the_spoken_wording_is_kept_when_the_agent_rephrases(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="three months", evidence_text="three months",
            spoken_question="Roughly when were you thinking of moving?")
        answer = CallQuestionAnswer.objects.get(call_log=self.call)
        self.assertEqual(answer.spoken_question,
                         "Roughly when were you thinking of moving?")
        self.assertNotEqual(answer.spoken_question, answer.question_text_snapshot)

    def test_a_second_answer_does_not_restamp_the_snapshot(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="three months", evidence_text="three months")
        self.question.question_text = "Changed"
        self.question.version = 5
        self.question.save()
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="two months", evidence_text="actually two")

        answer = CallQuestionAnswer.objects.get(call_log=self.call)
        self.assertEqual(answer.question_version, 1)
        self.assertEqual(answer.normalised_answer, "two months")

    def test_an_answered_question_cannot_be_hard_deleted(self):
        """PROTECT on the FK — a deleted question would make the call record unreadable."""
        from django.db.models import ProtectedError

        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="three months", evidence_text="three months")
        with self.assertRaises(ProtectedError):
            self.question.delete()


class RecordQuestionAnswerToolTests(TestCase):
    """The live tool path, exercised through run_tool so the pydantic layer is included."""

    def setUp(self):
        self.tenant = make_tenant("ans-c")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, retell_call_id="twilio:sid-q")
        self.question = make_question(self.tenant, "budget",
                                      answer_type=AnswerType.CURRENCY)
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="S", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.question)

        self.session = Session(call_sid="sid-q", lead_id=self.lead.id,
                               tenant_id=self.tenant.id, provider="twilio")
        self.session.script = {"question_plan": {
            "question_set_id": self.set.id,
            "to_ask": [{"key": "budget", "text": "Budget?", "required": True,
                        "answer_type": "currency", "options": []}],
            "skipped": [],
        }}

    def call_tool(self, **args):
        return json.loads(tools.run_tool(self.session, "record_question_answer", args))

    def test_a_planned_answer_is_recorded(self):
        result = self.call_tool(key="budget", answer="500k",
                                evidence="about five hundred k")
        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertTrue(result["data"]["saved"])
        self.assertEqual(CallQuestionAnswer.objects.get(call_log=self.call).normalised_answer,
                         "500000")

    def test_a_key_outside_the_plan_is_refused(self):
        result = self.call_tool(key="not_planned", answer="x", evidence="x")
        self.assertEqual(result["status"], tools.STATUS_INVALID)
        self.assertIn("stick to the plan", result["user_message"])
        self.assertFalse(CallQuestionAnswer.objects.exists())

    def test_an_invalid_answer_hands_back_a_sentence_to_say(self):
        result = self.call_tool(key="budget", answer="sometime", evidence="sometime")
        self.assertEqual(result["status"], tools.STATUS_INVALID)
        self.assertIn("figure", result["user_message"])
        self.assertEqual(result["data"]["attempts"], 1)

    def test_the_agent_is_told_to_stop_after_repeated_failures(self):
        """P4-20: never trap a caller. Three failures means the question is the problem."""
        for _ in range(2):
            self.call_tool(key="budget", answer="nope", evidence="nope")
        result = self.call_tool(key="budget", answer="nope", evidence="nope")
        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertIn("move on", result["user_message"])
        self.assertFalse(result["data"]["saved"])

    def test_refusal_through_the_tool(self):
        result = self.call_tool(key="budget", answer="I'd rather not say",
                                evidence="I'd rather not say")
        self.assertEqual(
            CallQuestionAnswer.objects.get(call_log=self.call).answer_status,
            AnswerStatus.REFUSED)
        self.assertTrue(result["data"]["saved"])

    def test_answered_keys_are_tracked_on_the_session(self):
        self.call_tool(key="budget", answer="500k", evidence="five hundred k")
        self.assertIn("budget", self.session.asked_question_keys)

    def test_a_replayed_tool_call_id_does_not_double_write(self):
        args = {"key": "budget", "answer": "500k", "evidence": "five hundred k"}
        tools.run_tool(self.session, "record_question_answer", args, tool_call_id="a-1")
        tools.run_tool(self.session, "record_question_answer", args, tool_call_id="a-1")
        self.assertEqual(CallQuestionAnswer.objects.filter(call_log=self.call).count(), 1)

    def test_evidence_survives_the_pydantic_layer(self):
        self.call_tool(key="budget", answer="500k", evidence="I'd say five hundred thousand")
        answer = CallQuestionAnswer.objects.get(call_log=self.call)
        self.assertIn("five hundred thousand", answer.evidence_text)

    def test_no_lead_is_refused(self):
        self.session.lead_id = None
        self.session.phone = ""
        result = self.call_tool(key="budget", answer="500k", evidence="x")
        self.assertEqual(result["status"], tools.STATUS_INVALID)


class PromptInjectionTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ans-d")
        self.lead = make_lead(self.tenant, 1)
        self.question = make_question(self.tenant, "budget",
                                      answer_type=AnswerType.CURRENCY, is_required=True)
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="S", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.question)

    def test_the_plan_reaches_the_system_prompt(self):
        from voice.agent import system_prompt
        from voice.script import question_plan_for

        plan = question_plan_for(self.lead, tenant=self.tenant)
        prompt = system_prompt(self.lead, tenant=self.tenant,
                               script={"question_plan": plan}, direction="outbound")
        self.assertIn("Questions you must work into this call", prompt)
        self.assertIn("`budget`", prompt)
        self.assertIn("REQUIRED", prompt)
        self.assertIn("record_question_answer", prompt)

    def test_known_answers_are_listed_as_do_not_ask(self):
        """The skip list only matters alongside questions that DO still need asking — a plan
        with nothing left to ask renders the 'all done' block instead."""
        from voice.agent import _question_plan_context
        from voice.script import question_plan_for

        timeline = make_question(self.tenant, "timeline")
        QuestionSetItem.objects.create(question_set=self.set, question=timeline,
                                       display_order=2)
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="700k", category="budget", evidence_text="seven hundred k",
                          confidence=0.95, explicitly_confirmed=True)

        block = _question_plan_context(question_plan_for(self.lead, tenant=self.tenant))
        self.assertIn("`timeline`", block)
        self.assertIn("do NOT ask these again", block)
        self.assertIn("budget", block.split("do NOT ask these again")[1])

    def test_a_tenant_with_no_questions_gets_no_block(self):
        from voice.agent import _question_plan_context

        self.assertEqual(_question_plan_context({}), "")
        self.assertEqual(_question_plan_context(None), "")

    def test_all_answered_tells_the_agent_to_stop(self):
        from voice.agent import _question_plan_context
        from voice.script import question_plan_for

        plan = question_plan_for(self.lead, tenant=self.tenant)
        block = _question_plan_context(plan, asked_keys=["budget"])
        self.assertIn("ALL DONE", block)

    def test_script_for_dial_attaches_a_fresh_plan_to_a_saved_draft(self):
        """The draft is reusable; the plan is not — it depends on what is already known."""
        from voice.script import script_for_dial

        self.lead.call_script = {"opening": "Hi", "questions": ["legacy question"]}
        self.lead.save(update_fields=["call_script"])

        script = script_for_dial(self.lead, tenant=self.tenant)
        self.assertEqual(script["opening"], "Hi")
        self.assertIn("question_plan", script)
        self.assertEqual([q["key"] for q in script["question_plan"]["to_ask"]], ["budget"])
        # The saved draft must not be polluted with the per-call plan.
        self.lead.refresh_from_db()
        self.assertNotIn("question_plan", self.lead.call_script)


class CompletionTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ans-e")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)

    def test_completion_counts(self):
        for key, status in (("a", AnswerStatus.ANSWERED), ("b", AnswerStatus.REFUSED),
                            ("c", AnswerStatus.NEEDS_CONFIRMATION),
                            ("d", AnswerStatus.SKIPPED)):
            CallQuestionAnswer.objects.create(
                tenant=self.tenant, call_log=self.call, lead=self.lead,
                question=make_question(self.tenant, key), answer_status=status,
                question_version=1)
        counts = answer_service.completion_for_call(self.call)
        self.assertEqual(counts["total"], 4)
        self.assertEqual(counts["answered"], 3)  # answered + refused + skipped are all "done"
        self.assertEqual(counts["needs_confirmation"], 1)

    def test_latest_by_question_prefers_the_newest(self):
        question = make_question(self.tenant, "budget")
        older = make_call(self.tenant, self.lead)
        for call, value in ((older, "old"), (self.call, "new")):
            answer_service.record_answer(question=question, call_log=call, lead=self.lead,
                                         tenant=self.tenant, raw_answer=value,
                                         evidence_text=value)
        latest = answer_service.latest_by_question(self.lead)
        self.assertEqual(latest[question.id].raw_answer, "new")
