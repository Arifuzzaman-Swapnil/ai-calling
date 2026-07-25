"""
Phase 4, P4-08 — post-call structured extraction.

The LLM is mocked throughout: what is under test is the CONTRACT around the model, not the
model. Specifically, the three rules that make an automated extractor safe to point at a
customer database:

  1. an extracted item can never become a confirmed fact (Appendix A);
  2. an item with no verbatim evidence is dropped, not stored with empty evidence;
  3. anything uncertain, or any identity change, goes to a human instead of the record.
"""
import json
from unittest.mock import MagicMock, patch

from django.test import TestCase

from api.tests.factories import make_call, make_lead, make_tenant
from intelligence.models import (
    FactSource,
    LeadFact,
    LeadLatestInteraction,
    MemoryReviewItem,
    ReviewKind,
    ReviewStatus,
)
from intelligence.services import extraction, facts

_TRANSCRIPT = (
    "agent: Hi Dana, this is Alex from the team — is now a good time?\n"
    "caller: Sure, go ahead.\n"
    "caller: I'm looking at a three-bed in Astoria, up to about six fifty.\n"
    "caller: Honestly the commission worries me a bit.\n"
    "agent: Understood. I'll email you the fee breakdown this afternoon.\n"
    "caller: I'll talk it over with my wife tonight.\n"
    "caller: Oh — do you handle rentals too?\n"
)


def _payload(**over):
    data = {
        "identity_updates": [],
        "verified_facts": [
            {"key": "property_type", "value": "three-bed", "evidence": "a three-bed in Astoria",
             "confidence": 0.9, "speaker": "caller"},
        ],
        "preferences": [],
        "motivations": [],
        "pain_points": [],
        "objections": [
            {"key": "commission", "value": "worried about the commission",
             "evidence": "the commission worries me a bit", "confidence": 0.9,
             "speaker": "caller"},
        ],
        "lead_commitments": [
            {"key": "discuss", "value": "will talk it over with his wife tonight",
             "evidence": "I'll talk it over with my wife tonight", "confidence": 0.95,
             "speaker": "caller"},
        ],
        "business_commitments": [
            {"key": "email_fees", "value": "email the fee breakdown this afternoon",
             "evidence": "I'll email you the fee breakdown this afternoon",
             "confidence": 0.95, "speaker": "agent"},
        ],
        "unanswered_questions": [
            {"key": "rentals", "value": "do you handle rentals too?",
             "evidence": "do you handle rentals too?", "confidence": 0.9,
             "speaker": "caller"},
        ],
        "next_best_action": {"action": "send fee breakdown", "reason": "promised on the call",
                             "confidence": 0.9},
        "relationship_summary": "Dana is looking at a three-bed in Astoria.",
        "opening_analysis": {"correct_person_confirmed": True, "permission_asked": True},
        "closing_analysis": {"next_step_agreed": True},
        "evidence_spans": [{"claim": "budget 650k", "quote": "up to about six fifty"}],
    }
    data.update(over)
    return data


def _mock_openai(payload):
    """Patch the OpenAI client extraction uses, returning `payload` as the completion."""
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = json.dumps(payload)
    client = MagicMock()
    client.chat.completions.create.return_value = response
    return patch("openai.OpenAI", return_value=client)


class ExtractionTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ext-a")
        self.lead = make_lead(self.tenant, 1, first_name="Dana")
        self.call = make_call(self.tenant, self.lead, transcript=_TRANSCRIPT)
        self.key_patch = patch("voice.tenancy.openai_key", return_value="sk-test")
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)

    def _run(self, payload=None):
        with _mock_openai(payload if payload is not None else _payload()):
            return extraction.extract_for_call(self.call)

    def test_extracted_facts_are_never_confirmed(self):
        """Appendix A: "No AI-generated assumption may be saved as a confirmed lead fact."."""
        self._run()
        written = LeadFact.objects.filter(lead=self.lead)
        self.assertTrue(written.exists())
        for fact in written:
            self.assertFalse(fact.explicitly_confirmed, f"{fact.fact_key} was auto-confirmed")
            self.assertEqual(fact.source_type, FactSource.AI_INFERENCE)

    def test_an_extracted_fact_cannot_be_confirmed_afterwards_either(self):
        self._run()
        fact = LeadFact.objects.filter(lead=self.lead).first()
        with self.assertRaises(facts.FactWriteError):
            facts.confirm_fact(fact=fact, evidence_text="looks fine")

    def test_objections_and_commitments_land_with_their_evidence(self):
        self._run()
        stored = {f.fact_key: f for f in LeadFact.objects.filter(lead=self.lead)}
        objection = stored.get("objection.commission")
        self.assertIsNotNone(objection)
        self.assertIn("commission worries me", objection.evidence_text)

        commitments = [k for k in stored if k.startswith("commitment.")]
        self.assertGreaterEqual(len(commitments), 2,
                                "lead and business commitments must both be recorded")

    def test_items_without_evidence_are_dropped(self):
        result = self._run(_payload(verified_facts=[
            {"key": "budget", "value": "650000", "evidence": "", "confidence": 0.99,
             "speaker": "caller"},
        ]))
        self.assertEqual(result["verified_facts"], [])
        self.assertFalse(LeadFact.objects.filter(lead=self.lead, fact_key="need.budget").exists())

    def test_low_confidence_items_go_to_review_not_the_record(self):
        self._run(_payload(verified_facts=[
            {"key": "budget", "value": "650000", "evidence": "up to about six fifty",
             "confidence": 0.4, "speaker": "caller"},
        ], objections=[], lead_commitments=[], business_commitments=[],
            unanswered_questions=[]))

        self.assertFalse(LeadFact.objects.filter(lead=self.lead, fact_key="need.budget").exists())
        item = MemoryReviewItem.objects.filter(lead=self.lead,
                                               kind=ReviewKind.LOW_CONFIDENCE).first()
        self.assertIsNotNone(item)
        self.assertEqual(item.status, ReviewStatus.OPEN)
        self.assertEqual(item.proposed["value"], "650000")

    def test_identity_changes_always_go_to_review_however_confident(self):
        """A wrong email means the confirmation never arrives — never auto-apply."""
        self._run(_payload(identity_updates=[
            {"key": "email", "value": "dana.new@example.test",
             "evidence": "my email is dana dot new at example dot test",
             "confidence": 0.99, "speaker": "caller"},
        ]))
        self.assertFalse(
            LeadFact.objects.filter(lead=self.lead, fact_key="identity.email").exists())
        self.assertTrue(MemoryReviewItem.objects.filter(
            lead=self.lead, kind=ReviewKind.UNVERIFIED_IDENTITY).exists())

    def test_unknown_identity_keys_are_ignored(self):
        self._run(_payload(identity_updates=[
            {"key": "ssn", "value": "123-45-6789", "evidence": "my social is...",
             "confidence": 0.99, "speaker": "caller"},
        ]))
        self.assertFalse(MemoryReviewItem.objects.filter(
            lead=self.lead, kind=ReviewKind.UNVERIFIED_IDENTITY).exists())

    def test_motivations_and_pain_points_are_recorded_but_not_written_as_facts(self):
        """Interpretation belongs in the note, not on the permanent record."""
        result = self._run(_payload(motivations=[
            {"key": "growing_family", "value": "needs more space",
             "evidence": "we're running out of room", "confidence": 0.95,
             "speaker": "caller"},
        ]))
        self.assertEqual(len(result["motivations"]), 1)
        self.assertFalse(LeadFact.objects.filter(lead=self.lead,
                                                 fact_key__startswith="motivation").exists())

    def test_next_best_action_lands_on_the_snapshot_not_the_lead_column(self):
        original = self.lead.next_action
        self._run()
        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.next_best_action, "send fee breakdown")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.next_action, original,
                         "Lead.next_action is owned by the rule-based scorer")

    def test_a_later_snapshot_refresh_does_not_clobber_the_recommendation(self):
        """Regression pin: `refresh_latest` also writes next_best_action, from the
        rule-based scorer. It must treat itself as the FALLBACK — otherwise any later
        appointment or message change wipes the richer recommendation this call produced."""
        from intelligence.services import snapshots

        self._run()
        snapshots.refresh_latest(self.lead, call=self.call, channel="sms")

        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.next_best_action, "send fee breakdown")
        self.assertEqual(snap.next_best_action_reason, "promised on the call")

    def test_the_scorer_still_fills_the_gap_when_extraction_has_no_opinion(self):
        from intelligence.services import snapshots

        self.lead.next_action = "call back next week"
        self.lead.save(update_fields=["next_action"])
        snapshots.refresh_latest(self.lead, call=self.call)

        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.next_best_action, "call back next week")
        self.assertEqual(snap.next_best_action_confidence, 0.0,
                         "a rule-derived action carries no model confidence")

    def test_the_raw_blob_is_stored_in_the_roadmap_shape(self):
        self._run()
        self.call.refresh_from_db()
        for key in extraction.EMPTY_EXTRACTION:
            self.assertIn(key, self.call.collected_fields)
        self.assertEqual(self.call.collected_fields["relationship_summary"],
                         "Dana is looking at a three-bed in Astoria.")

    def test_rerunning_is_idempotent(self):
        self._run()
        first = LeadFact.objects.filter(lead=self.lead).count()
        self._run()
        self.assertEqual(LeadFact.objects.filter(lead=self.lead).count(), first,
                         "a Celery retry must not duplicate the lead's facts")

    def test_malformed_model_output_is_coerced_not_propagated(self):
        result = self._run({"verified_facts": "not-a-list", "next_best_action": "nope",
                            "relationship_summary": 42})
        self.assertEqual(result["verified_facts"], [])
        self.assertEqual(result["next_best_action"], {})
        self.assertEqual(result["relationship_summary"], "42")

    def test_confidence_is_clamped(self):
        result = self._run(_payload(verified_facts=[
            {"key": "property_type", "value": "condo", "evidence": "a condo",
             "confidence": 47, "speaker": "caller"},
        ]))
        self.assertEqual(result["verified_facts"][0]["confidence"], 1.0)


class DegradedPathTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ext-b")
        self.lead = make_lead(self.tenant, 1)

    def test_no_api_key_returns_the_empty_shape(self):
        call = make_call(self.tenant, self.lead, transcript=_TRANSCRIPT)
        with patch("voice.tenancy.openai_key", return_value=""):
            result = extraction.extract_for_call(call)
        self.assertEqual(result, extraction.EMPTY_EXTRACTION)
        self.assertFalse(LeadFact.objects.filter(lead=self.lead).exists())

    def test_short_transcript_is_skipped(self):
        call = make_call(self.tenant, self.lead, transcript="hello")
        with patch("voice.tenancy.openai_key", return_value="sk-test"):
            result = extraction.extract_for_call(call)
        self.assertEqual(result, extraction.EMPTY_EXTRACTION)

    def test_llm_failure_does_not_raise(self):
        call = make_call(self.tenant, self.lead, transcript=_TRANSCRIPT)
        with patch("voice.tenancy.openai_key", return_value="sk-test"), \
             patch("openai.OpenAI", side_effect=RuntimeError("api down")):
            result = extraction.extract_for_call(call)
        self.assertEqual(result, extraction.EMPTY_EXTRACTION)

    def test_no_lead_is_handled(self):
        self.assertEqual(extraction.extract_for_call(None), extraction.EMPTY_EXTRACTION)


class TaskTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ext-c")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, transcript=_TRANSCRIPT)

    def test_task_runs_extraction_and_reports_a_count(self):
        from intelligence.tasks import extract_call_intelligence_task

        with patch("voice.tenancy.openai_key", return_value="sk-test"), _mock_openai(_payload()):
            result = extract_call_intelligence_task(self.call.id)
        self.assertEqual(result["call_id"], self.call.id)
        self.assertGreater(result["facts"], 0)

    def test_task_tolerates_a_missing_call(self):
        from intelligence.tasks import extract_call_intelligence_task

        self.assertIsNone(extract_call_intelligence_task(999999))

    def test_refresh_snapshot_task(self):
        from intelligence.tasks import refresh_latest_interaction_task

        refresh_latest_interaction_task(self.lead.id, call_log_id=self.call.id, channel="call")
        self.assertTrue(LeadLatestInteraction.objects.filter(lead=self.lead).exists())

    def test_capture_first_interaction_task_is_idempotent(self):
        from intelligence.models import LeadFirstInteraction
        from intelligence.tasks import capture_first_interaction_task

        capture_first_interaction_task(self.lead.id)
        capture_first_interaction_task(self.lead.id)
        self.assertEqual(LeadFirstInteraction.objects.filter(lead=self.lead).count(), 1)
