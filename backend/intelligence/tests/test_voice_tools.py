"""
Phase 4, P4-07 — the evidence-backed memory tools the live agent calls.

These deliberately go through `tools.run_tool`, not the handlers directly. Calling a handler
directly skips the pydantic argument layer, and that layer is where a real bug hid: the JSON
schema advertised `evidence` while the pydantic model did not declare it, and
`model_config = extra="ignore"` silently dropped it, so every fact was stored with empty
evidence no matter what the model sent. A handler-level test cannot see that.
"""
import json

from django.test import TestCase

from api.tests.factories import make_lead, make_tenant
from intelligence.models import (
    FactCategory,
    FactStatus,
    LeadFact,
    LeadLatestInteraction,
    MemoryReviewItem,
)
from intelligence.services import facts
from voice import tools
from voice.state import Session


class ToolTestCase(TestCase):
    def setUp(self):
        self.tenant = make_tenant("tool-a")
        self.lead = make_lead(self.tenant, 1, first_name="Dana")

    def session(self):
        return Session(call_sid="sid-1", lead_id=self.lead.id, tenant_id=self.tenant.id,
                       provider="twilio")

    # `tool_name` is positional-ONLY: several tools take an argument literally called
    # `name` (record_preference), which would otherwise collide with the helper's own
    # parameter and raise "got multiple values for argument".
    def call(self, tool_name, /, session=None, call_id="", **args):
        """Invoke a tool the way the live agent does — through the validation layer."""
        raw = tools.run_tool(session or self.session(), tool_name, args, tool_call_id=call_id)
        return json.loads(raw)


class EvidencePlumbingTests(ToolTestCase):
    """Regression pin for the bug above: evidence must survive the pydantic layer."""

    def test_update_lead_details_evidence_reaches_the_fact(self):
        self.call("update_lead_details", timeline="3 months",
                  evidence="I'd like to move in about three months")
        fact = facts.fact_map(self.lead)["timeline"]
        self.assertIn("three months", fact.evidence_text,
                      "evidence was stripped before reaching the handler")

    def test_update_lead_details_confirmed_flag_survives_too(self):
        self.call("update_lead_details", timeline="3 months",
                  evidence="three months — correct? yes", confirmed=True)
        self.assertTrue(facts.fact_map(self.lead)["timeline"].explicitly_confirmed)

    def test_every_memory_tool_declares_evidence_in_both_schemas(self):
        """The JSON schema and the pydantic model must not drift apart again."""
        json_schemas = {t["function"]["name"]: t["function"]["parameters"]
                        for t in tools.OPENAI_TOOLS}
        for name in tools._MEMORY_TOOLS:
            if name == "set_next_best_action":
                continue  # a recommendation, not a claim about the caller — no evidence
            with self.subTest(tool=name):
                advertised = set(json_schemas[name].get("properties", {}))
                declared = set(tools._ARG_SCHEMAS[name].model_fields)
                self.assertIn("evidence", advertised)
                self.assertIn("evidence", declared)
                self.assertFalse(
                    advertised - declared,
                    f"{name} advertises {sorted(advertised - declared)} but the pydantic "
                    f"model does not declare them — run_tool will silently drop them")


class IdentityToolTests(ToolTestCase):
    def test_email_is_normalised_before_storage(self):
        self.call("update_lead_identity", field="email", value="  DANA@Example.TEST ",
                  evidence="d-a-n-a at example dot test", confirmed=True)
        self.assertEqual(facts.fact_map(self.lead)["identity.email"].normalised_value,
                         "dana@example.test")

    def test_unknown_field_is_refused(self):
        result = self.call("update_lead_identity", field="ssn", value="123",
                           evidence="my social")
        self.assertEqual(result["status"], tools.STATUS_INVALID)
        self.assertFalse(LeadFact.objects.filter(lead=self.lead).exists())

    def test_unconfirmed_identity_prompts_a_readback(self):
        result = self.call("update_lead_identity", field="email", value="dana@example.test",
                           evidence="it's dana at example test")
        self.assertIn("read it back", result["user_message"])

    def test_identity_without_evidence_is_stored_unconfirmed(self):
        self.call("update_lead_identity", field="email", value="dana@example.test",
                  evidence="", confirmed=True)
        fact = facts.fact_map(self.lead)["identity.email"]
        self.assertFalse(fact.explicitly_confirmed,
                         "a critical value may not be confirmed without read-back evidence")
        self.assertEqual(fact.normalised_value, "dana@example.test",
                         "...but the value itself must not be lost")


class RecordToolTests(ToolTestCase):
    def test_record_lead_fact_stores_with_category(self):
        self.call("record_lead_fact", category="decision_maker", key="spouse",
                  value="wife decides jointly", evidence="my wife and I decide together")
        fact = facts.fact_map(self.lead)["decision_maker.spouse"]
        self.assertEqual(fact.category, FactCategory.DECISION_MAKER)

    def test_unknown_category_falls_back_to_other(self):
        self.call("record_lead_fact", category="nonsense", key="pets", value="two dogs",
                  evidence="we have two dogs")
        self.assertIn("other.pets", facts.fact_map(self.lead))

    def test_preferences_accumulate_rather_than_supersede(self):
        self.call("record_preference", name="best_time", value="evenings",
                  evidence="evenings work best")
        self.call("record_preference", name="channel", value="text me",
                  evidence="please text rather than call")
        self.assertEqual(
            facts.active_facts(self.lead, categories=[FactCategory.PREFERENCE]).count(), 2)

    def test_objections_accumulate_and_prompt_acknowledgement(self):
        result = self.call("record_objection", kind="price", detail="commission too high",
                           evidence="that commission sounds high")
        self.assertIn("Acknowledge it", result["user_message"])
        self.call("record_objection", kind="timing", detail="not until spring",
                  evidence="we're not moving until spring")
        self.assertEqual(
            facts.active_facts(self.lead, categories=[FactCategory.OBJECTION]).count(), 2)

    def test_commitment_direction_is_preserved(self):
        self.call("record_commitment", who="business", what="email the fee breakdown",
                  due="this afternoon", evidence="I'll email that this afternoon")
        self.call("record_commitment", who="lead", what="talk to his wife",
                  evidence="I'll speak to my wife tonight")
        keys = list(facts.fact_map(self.lead))
        self.assertTrue(any(k.startswith("commitment.business_") for k in keys))
        self.assertTrue(any(k.startswith("commitment.lead_") for k in keys))

    def test_business_commitment_reminds_the_agent_to_say_when(self):
        result = self.call("record_commitment", who="business", what="send listings",
                           evidence="I'll send those over")
        self.assertIn("OUR promise", result["user_message"])

    def test_commitment_due_date_is_folded_into_the_value(self):
        self.call("record_commitment", who="business", what="send listings", due="Friday",
                  evidence="I'll send those Friday")
        fact = next(f for f in facts.active_facts(self.lead,
                                                  categories=[FactCategory.COMMITMENT]))
        self.assertIn("Friday", fact.fact_value)

    def test_followup_request_is_recorded(self):
        self.call("record_followup_request", request="do you handle rentals?",
                  evidence="do you handle rentals too?")
        self.assertEqual(
            facts.active_facts(self.lead, categories=[FactCategory.FOLLOW_UP]).count(), 1)

    def test_missing_required_argument_is_refused_not_saved(self):
        for name, args in (
            ("record_lead_fact", {"category": "need", "key": "", "value": "x",
                                  "evidence": "e"}),
            ("record_objection", {"kind": "price", "detail": "", "evidence": "e"}),
            ("record_commitment", {"who": "lead", "what": "", "evidence": "e"}),
            ("record_followup_request", {"request": "", "evidence": "e"}),
        ):
            with self.subTest(tool=name):
                result = self.call(name, **args)
                self.assertEqual(result["status"], tools.STATUS_INVALID)


class ConfirmAndCorrectTests(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.call("update_lead_details", budget_max="500k", evidence="around five hundred k")

    def test_confirm_marks_an_existing_fact_confirmed(self):
        result = self.call("confirm_lead_fact", key="budget.max",
                           evidence="yes, five hundred is right")
        self.assertEqual(result["status"], tools.STATUS_SUCCESS)
        self.assertTrue(facts.fact_map(self.lead)["budget.max"].explicitly_confirmed)

    def test_confirming_something_we_do_not_have_is_refused(self):
        result = self.call("confirm_lead_fact", key="financing", evidence="yes")
        self.assertEqual(result["status"], tools.STATUS_INVALID)
        self.assertIn("record it instead", result["user_message"])

    def test_correction_supersedes_and_keeps_history(self):
        self.call("correct_lead_fact", key="budget.max", value="650k",
                  evidence="actually it's six fifty")
        chain = list(facts.history_for(self.lead, "budget.max"))
        self.assertEqual(len(chain), 2)
        self.assertEqual(chain[0].normalised_value, "650000")
        self.assertEqual(chain[1].status, FactStatus.SUPERSEDED)

    def test_correction_beats_a_previously_confirmed_value(self):
        self.call("confirm_lead_fact", key="budget.max", evidence="yes five hundred")
        self.call("correct_lead_fact", key="budget.max", value="650k",
                  evidence="sorry, six fifty")
        self.assertEqual(facts.fact_map(self.lead)["budget.max"].normalised_value, "650000")
        self.assertFalse(MemoryReviewItem.objects.filter(lead=self.lead).exists(),
                         "an explicit correction is authoritative, not a conflict")

    def test_correction_prompts_a_readback(self):
        result = self.call("correct_lead_fact", key="budget.max", value="650k",
                           evidence="six fifty")
        self.assertIn("Read the corrected value back", result["user_message"])


class ConflictTests(ToolTestCase):
    def test_contradicting_a_confirmed_value_queues_a_human_and_saves_nothing(self):
        self.call("record_lead_fact", category="timeline", key="move", value="3 months",
                  evidence="three months — right? yes", confirmed=True)
        result = self.call("record_lead_fact", category="timeline", key="move",
                           value="2 years", evidence="mumbled two years")

        self.assertFalse(result["data"]["saved"])
        self.assertTrue(result["data"]["needs_review"])
        self.assertIn("double-check", result["user_message"])
        self.assertEqual(facts.fact_map(self.lead)["timeline.move"].normalised_value,
                         "3 months")
        self.assertTrue(MemoryReviewItem.objects.filter(lead=self.lead).exists())

    def test_the_agent_is_told_not_to_argue(self):
        self.call("record_lead_fact", category="timeline", key="move", value="3 months",
                  evidence="yes three months", confirmed=True)
        result = self.call("record_lead_fact", category="timeline", key="move",
                           value="2 years", evidence="two years")
        self.assertIn("Don't argue", result["user_message"])


class NextBestActionTests(ToolTestCase):
    def test_action_lands_on_the_snapshot_not_the_lead_column(self):
        original = self.lead.next_action
        self.call("set_next_best_action", action="send fee breakdown",
                  reason="promised on the call")
        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.next_best_action, "send fee breakdown")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.next_action, original)

    def test_empty_action_is_refused(self):
        result = self.call("set_next_best_action", action="", reason="x")
        self.assertEqual(result["status"], tools.STATUS_INVALID)


class NoLeadTests(TestCase):
    """An unidentified inbound caller must not produce tenant-less orphan facts."""

    def setUp(self):
        self.tenant = make_tenant("tool-b")

    def test_memory_tools_refuse_without_a_lead(self):
        session = Session(call_sid="sid-x", lead_id=None, tenant_id=self.tenant.id,
                          provider="twilio")
        for name, args in (
            ("update_lead_identity", {"field": "email", "value": "a@b.test", "evidence": "e"}),
            ("record_lead_fact", {"category": "need", "key": "k", "value": "v", "evidence": "e"}),
            ("record_preference", {"name": "p", "value": "v", "evidence": "e"}),
            ("record_objection", {"kind": "price", "detail": "d", "evidence": "e"}),
            ("record_commitment", {"who": "lead", "what": "w", "evidence": "e"}),
            ("record_followup_request", {"request": "r", "evidence": "e"}),
            ("set_next_best_action", {"action": "a"}),
            ("confirm_lead_fact", {"key": "timeline", "evidence": "e"}),
            ("correct_lead_fact", {"key": "timeline", "value": "v", "evidence": "e"}),
        ):
            with self.subTest(tool=name):
                result = json.loads(tools.run_tool(session, name, args))
                self.assertEqual(result["status"], tools.STATUS_INVALID)
        self.assertEqual(LeadFact.objects.count(), 0)


class IdempotencyTests(ToolTestCase):
    def test_a_replayed_tool_call_id_does_not_double_write(self):
        session = self.session()
        self.call("record_objection", session=session, call_id="obj-1", kind="price",
                  detail="too expensive", evidence="that's too expensive")
        self.call("record_objection", session=session, call_id="obj-1", kind="price",
                  detail="too expensive", evidence="that's too expensive")
        self.assertEqual(
            facts.active_facts(self.lead, categories=[FactCategory.OBJECTION]).count(), 1)


class ToolProfileTests(TestCase):
    """P4-07 mitigation / pre-builds P5-02."""

    def test_full_profile_advertises_every_registered_tool(self):
        self.assertEqual(len(tools.tools_for("full")), len(tools.OPENAI_TOOLS))

    def test_default_is_the_full_set_so_behaviour_is_unchanged(self):
        self.assertEqual(tools.tools_for(), tools.OPENAI_TOOLS)

    def test_an_unknown_profile_falls_back_to_full(self):
        """A typo must never silently strip the agent's ability to book or hang up."""
        self.assertEqual(tools.tools_for("typo"), tools.OPENAI_TOOLS)

    def test_discovery_profile_drops_scheduling_but_keeps_safety_tools(self):
        names = {t["function"]["name"] for t in tools.tools_for("discovery")}
        self.assertIn("record_objection", names)
        self.assertNotIn("hold_appointment_slot", names)
        for essential in ("mark_dnc", "end_call", "transfer_call"):
            self.assertIn(essential, names, "safety tools are never profile-gated")

    def test_scheduling_profile_keeps_booking_and_safety(self):
        names = {t["function"]["name"] for t in tools.tools_for("scheduling")}
        self.assertIn("finalize_appointment", names)
        self.assertIn("mark_dnc", names)
        self.assertNotIn("record_objection", names)

    def test_every_profile_name_maps_to_registered_tools_only(self):
        registered = set(tools._HANDLERS)
        for profile, allowed in tools.TOOL_PROFILES.items():
            if allowed is None:
                continue
            with self.subTest(profile=profile):
                self.assertFalse(allowed - registered,
                                 f"{profile} lists tools that do not exist: "
                                 f"{sorted(allowed - registered)}")
