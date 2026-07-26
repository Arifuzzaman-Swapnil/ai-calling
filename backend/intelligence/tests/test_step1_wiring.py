"""
Step 1 — the three Phase 4 services that were implemented, tested, and called by nothing.

`check_required_questions`, `outstanding_required` and the `call_log=` parameter were all
correct in isolation and had passing tests. None of them affected a single call, because no
caller invoked them. Unit tests on a function nobody calls are exactly why that shipped.

So every test here drives `tools.run_tool(...)` — the real entry point the live agent uses.
They assert the CALL SITE, not the service. A future refactor that drops one of these calls
fails here even though the underlying service still passes its own tests.
"""
import json
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from api.tests.factories import make_call, make_lead, make_tenant
from crm.models import Appointment, SlotHold, SlotHoldStatus
from crm.services import booking
from intelligence.models import (
    AnswerType,
    AppointmentBrief,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import answers as answer_service
from intelligence.tests.test_questions import make_question
from tenants.models import TenantConfig
from voice import tools
from voice.state import Session


class WiringTestCase(TestCase):
    """Shared setup: a tenant with one REQUIRED question, and a live session mid-booking."""

    def setUp(self):
        self.tenant = make_tenant("s1")
        self.config = TenantConfig.objects.create(tenant=self.tenant)
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, retell_call_id="twilio:s1-sid")
        self.question = make_question(self.tenant, "budget", is_required=True,
                                      answer_type=AnswerType.CURRENCY)
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="Buyer", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.question)

        self.session = Session(call_sid="s1-sid", lead_id=self.lead.id,
                               tenant_id=self.tenant.id, provider="twilio")
        self.session.script = {"question_plan": {
            "question_set_id": self.set.id,
            "to_ask": [{"question_id": self.question.id, "key": "budget",
                        "text": "What's your budget?", "required": True,
                        "answer_type": "currency", "options": [], "version": 1}],
            "skipped": [],
        }}

    def policy(self, value):
        self.config.required_question_policy = value
        self.config.save(update_fields=["required_question_policy"])

    def hold(self):
        """An active hold, as `hold_appointment_slot` would have left it."""
        start = timezone.now() + timedelta(days=3)
        held = SlotHold.objects.create(
            tenant=self.tenant, lead=self.lead, event_type="buyer_consultation",
            start_time=start, timezone="America/New_York",
            idempotency_key=f"hold:{self.lead.id}:{start.isoformat()}",
            expires_at=timezone.now() + timedelta(minutes=10),
            status=SlotHoldStatus.ACTIVE,
        )
        self.session.slot_hold_id = held.id
        return held

    # Two naming hazards, both hit for real while writing this:
    #   * NOT named `run` — that shadows unittest.TestCase.run(), and the runner calls it
    #     instead of executing the test.
    #   * `tool_name` is positional-ONLY — `finalize_appointment` itself takes a `name`
    #     argument, which would otherwise collide with the helper's own parameter.
    def call_tool(self, tool_name, /, **args):
        return json.loads(tools.run_tool(self.session, tool_name, args))

    def answer_the_required_question(self):
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k", explicitly_confirmed=True)


# ─────────────────────── P4-20: the policy actually gates ───────────────────────

class BookingPolicyWiringTests(WiringTestCase):
    def test_require_answers_blocks_the_booking(self):
        self.policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        self.hold()

        result = self.call_tool("finalize_appointment", name="Dana", email="dana@example.test")

        self.assertEqual(result["status"], tools.STATUS_INVALID)
        self.assertEqual(result["code"], "required_questions_missing")
        self.assertFalse(Appointment.objects.exists(),
                         "a blocked booking must not create an appointment")

    def test_the_block_names_what_to_ask(self):
        self.policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        self.hold()
        result = self.call_tool("finalize_appointment")
        self.assertIn("Budget", result["user_message"])
        self.assertIn("budget", result["data"]["missing"])

    def test_the_caller_keeps_their_slot_while_the_agent_collects(self):
        """The hold must stay ACTIVE — otherwise collecting one answer costs them the time
        they just agreed to, which is a worse experience than the missing field."""
        self.policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        held = self.hold()

        self.call_tool("finalize_appointment")

        held.refresh_from_db()
        self.assertEqual(held.status, SlotHoldStatus.ACTIVE)
        self.assertEqual(self.session.slot_hold_id, held.id)

    def test_answering_then_retrying_books(self):
        self.policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        self.hold()
        self.assertEqual(self.call_tool("finalize_appointment")["status"], tools.STATUS_INVALID)

        self.answer_the_required_question()
        result = self.call_tool("finalize_appointment", name="Dana")

        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertTrue(Appointment.objects.exists())

    def test_book_and_notify_books_but_flags_the_gap(self):
        self.policy(TenantConfig.RequiredQuestionPolicy.BOOK_AND_NOTIFY)
        self.hold()

        result = self.call_tool("finalize_appointment", name="Dana")

        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertTrue(Appointment.objects.exists())
        self.assertEqual(result["data"]["missing_required"], ["budget"])

    def test_the_agent_is_told_not_to_read_the_gap_to_the_customer(self):
        self.policy(TenantConfig.RequiredQuestionPolicy.BOOK_AND_NOTIFY)
        self.hold()
        result = self.call_tool("finalize_appointment", name="Dana")
        self.assertIn("do NOT list them to the customer", result["user_message"])

    def test_default_policy_is_unchanged(self):
        """Regression pin: `allow_missing` is the default, and today's behaviour must be
        byte-for-byte what it was before the policy existed."""
        self.hold()
        result = self.call_tool("finalize_appointment", name="Dana")

        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertEqual(result["data"]["missing_required"], [])
        self.assertNotIn("outstanding", result["user_message"])
        self.assertTrue(Appointment.objects.exists())

    def test_a_test_booking_is_never_gated(self):
        """A sandbox run must not be blocked by the tenant's qualification rules."""
        self.policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        self.session.is_test = True
        self.hold()

        result = self.call_tool("finalize_appointment", name="Dana")

        self.assertEqual(result["status"], tools.STATUS_SUCCESS)

    def test_a_broken_policy_check_still_books(self):
        """Fail-open: a bug in question configuration must never stop a booking."""
        from unittest.mock import patch

        self.policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        self.hold()
        with patch("intelligence.services.briefs.missing_required",
                   side_effect=RuntimeError("boom")):
            result = self.call_tool("finalize_appointment", name="Dana")

        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertTrue(Appointment.objects.exists())


# ─────────────────── P4-18: the booking links back to its call ───────────────────

class SourceCallWiringTests(WiringTestCase):
    def test_a_live_booking_records_the_call_it_came_from(self):
        self.hold()
        self.call_tool("finalize_appointment", name="Dana")

        appt = Appointment.objects.get()
        self.assertEqual(appt.source_call_id, self.call.id,
                         "without this the prep brief cannot cite the conversation")

    def test_the_brief_links_the_call(self):
        self.hold()
        self.call_tool("finalize_appointment", name="Dana")

        brief = AppointmentBrief.objects.get()
        self.assertEqual(brief.content["links"]["call_id"], self.call.id)
        self.assertEqual(brief.source_call_id, self.call.id)


# ─────────────── P4-12: required questions before closing ───────────────

class ClosingCheckWiringTests(WiringTestCase):
    def test_end_call_defers_when_a_required_question_is_outstanding(self):
        result = self.call_tool("end_call")

        self.assertEqual(result["code"], "end_deferred")
        self.assertEqual(self.session.pending_end, {},
                         "the hangup must NOT be armed while we still need something")
        self.assertIn("budget", result["data"]["outstanding"])

    def test_the_deferral_names_the_question(self):
        result = self.call_tool("end_call")
        self.assertIn("What's your budget?", result["user_message"])

    def test_the_second_end_call_always_proceeds(self):
        """Never trap a caller. One nudge, then the call ends whatever is missing."""
        self.call_tool("end_call")
        result = self.call_tool("end_call")

        self.assertEqual(result["code"], "ending")
        self.assertEqual(self.session.pending_end, {"reason": "hangup"})

    def test_an_impatient_caller_is_never_deferred(self):
        self.session.hesitation_count = 1
        result = self.call_tool("end_call")

        self.assertEqual(result["code"], "ending")
        self.assertEqual(self.session.pending_end, {"reason": "hangup"})

    def test_no_deferral_once_the_required_question_is_answered(self):
        self.session.asked_question_keys = ["budget"]
        result = self.call_tool("end_call")
        self.assertEqual(result["code"], "ending")

    def test_optional_questions_never_defer_the_close(self):
        self.session.script = {"question_plan": {
            "to_ask": [{"question_id": 99, "key": "timeline", "text": "When?",
                        "required": False, "answer_type": "short_text", "options": [],
                        "version": 1}],
            "skipped": [],
        }}
        result = self.call_tool("end_call")
        self.assertEqual(result["code"], "ending")

    def test_a_call_with_no_question_plan_ends_normally(self):
        self.session.script = {}
        result = self.call_tool("end_call")
        self.assertEqual(result["code"], "ending")

    def test_a_broken_plan_never_blocks_the_hangup(self):
        self.session.script = {"question_plan": "not-a-dict"}
        result = self.call_tool("end_call")
        self.assertEqual(result["code"], "ending")


class DeadCodeIsNowLiveTests(WiringTestCase):
    """Guards against the exact regression this step fixes: someone deleting the call and
    leaving the service passing its own tests."""

    def test_finalize_calls_the_policy_check(self):
        from unittest.mock import patch

        self.hold()
        with patch.object(booking, "check_required_questions",
                          wraps=booking.check_required_questions) as spy:
            self.call_tool("finalize_appointment", name="Dana")
        spy.assert_called_once()

    def test_end_call_calls_the_outstanding_check(self):
        from unittest.mock import patch

        import intelligence.services.selection as selection

        with patch.object(selection, "outstanding_required",
                          wraps=selection.outstanding_required) as spy:
            self.call_tool("end_call")
        spy.assert_called_once()
