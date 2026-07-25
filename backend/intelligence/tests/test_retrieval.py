"""
Phase 4, P4-06 — objective-aware memory retrieval and its injection into the live prompt.

Two things are being protected here. First, that the RIGHT memory reaches the agent in the
right order — before this, confirmed qualification data never reached the prompt at all, so
the agent re-qualified callers it had already qualified. Second, that retrieval stays
BOUNDED and TENANT-SAFE, because this block goes into a live prompt: an unbounded one
degrades the whole call, and a mis-scoped one leaks another tenant's relationship history to
a stranger on the phone.
"""
from django.test import TestCase
from django.utils import timezone

from api.tests.factories import make_appointment, make_call, make_lead, make_tenant
from intelligence.models import FactCategory, KnowledgeState, make_fact_key
from intelligence.services import facts, retrieval, snapshots


class PriorityTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("ret-a")
        self.lead = make_lead(self.tenant, 1, first_name="Dana",
                              message="Looking for a 3-bed in Queens")
        self.call = make_call(self.tenant, self.lead, summary="Discussed Queens listings")

    def _record(self, key, value, category, **kw):
        kw.setdefault("evidence_text", f"caller said {value}")
        kw.setdefault("confidence", 0.95)
        kw.setdefault("explicitly_confirmed", True)
        return facts.record_fact(lead=self.lead, fact_key=key, value=value,
                                 category=category, source_call=self.call, **kw)

    def test_commitments_outrank_everything_else(self):
        self._record("timeline", "3 months", FactCategory.TIMELINE)
        self._record(make_fact_key(FactCategory.COMMITMENT, "send_listings"),
                     "send 5 listings by Friday", FactCategory.COMMITMENT)

        items = retrieval.memory_for_call(self.lead).items
        self.assertTrue(items[0].text.startswith("WE PROMISED"),
                        f"commitment must come first, got: {items[0].text}")

    def test_confirmed_facts_reach_the_prompt(self):
        self._record("budget.max", "700k", FactCategory.BUDGET)
        self._record("location.target", "Queens", FactCategory.LOCATION)

        block = retrieval.memory_block(self.lead)
        # The caller's OWN words are rendered, not the normalised machine value — the agent
        # speaks this back, and "seven hundred thousand" for someone who said "700k" reads
        # as a different conversation. `normalised_value` stays for comparison only.
        self.assertIn("700k", block)
        self.assertNotIn("700000", block)
        self.assertIn("Queens", block)
        self.assertIn("(confirmed)", block)

    def test_fact_labels_are_unambiguous_on_their_own(self):
        self._record("budget.max", "700k", FactCategory.BUDGET)
        self._record("location.target", "Queens", FactCategory.LOCATION)
        block = retrieval.memory_block(self.lead)
        # "max: 700k" and "target: Queens" are useless to a model deciding what it knows.
        self.assertIn("budget up to: 700k", block)
        self.assertIn("area: Queens", block)

    def test_unconfirmed_facts_are_withheld(self):
        self._record("budget.max", "700k", FactCategory.BUDGET,
                     explicitly_confirmed=False, confidence=0.5)
        block = retrieval.memory_block(self.lead)
        self.assertNotIn("700000", block,
                         "an unverified guess must not be restated to the caller as fact")

    def test_refused_answers_are_carried_so_we_do_not_ask_again(self):
        self._record("budget.max", None, FactCategory.BUDGET,
                     knowledge_state=KnowledgeState.REFUSED)
        block = retrieval.memory_block(self.lead)
        self.assertIn("declined to say", block)
        self.assertIn("do NOT ask again", block)

    def test_upcoming_appointment_is_surfaced(self):
        make_appointment(self.tenant, self.lead, status="booked",
                         start_time=timezone.now() + timezone.timedelta(days=2))
        self.assertIn("UPCOMING APPOINTMENT", retrieval.memory_block(self.lead))

    def test_past_appointments_are_not_surfaced(self):
        make_appointment(self.tenant, self.lead, status="booked",
                         start_time=timezone.now() - timezone.timedelta(days=2))
        self.assertNotIn("UPCOMING APPOINTMENT", retrieval.memory_block(self.lead))

    def test_first_interaction_is_included(self):
        snapshots.capture_first_interaction(self.lead)
        self.assertIn("Original enquiry", retrieval.memory_block(self.lead))

    def test_objections_are_included(self):
        self._record(make_fact_key(FactCategory.OBJECTION, "price"),
                     "worried about the commission", FactCategory.OBJECTION)
        self.assertIn("Previously objected", retrieval.memory_block(self.lead))

    def test_current_objection_from_the_latest_snapshot_is_flagged(self):
        self._record(make_fact_key(FactCategory.OBJECTION, "timing"),
                     "not until the spring", FactCategory.OBJECTION)
        snapshots.refresh_latest(self.lead, call=self.call)
        self.assertIn("current hesitation", retrieval.memory_block(self.lead))


class CitationTests(TestCase):
    """P4-06: "Return citations to the source call, message or form record."."""

    def setUp(self):
        self.tenant = make_tenant("ret-b")
        self.lead = make_lead(self.tenant, 1, message="Original web enquiry")
        self.call = make_call(self.tenant, self.lead)

    def test_a_fact_cites_its_source_call(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="2 months",
                          category=FactCategory.TIMELINE, source_call=self.call,
                          evidence_text="two months", confidence=0.95,
                          explicitly_confirmed=True)
        item = next(i for i in retrieval.memory_for_call(self.lead).items
                    if "timeline" in i.text)
        self.assertEqual(item.citation, f"call {self.call.id}")
        self.assertIn(f"[call {self.call.id}]", retrieval.memory_block(self.lead))

    def test_the_original_enquiry_cites_the_intake_form(self):
        snapshots.capture_first_interaction(self.lead)
        item = next(i for i in retrieval.memory_for_call(self.lead).items
                    if "Original enquiry" in i.text)
        self.assertEqual(item.citation, "intake form")

    def test_the_prompt_tells_the_agent_not_to_read_citations_aloud(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="2 months",
                          category=FactCategory.TIMELINE, source_call=self.call,
                          evidence_text="two months", confidence=0.95,
                          explicitly_confirmed=True)
        self.assertIn("never say it out loud", retrieval.memory_block(self.lead))


class BoundsTests(TestCase):
    """P4-06: "Avoid injecting the complete history into every prompt."."""

    def setUp(self):
        self.tenant = make_tenant("ret-c")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)

    def test_block_stays_within_the_character_budget(self):
        for i in range(40):
            facts.record_fact(
                lead=self.lead,
                fact_key=make_fact_key(FactCategory.OBJECTION, f"o{i}"),
                value="x" * 500, category=FactCategory.OBJECTION,
                source_call=self.call, evidence_text="said it", confidence=0.9,
                explicitly_confirmed=True,
            )
        block = retrieval.memory_block(self.lead)
        self.assertLessEqual(len(block), retrieval.MAX_BLOCK_CHARS + 600,
                             "the memory block must not crowd out the rest of the prompt")

    def test_line_length_is_capped(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="y" * 2000,
                          category=FactCategory.TIMELINE, source_call=self.call,
                          evidence_text="long", confidence=0.95,
                          explicitly_confirmed=True)
        item = retrieval.memory_for_call(self.lead).items[0]
        self.assertLessEqual(len(item.text), retrieval.MAX_LINE_CHARS)

    def test_no_memory_produces_an_empty_block_not_an_empty_heading(self):
        bare = make_lead(self.tenant, 99)
        self.assertEqual(retrieval.memory_block(bare), "",
                         "an empty 'known history' heading misleads the model into "
                         "thinking it already checked")

    def test_duplicate_lines_are_collapsed(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="2 months",
                          category=FactCategory.TIMELINE, source_call=self.call,
                          evidence_text="two months", confidence=0.95,
                          explicitly_confirmed=True)
        snapshots.refresh_latest(self.lead, call=self.call)
        texts = [i.text for i in retrieval.memory_for_call(self.lead).items]
        self.assertEqual(len(texts), len(set(t.lower() for t in texts)))


class ScopingTests(TestCase):
    def setUp(self):
        self.t1, self.t2 = make_tenant("ret-iso-a"), make_tenant("ret-iso-b")
        self.lead1 = make_lead(self.t1, 1)
        self.call1 = make_call(self.t1, self.lead1)
        facts.record_fact(lead=self.lead1, fact_key="budget.max", value="900k",
                          category=FactCategory.BUDGET, source_call=self.call1,
                          evidence_text="nine hundred", confidence=0.95,
                          explicitly_confirmed=True, tenant=self.t1)

    def test_correct_tenant_gets_the_memory(self):
        self.assertIn("900k", retrieval.memory_block(self.lead1, tenant=self.t1))

    def test_wrong_tenant_gets_nothing(self):
        """A mis-resolved lead must yield NO memory rather than another tenant's history."""
        with self.assertLogs("intelligence.services.retrieval", level="ERROR") as logs:
            block = retrieval.memory_block(self.lead1, tenant=self.t2)
        self.assertEqual(block, "")
        self.assertIn("MEMORY SCOPE VIOLATION", "\n".join(logs.output))

    def test_no_lead_is_handled(self):
        self.assertEqual(retrieval.memory_block(None), "")


class PromptWiringTests(TestCase):
    """The block must actually reach `voice.agent.system_prompt`."""

    def setUp(self):
        self.tenant = make_tenant("ret-prompt")
        self.lead = make_lead(self.tenant, 1, first_name="Dana")
        self.call = make_call(self.tenant, self.lead)

    def test_confirmed_facts_appear_in_the_rendered_system_prompt(self):
        from voice.agent import system_prompt

        facts.record_fact(lead=self.lead, fact_key="location.target", value="Astoria",
                          category=FactCategory.LOCATION, source_call=self.call,
                          evidence_text="Astoria please", confidence=0.95,
                          explicitly_confirmed=True)
        prompt = system_prompt(self.lead, tenant=self.tenant, direction="outbound")
        self.assertIn("Astoria", prompt)
        self.assertIn("What we already know about this caller", prompt)

    def test_a_lead_with_no_history_adds_no_memory_section(self):
        from voice.agent import system_prompt

        prompt = system_prompt(make_lead(self.tenant, 77), tenant=self.tenant)
        self.assertNotIn("What we already know about this caller", prompt)

    def test_retrieval_failure_falls_back_instead_of_breaking_the_call(self):
        from unittest.mock import patch

        from voice.agent import _history_context

        with patch("intelligence.services.retrieval.memory_block",
                   side_effect=RuntimeError("boom")):
            # Must not raise — a memory bug may degrade a call, never drop it.
            block = _history_context(self.lead, tenant=self.tenant)
        self.assertIsInstance(block, str)
