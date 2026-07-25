"""
Phase 4, P4-01/P4-02/P4-05 — the lead-fact write path.

These tests encode the guarantees the roadmap makes about memory, so a future refactor that
quietly breaks one fails here rather than in production:

  * history is preserved through corrections (nothing is overwritten);
  * an AI inference can never be stored as a confirmed fact;
  * a disagreement with a confirmed value opens a review item instead of winning;
  * an explicit caller correction DOES win, even over a confirmed value;
  * the four knowledge states survive a round-trip;
  * the timeline is genuinely append-only.
"""
from django.test import TestCase

from api.tests.factories import make_call, make_lead, make_tenant, make_user
from intelligence.models import (
    FactCategory,
    FactSource,
    FactStatus,
    ImmutableRecordError,
    KnowledgeState,
    LeadFact,
    LeadMemoryEvent,
    MemoryEventType,
    MemoryReviewItem,
    ReviewStatus,
    make_fact_key,
)
from intelligence.services import facts
from tenants.models import AuditLog


class RecordFactTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("facts-a")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)

    def test_first_write_creates_an_active_fact_with_evidence(self):
        fact, outcome = facts.record_fact(
            lead=self.lead, fact_key="timeline", value="3 months",
            category=FactCategory.TIMELINE, source_call=self.call,
            evidence_text="I'm looking to move in about three months",
            confidence=0.9, explicitly_confirmed=True,
        )
        self.assertEqual(outcome, "created")
        self.assertEqual(fact.status, FactStatus.ACTIVE)
        self.assertEqual(fact.normalised_value, "3 months")
        self.assertTrue(fact.explicitly_confirmed)
        self.assertIn("three months", fact.evidence_text)
        self.assertIsNotNone(fact.last_confirmed_at)

    def test_correction_supersedes_without_destroying_the_old_value(self):
        first, _ = facts.record_fact(
            lead=self.lead, fact_key="budget", value="500k",
            category=FactCategory.BUDGET, source_call=self.call,
            evidence_text="about five hundred k", confidence=0.8,
            explicitly_confirmed=True,
        )
        second, outcome = facts.correct_fact(
            lead=self.lead, fact_key="budget", value="650k",
            evidence_text="actually my budget is six fifty", source_call=self.call,
            category=FactCategory.BUDGET,
        )
        self.assertEqual(outcome, "superseded")

        first.refresh_from_db()
        self.assertEqual(first.status, FactStatus.SUPERSEDED)
        self.assertEqual(first.superseded_by_id, second.id)
        self.assertEqual(first.normalised_value, "500000")   # the old value is still readable
        self.assertEqual(second.normalised_value, "650000")

        # Exactly one active row for the key — the partial unique constraint's whole job.
        self.assertEqual(
            LeadFact.objects.filter(lead=self.lead, fact_key="budget",
                                    status=FactStatus.ACTIVE).count(), 1)
        # …and the full chain is still queryable.
        self.assertEqual(facts.history_for(self.lead, "budget").count(), 2)

    def test_correction_carries_forward_the_original_first_seen_at(self):
        first, _ = facts.record_fact(
            lead=self.lead, fact_key="location.target", value="Brooklyn",
            category=FactCategory.LOCATION, evidence_text="Brooklyn please",
            confidence=0.9, explicitly_confirmed=True,
        )
        second, _ = facts.correct_fact(
            lead=self.lead, fact_key="location.target", value="Queens",
            evidence_text="sorry, Queens", category=FactCategory.LOCATION,
        )
        self.assertEqual(second.first_seen_at, first.first_seen_at,
                         "a correction must not make a long-known fact look brand new")

    def test_same_value_again_is_a_reconfirmation_not_a_new_row(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="ASAP",
                          category=FactCategory.TIMELINE, confidence=0.5)
        fact, outcome = facts.record_fact(
            lead=self.lead, fact_key="timeline", value="asap  ",
            category=FactCategory.TIMELINE, evidence_text="as soon as possible",
            confidence=0.9, explicitly_confirmed=True,
        )
        self.assertEqual(outcome, "reconfirmed")
        self.assertEqual(LeadFact.objects.filter(lead=self.lead, fact_key="timeline").count(), 1)
        self.assertTrue(fact.explicitly_confirmed)
        self.assertAlmostEqual(fact.confidence, 0.9)

    def test_lead_column_is_kept_in_step_as_a_derived_cache(self):
        facts.record_fact(lead=self.lead, fact_key="budget.max", value="700k",
                          category=FactCategory.BUDGET, evidence_text="up to seven hundred",
                          confidence=0.9, explicitly_confirmed=True)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.budget_max, 700000)


class ConfidenceAndConflictTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("facts-b")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        self.confirmed, _ = facts.record_fact(
            lead=self.lead, fact_key="identity.email", value="real@example.test",
            category=FactCategory.IDENTITY, source_call=self.call,
            evidence_text="r-e-a-l at example dot test, correct", confidence=0.95,
            explicitly_confirmed=True,
        )

    def test_unconfirmed_disagreement_opens_review_and_writes_nothing(self):
        fact, outcome = facts.record_fact(
            lead=self.lead, fact_key="identity.email", value="guess@example.test",
            category=FactCategory.IDENTITY, source_call=self.call,
            evidence_text="maybe guess at example", confidence=0.4,
        )
        self.assertEqual(outcome, "review")
        self.assertIsNone(fact, "a disputed value must not land on the lead record")

        self.confirmed.refresh_from_db()
        self.assertEqual(self.confirmed.status, FactStatus.ACTIVE)
        self.assertEqual(self.confirmed.normalised_value, "real@example.test")

        item = MemoryReviewItem.objects.get(lead=self.lead)
        self.assertEqual(item.status, ReviewStatus.OPEN)
        self.assertEqual(item.conflicting_fact_id, self.confirmed.id)
        self.assertIsNotNone(item.task, "a review item must raise a Task so it is actually seen")

    def test_repeated_disagreement_dedupes_to_one_open_item(self):
        for _ in range(3):
            facts.record_fact(lead=self.lead, fact_key="identity.email",
                              value="guess@example.test", category=FactCategory.IDENTITY,
                              confidence=0.4)
        self.assertEqual(MemoryReviewItem.objects.filter(lead=self.lead).count(), 1)

    def test_explicit_correction_beats_a_confirmed_value(self):
        fact, outcome = facts.correct_fact(
            lead=self.lead, fact_key="identity.email", value="fixed@example.test",
            evidence_text="no, it's f-i-x-e-d at example dot test",
            category=FactCategory.IDENTITY, source_call=self.call,
        )
        self.assertEqual(outcome, "superseded")
        self.assertEqual(fact.normalised_value, "fixed@example.test")
        self.assertFalse(MemoryReviewItem.objects.filter(lead=self.lead).exists())

    def test_accepting_a_review_item_writes_the_fact(self):
        # source_call is passed here so the provenance assertion below is meaningful: it
        # proves resolve_review carries the ORIGINATING call through onto the accepted fact
        # even though the acceptance itself is a dashboard action.
        facts.record_fact(lead=self.lead, fact_key="identity.email",
                          value="guess@example.test", category=FactCategory.IDENTITY,
                          source_call=self.call, confidence=0.4)
        item = MemoryReviewItem.objects.get(lead=self.lead)
        user = make_user("reviewer")

        item, fact = facts.resolve_review(item=item, accept=True, actor=user, note="checked")

        self.assertEqual(item.status, ReviewStatus.ACCEPTED)
        self.assertIsNotNone(fact)
        self.assertEqual(fact.normalised_value, "guess@example.test")
        self.assertTrue(fact.explicitly_confirmed)
        # The reviewing human is the asserting authority, so the accepted fact is MANUAL —
        # that is what lets it outrank an already-confirmed value and skip the read-back
        # rule. Provenance survives on source_call, which still points at the origin call.
        self.assertEqual(fact.source_type, FactSource.MANUAL)
        self.assertEqual(fact.source_call_id, self.call.id)
        self.confirmed.refresh_from_db()
        self.assertEqual(self.confirmed.status, FactStatus.SUPERSEDED)

    def test_rejecting_a_review_item_changes_nothing_on_the_lead(self):
        facts.record_fact(lead=self.lead, fact_key="identity.email",
                          value="guess@example.test", category=FactCategory.IDENTITY,
                          confidence=0.4)
        item = MemoryReviewItem.objects.get(lead=self.lead)
        item, fact = facts.resolve_review(item=item, accept=False, note="caller misheard")

        self.assertEqual(item.status, ReviewStatus.REJECTED)
        self.assertIsNone(fact)
        self.confirmed.refresh_from_db()
        self.assertEqual(self.confirmed.normalised_value, "real@example.test")


class AiInferenceTests(TestCase):
    """Appendix A: "Do not mark inferred information as explicitly confirmed."."""

    def setUp(self):
        self.tenant = make_tenant("facts-c")
        self.lead = make_lead(self.tenant, 1)

    def test_ai_inference_cannot_be_recorded_as_confirmed(self):
        with self.assertRaises(facts.FactWriteError):
            facts.record_fact(
                lead=self.lead, fact_key="need.property_type", value="condo",
                category=FactCategory.NEED, source_type=FactSource.AI_INFERENCE,
                confidence=0.99, explicitly_confirmed=True,
            )

    def test_ai_inference_cannot_be_confirmed_afterwards(self):
        fact, _ = facts.record_fact(
            lead=self.lead, fact_key="need.property_type", value="condo",
            category=FactCategory.NEED, source_type=FactSource.AI_INFERENCE,
            confidence=0.7,
        )
        self.assertFalse(fact.explicitly_confirmed)
        with self.assertRaises(facts.FactWriteError):
            facts.confirm_fact(fact=fact, evidence_text="looks right")

    def test_critical_value_without_readback_evidence_is_stored_unconfirmed(self):
        fact, _ = facts.record_fact(
            lead=self.lead, fact_key="identity.email", value="noevidence@example.test",
            category=FactCategory.IDENTITY, confidence=0.9, explicitly_confirmed=True,
            evidence_text="",
        )
        self.assertFalse(fact.explicitly_confirmed,
                         "email may only be confirmed with read-back evidence")
        self.assertEqual(fact.normalised_value, "noevidence@example.test")


class KnowledgeStateTests(TestCase):
    """P4-01: unknown / not_asked / refused / not_applicable must stay distinguishable."""

    def setUp(self):
        self.tenant = make_tenant("facts-d")
        self.lead = make_lead(self.tenant, 1)

    def test_each_state_round_trips(self):
        for state in (KnowledgeState.UNKNOWN, KnowledgeState.NOT_ASKED,
                      KnowledgeState.REFUSED, KnowledgeState.NOT_APPLICABLE):
            lead = make_lead(self.tenant, hash(state) % 9000 + 100)
            fact, _ = facts.record_fact(
                lead=lead, fact_key="budget", category=FactCategory.BUDGET,
                knowledge_state=state, evidence_text="asked, no usable answer",
                confidence=0.9,
            )
            fact.refresh_from_db()
            self.assertEqual(fact.knowledge_state, state)
            self.assertEqual(fact.normalised_value, "",
                             "a non-KNOWN state carries no value to compare")

    def test_refused_is_not_the_same_as_never_asked(self):
        facts.record_fact(lead=self.lead, fact_key="budget", category=FactCategory.BUDGET,
                          knowledge_state=KnowledgeState.REFUSED,
                          evidence_text="I'd rather not say", confidence=0.9)
        current = facts.fact_map(self.lead)["budget"]
        self.assertEqual(current.knowledge_state, KnowledgeState.REFUSED)
        self.assertNotEqual(current.knowledge_state, KnowledgeState.NOT_ASKED)


class FactKeyTests(TestCase):
    def test_multi_valued_categories_require_a_discriminator(self):
        with self.assertRaises(ValueError):
            make_fact_key(FactCategory.OBJECTION)

    def test_multi_valued_facts_coexist_under_distinct_keys(self):
        tenant = make_tenant("facts-e")
        lead = make_lead(tenant, 1)
        for name, text in (("price", "too expensive"), ("timing", "not right now")):
            facts.record_fact(
                lead=lead, fact_key=make_fact_key(FactCategory.OBJECTION, name),
                value=text, category=FactCategory.OBJECTION,
                evidence_text=text, confidence=0.8, explicitly_confirmed=True,
            )
        active = facts.active_facts(lead, categories=[FactCategory.OBJECTION])
        self.assertEqual(active.count(), 2,
                         "a second objection must not supersede the first")


class TimelineTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("facts-f")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)

    def test_add_confirm_correct_each_emit_an_event(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="6 months",
                          category=FactCategory.TIMELINE, source_call=self.call,
                          evidence_text="six months", confidence=0.9,
                          explicitly_confirmed=True)
        facts.record_fact(lead=self.lead, fact_key="timeline", value="6 months",
                          category=FactCategory.TIMELINE, source_call=self.call,
                          evidence_text="yes, six months", confidence=0.95,
                          explicitly_confirmed=True)
        facts.correct_fact(lead=self.lead, fact_key="timeline", value="2 months",
                           evidence_text="actually two months", source_call=self.call,
                           category=FactCategory.TIMELINE)

        types = list(LeadMemoryEvent.objects.filter(lead=self.lead)
                     .values_list("event_type", flat=True))
        self.assertIn(MemoryEventType.FACT_ADDED, types)
        self.assertIn(MemoryEventType.FACT_CONFIRMED, types)
        self.assertIn(MemoryEventType.FACT_CORRECTED, types)

    def test_correction_event_carries_both_old_and_new(self):
        facts.record_fact(lead=self.lead, fact_key="financing", value="pre-approved",
                          category=FactCategory.FINANCING, evidence_text="pre approved",
                          confidence=0.9, explicitly_confirmed=True)
        facts.correct_fact(lead=self.lead, fact_key="financing", value="cash",
                           evidence_text="paying cash actually",
                           category=FactCategory.FINANCING)
        event = LeadMemoryEvent.objects.filter(
            lead=self.lead, event_type=MemoryEventType.FACT_CORRECTED).first()
        self.assertEqual(event.payload["old"], "pre-approved")
        self.assertEqual(event.payload["new"], "cash")

    def test_objection_gets_its_own_event_type(self):
        facts.record_fact(
            lead=self.lead, fact_key=make_fact_key(FactCategory.OBJECTION, "price"),
            value="too expensive", category=FactCategory.OBJECTION,
            evidence_text="that's too expensive", confidence=0.8,
        )
        self.assertTrue(LeadMemoryEvent.objects.filter(
            lead=self.lead, event_type=MemoryEventType.OBJECTION_RECORDED).exists())

    def test_timeline_rows_are_append_only(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="soon",
                          category=FactCategory.TIMELINE, evidence_text="soon",
                          confidence=0.9)
        event = LeadMemoryEvent.objects.filter(lead=self.lead).first()
        event.summary = "rewritten history"
        with self.assertRaises(ImmutableRecordError):
            event.save()
        with self.assertRaises(ImmutableRecordError):
            event.delete()

    def test_every_change_writes_an_audit_row_with_old_and_new(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="1 year",
                          category=FactCategory.TIMELINE, evidence_text="a year out",
                          confidence=0.9, explicitly_confirmed=True)
        facts.correct_fact(lead=self.lead, fact_key="timeline", value="1 month",
                           evidence_text="no, a month", category=FactCategory.TIMELINE)
        entry = AuditLog.objects.filter(action="lead.fact_corrected").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.metadata["old"], "1 year")
        self.assertEqual(entry.metadata["new"], "1 month")
        self.assertEqual(entry.target_id, str(self.lead.id))


class TenantIsolationTests(TestCase):
    """P9-01 in miniature: the new tables must honour `.for_tenant()` fail-closed scoping."""

    def setUp(self):
        self.t1, self.t2 = make_tenant("iso-a"), make_tenant("iso-b")
        self.lead1, self.lead2 = make_lead(self.t1, 1), make_lead(self.t2, 2)
        for lead, tenant in ((self.lead1, self.t1), (self.lead2, self.t2)):
            facts.record_fact(lead=lead, fact_key="timeline", value="now",
                              category=FactCategory.TIMELINE, tenant=tenant,
                              evidence_text="now", confidence=0.9)

    def test_facts_are_scoped_to_their_tenant(self):
        self.assertEqual(LeadFact.objects.for_tenant(self.t1).count(), 1)
        self.assertEqual(LeadFact.objects.for_tenant(self.t1).first().lead_id, self.lead1.id)

    def test_for_tenant_none_returns_nothing(self):
        self.assertEqual(LeadFact.objects.for_tenant(None).count(), 0)
        self.assertEqual(LeadMemoryEvent.objects.for_tenant(None).count(), 0)
        self.assertEqual(MemoryReviewItem.objects.for_tenant(None).count(), 0)
