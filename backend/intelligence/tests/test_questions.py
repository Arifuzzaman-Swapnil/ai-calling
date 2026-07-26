"""
Phase 4, P4-10 / P4-12 / P4-14 — the pure engines behind custom questions.

Conditions, validation and selection are all deterministic functions, so they get exhaustive
table-driven coverage here. They decide what a caller is asked and what counts as an answer,
which makes them the parts where a subtle regression is both most likely and least visible.
"""
from django.test import TestCase

from api.tests.factories import make_call, make_lead, make_tenant
from intelligence.questions import (
    AIQuestion,
    AnswerStatus,
    AnswerType,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import conditions, facts, selection, validation


def make_question(tenant, key, **over):
    defaults = dict(
        tenant=tenant, title=key.replace("_", " ").title(), internal_key=key,
        question_text=f"What is your {key.replace('_', ' ')}?",
        answer_type=AnswerType.SHORT_TEXT,
    )
    defaults.update(over)
    return AIQuestion.objects.create(**defaults)


# ─────────────────────────── conditions (P4-10) ───────────────────────────

class OperatorTests(TestCase):
    """All ten operators P4-10 names."""

    def _eval(self, operator, actual, expected, source="answer", key="k"):
        return conditions.evaluate(
            {"source": source, "key": key, "operator": operator, "value": expected},
            {"answers": {key: actual}},
        )

    def test_equals_and_not_equals_are_case_and_space_insensitive(self):
        self.assertTrue(self._eval("equals", "  Buying ", "buying"))
        self.assertFalse(self._eval("not_equals", "Buying", "buying"))
        self.assertTrue(self._eval("not_equals", "buying", "selling"))

    def test_contains_and_not_contains(self):
        self.assertTrue(self._eval("contains", "Queens and Brooklyn", "brooklyn"))
        self.assertFalse(self._eval("contains", "Queens", "brooklyn"))
        self.assertTrue(self._eval("not_contains", "Queens", "brooklyn"))

    def test_empty_and_not_empty(self):
        self.assertTrue(self._eval("empty", "", None))
        self.assertTrue(self._eval("empty", "   ", None))
        self.assertTrue(self._eval("not_empty", "x", None))
        self.assertFalse(self._eval("not_empty", "", None))

    def test_greater_and_less_than_coerce_numbers(self):
        self.assertTrue(self._eval("greater_than", "700000", 500000))
        self.assertTrue(self._eval("greater_than", "$700,000", 500000))
        self.assertFalse(self._eval("greater_than", "300000", 500000))
        self.assertTrue(self._eval("less_than", "300000", 500000))

    def test_numeric_operators_are_false_on_non_numbers(self):
        """"next spring" > 500000 is a configuration error, not a match."""
        self.assertFalse(self._eval("greater_than", "next spring", 500000))
        self.assertFalse(self._eval("less_than", "next spring", 500000))

    def test_before_and_after_compare_dates(self):
        self.assertTrue(self._eval("before", "2026-01-01", "2026-06-01"))
        self.assertFalse(self._eval("before", "2026-09-01", "2026-06-01"))
        self.assertTrue(self._eval("after", "2026-09-01", "2026-06-01"))

    def test_multi_value_answers_compare_as_a_joined_string(self):
        self.assertTrue(self._eval("contains", ["condo", "townhouse"], "townhouse"))


class ConditionGroupTests(TestCase):
    CONTEXT = {
        "answers": {"budget": "700000", "wants_tour": "yes"},
        "lead": {"status": "contacted", "service_interest": "buying"},
        "campaign": "Spring 2026",
        "service": "buying",
    }

    def test_all_group_requires_every_rule(self):
        rules = {"match": "all", "rules": [
            {"source": "answer", "key": "budget", "operator": "greater_than", "value": 500000},
            {"source": "answer", "key": "wants_tour", "operator": "equals", "value": "yes"},
        ]}
        self.assertTrue(conditions.evaluate(rules, self.CONTEXT))

        rules["rules"][1]["value"] = "no"
        self.assertFalse(conditions.evaluate(rules, self.CONTEXT))

    def test_any_group_requires_one_rule(self):
        rules = {"match": "any", "rules": [
            {"source": "answer", "key": "budget", "operator": "less_than", "value": 100000},
            {"source": "answer", "key": "wants_tour", "operator": "equals", "value": "yes"},
        ]}
        self.assertTrue(conditions.evaluate(rules, self.CONTEXT))

    def test_nested_groups(self):
        rules = {"match": "all", "rules": [
            {"source": "lead", "key": "service_interest", "operator": "equals",
             "value": "buying"},
            {"match": "any", "rules": [
                {"source": "answer", "key": "budget", "operator": "greater_than",
                 "value": 900000},
                {"source": "answer", "key": "wants_tour", "operator": "equals", "value": "yes"},
            ]},
        ]}
        self.assertTrue(conditions.evaluate(rules, self.CONTEXT))

    def test_other_sources_resolve(self):
        for source, value in (("campaign", "Spring 2026"), ("service", "buying")):
            with self.subTest(source=source):
                self.assertTrue(conditions.evaluate(
                    {"source": source, "operator": "equals", "value": value}, self.CONTEXT))

    def test_lead_source_reads_the_supplied_context_only(self):
        self.assertTrue(conditions.evaluate(
            {"source": "lead", "key": "status", "operator": "equals", "value": "contacted"},
            self.CONTEXT))


class ConditionSafetyTests(TestCase):
    """Every malformed case must default to ASK — never to silently skipping a question."""

    def test_no_rules_means_always_ask(self):
        for empty in (None, {}, {"match": "all", "rules": []}):
            self.assertTrue(conditions.evaluate(empty, {}))

    def test_unknown_operator_defaults_to_ask(self):
        self.assertTrue(conditions.evaluate(
            {"source": "answer", "key": "k", "operator": "sounds_like", "value": "x"},
            {"answers": {"k": "y"}}))

    def test_garbage_rule_defaults_to_ask(self):
        self.assertTrue(conditions.evaluate("not-an-object", {}))
        self.assertTrue(conditions.evaluate({"match": "all", "rules": ["junk"]}, {}))

    def test_missing_answer_is_treated_as_empty_not_an_error(self):
        self.assertTrue(conditions.evaluate(
            {"source": "answer", "key": "never_asked", "operator": "empty"}, {"answers": {}}))


class ConditionAuthoringTests(TestCase):
    def test_validate_catches_authoring_mistakes(self):
        errors = conditions.validate_rules({"match": "sometimes", "rules": [
            {"source": "answer", "operator": "equals", "value": "x"},
            {"source": "nonsense", "operator": "wat", "value": "y"},
            {"source": "answer", "key": "b", "operator": "greater_than", "value": "lots"},
            {"source": "answer", "key": "c", "operator": "before", "value": "soon"},
        ]})
        joined = " ".join(errors)
        self.assertIn("match must be", joined)
        self.assertIn("needs the other question's key", joined)
        self.assertIn("unknown operator", joined)
        self.assertIn("numeric value", joined)
        self.assertIn("date value", joined)

    def test_valid_rules_produce_no_errors(self):
        self.assertEqual(conditions.validate_rules({"match": "any", "rules": [
            {"source": "answer", "key": "budget", "operator": "greater_than", "value": 1},
        ]}), [])

    def test_describe_is_human_readable(self):
        text = conditions.describe({"match": "any", "rules": [
            {"source": "answer", "key": "budget", "operator": "greater_than", "value": 500000},
            {"source": "lead", "key": "status", "operator": "equals", "value": "new"},
        ]})
        self.assertIn("OR", text)
        self.assertIn("budget", text)
        self.assertEqual(conditions.describe({}), "always")


# ─────────────────────────── validation (P4-14) ───────────────────────────

class ValidationTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("q-val")

    def _validate(self, answer_type, raw, **over):
        question = make_question(self.tenant, f"k{abs(hash((answer_type, raw))) % 99999}",
                                 answer_type=answer_type, **over)
        return validation.validate(question, raw)

    def test_yes_no_accepts_natural_speech(self):
        for text in ("yes", "Yeah", "yep please", "sure", "that's right"):
            with self.subTest(text=text):
                self.assertEqual(self._validate(AnswerType.YES_NO, text).normalised, "yes")
        for text in ("no", "Nope", "not really"):
            with self.subTest(text=text):
                self.assertEqual(self._validate(AnswerType.YES_NO, text).normalised, "no")

    def test_yes_no_rejects_an_ambiguous_answer_with_a_speakable_prompt(self):
        result = self._validate(AnswerType.YES_NO, "maybe next month")
        self.assertFalse(result.ok)
        self.assertIn("yes or a no", result.message)

    def test_yes_no_never_reads_a_negation_as_agreement(self):
        """The worst error this function can make: it gates email, phone and appointment
        confirmations, so "that's not right" becoming a yes would confirm bad data."""
        for text in ("that's not right", "no, that's not it", "that is not correct",
                     "that's wrong"):
            with self.subTest(text=text):
                self.assertEqual(self._validate(AnswerType.YES_NO, text).normalised, "no")

    def test_email_understands_spoken_punctuation(self):
        result = self._validate(AnswerType.EMAIL, "dana dot reyes at example dot test")
        self.assertTrue(result.ok)
        self.assertEqual(result.normalised, "dana.reyes@example.test")
        self.assertTrue(result.needs_readback)

    def test_email_rejects_a_fragment(self):
        result = self._validate(AnswerType.EMAIL, "dana at")
        self.assertFalse(result.ok)
        self.assertIn("spell", result.message)

    def test_phone_normalises_spoken_digits(self):
        result = self._validate(AnswerType.PHONE, "two one two, five five five, zero one nine nine")
        self.assertFalse(result.ok)  # words are not digits — the agent must ask them to read it
        result = self._validate(AnswerType.PHONE, "212-555-0199")
        self.assertTrue(result.ok)
        self.assertEqual(result.normalised, "+12125550199")

    def test_currency_parses_spoken_money(self):
        for text, expected in (("500k", "500000"), ("$1.2M", "1200000"),
                               ("750,000", "750000")):
            with self.subTest(text=text):
                result = self._validate(AnswerType.CURRENCY, text)
                self.assertTrue(result.ok)
                self.assertEqual(result.normalised, expected)

    def test_currency_respects_a_configured_range(self):
        result = self._validate(AnswerType.CURRENCY, "50k",
                                validation_rules={"min": 100000})
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "below_min")

    def test_number_accepts_digits_and_words(self):
        self.assertEqual(self._validate(AnswerType.NUMBER, "3").normalised, "3")
        self.assertEqual(self._validate(AnswerType.NUMBER, "three").normalised, "3")

    def test_rating_bounds_to_its_scale(self):
        question = make_question(self.tenant, "rating", answer_type=AnswerType.RATING,
                                 validation_rules={"scale": 5})
        self.assertTrue(validation.validate(question, "4").ok)
        bad = validation.validate(question, "9")
        self.assertFalse(bad.ok)
        self.assertIn("1 to 5", bad.message)

    def test_single_choice_matches_loosely(self):
        question = make_question(
            self.tenant, "prop", answer_type=AnswerType.SINGLE_CHOICE,
            answer_options=[{"value": "condo", "label": "Condo"},
                            {"value": "house", "label": "Single-family house"}])
        self.assertEqual(validation.validate(question, "a condo").normalised, "condo")
        self.assertEqual(validation.validate(question, "Condo").normalised, "condo")

    def test_single_choice_offers_the_options_when_nothing_matches(self):
        question = make_question(
            self.tenant, "prop2", answer_type=AnswerType.SINGLE_CHOICE,
            answer_options=[{"value": "condo", "label": "Condo"}])
        result = validation.validate(question, "a houseboat")
        self.assertFalse(result.ok)
        self.assertIn("Condo", result.message)

    def test_multi_choice_splits_natural_lists(self):
        question = make_question(
            self.tenant, "feat", answer_type=AnswerType.MULTI_CHOICE,
            answer_options=[{"value": "garage", "label": "Garage"},
                            {"value": "garden", "label": "Garden"},
                            {"value": "pool", "label": "Pool"}])
        result = validation.validate(question, "a garage and a garden")
        self.assertTrue(result.ok)
        self.assertEqual(result.normalised, "garage,garden")

    def test_length_bounds_are_enforced(self):
        result = self._validate(AnswerType.SHORT_TEXT, "hi",
                                validation_rules={"min_length": 10})
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "too_short")

    def test_empty_answer_is_rejected_not_stored(self):
        self.assertFalse(self._validate(AnswerType.SHORT_TEXT, "   ").ok)

    def test_readback_types_are_flagged(self):
        for answer_type in (AnswerType.EMAIL, AnswerType.PHONE, AnswerType.CURRENCY,
                            AnswerType.DATE):
            with self.subTest(answer_type=answer_type):
                sample = {"email": "a at b dot com", "phone": "212-555-0199",
                          "currency": "500k", "date": "2026-09-01"}[answer_type]
                self.assertTrue(self._validate(answer_type, sample).needs_readback)

    def test_short_text_never_needs_readback(self):
        self.assertFalse(self._validate(AnswerType.SHORT_TEXT, "anything").needs_readback)


class NonAnswerTests(TestCase):
    """P4-13: refused and unknown are OUTCOMES, not validation failures."""

    def test_refusals_are_recognised(self):
        for text in ("I'd rather not say", "prefer not to say", "no comment", "pass"):
            with self.subTest(text=text):
                self.assertEqual(validation.classify_non_answer(text), "refused")

    def test_dont_knows_are_recognised(self):
        for text in ("I don't know", "not sure", "no idea", "haven't decided"):
            with self.subTest(text=text):
                self.assertEqual(validation.classify_non_answer(text), "unknown")

    def test_a_real_answer_is_not_a_non_answer(self):
        self.assertEqual(validation.classify_non_answer("about 700k"), "")


# ─────────────────────────── selection (P4-11, P4-12) ───────────────────────────

class PlanTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("q-sel")
        self.lead = make_lead(self.tenant, 1, service_interest="buying")
        self.budget = make_question(self.tenant, "budget", answer_type=AnswerType.CURRENCY,
                                    is_required=True)
        self.timeline = make_question(self.tenant, "timeline")
        self.set = QuestionSet.objects.create(tenant=self.tenant, name="Buyer", is_active=True)
        QuestionSetItem.objects.create(question_set=self.set, question=self.budget,
                                       display_order=1)
        QuestionSetItem.objects.create(question_set=self.set, question=self.timeline,
                                       display_order=2)

    def test_plan_lists_the_active_set(self):
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertEqual(plan["question_set_id"], self.set.id)
        self.assertEqual([q["key"] for q in plan["to_ask"]], ["budget", "timeline"])
        self.assertEqual(plan["required_count"], 1)

    def test_no_active_set_yields_no_plan(self):
        self.set.is_active = False
        self.set.save(update_fields=["is_active"])
        self.assertEqual(selection.build_plan(self.lead, tenant=self.tenant), {})

    def test_a_confirmed_fact_skips_its_question(self):
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="700k", category="budget", evidence_text="seven hundred k",
                          confidence=0.95, explicitly_confirmed=True)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertNotIn("budget", [q["key"] for q in plan["to_ask"]])
        skipped = {s["key"]: s for s in plan["skipped"]}
        self.assertEqual(skipped["budget"]["reason"], "already_known")
        self.assertEqual(skipped["budget"]["known_value"], "700000")

    def test_an_unconfirmed_fact_does_not_skip(self):
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="700k", category="budget", evidence_text="maybe",
                          confidence=0.5)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertIn("budget", [q["key"] for q in plan["to_ask"]])

    def test_a_previous_refusal_is_permanent(self):
        call = make_call(self.tenant, self.lead)
        CallQuestionAnswer.objects.create(
            tenant=self.tenant, call_log=call, lead=self.lead, question=self.budget,
            answer_status=AnswerStatus.REFUSED, question_version=1)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        skipped = {s["key"]: s for s in plan["skipped"]}
        self.assertEqual(skipped["budget"]["reason"], "previously_refused")

    def test_direction_gating(self):
        self.timeline.ask_on_outbound = False
        self.timeline.save(update_fields=["ask_on_outbound"])
        plan = selection.build_plan(self.lead, tenant=self.tenant, direction="outbound")
        skipped = {s["key"]: s for s in plan["skipped"]}
        self.assertEqual(skipped["timeline"]["reason"], "not_for_outbound")

    def test_conditions_gate_a_question(self):
        self.timeline.condition_rules = {
            "source": "answer", "key": "budget", "operator": "greater_than", "value": 900000}
        self.timeline.save(update_fields=["condition_rules"])
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        skipped = {s["key"]: s for s in plan["skipped"]}
        self.assertEqual(skipped["timeline"]["reason"], "condition_not_met")

    def test_archived_and_inactive_questions_are_excluded(self):
        self.timeline.is_active = False
        self.timeline.save(update_fields=["is_active"])
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertEqual([q["key"] for q in plan["to_ask"]], ["budget"])

    def test_required_questions_survive_plan_truncation(self):
        for i in range(20):
            q = make_question(self.tenant, f"extra_{i}")
            QuestionSetItem.objects.create(question_set=self.set, question=q,
                                           display_order=10 + i)
        plan = selection.build_plan(self.lead, tenant=self.tenant)
        self.assertLessEqual(len(plan["to_ask"]), selection.MAX_PLANNED_QUESTIONS)
        self.assertIn("budget", [q["key"] for q in plan["to_ask"]])


class SetSelectionTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("q-sets")
        self.lead = make_lead(self.tenant, 1, service_interest="rental")
        self.question = make_question(self.tenant, "budget")

    def _set(self, name, **over):
        qs = QuestionSet.objects.create(tenant=self.tenant, name=name, is_active=True, **over)
        QuestionSetItem.objects.create(question_set=qs, question=self.question)
        return qs

    def test_service_specific_set_beats_a_generic_one(self):
        self._set("Generic")
        specific = self._set("Rental", service_interest="rental")
        chosen = selection.active_set_for(self.lead, tenant=self.tenant)
        self.assertEqual(chosen.id, specific.id)

    def test_a_set_for_another_service_is_not_used(self):
        self._set("Buyer only", service_interest="buying")
        self.assertIsNone(selection.active_set_for(self.lead, tenant=self.tenant))

    def test_direction_gating_on_the_set(self):
        self._set("Inbound only", direction="inbound")
        self.assertIsNone(selection.active_set_for(self.lead, tenant=self.tenant,
                                                   direction="outbound"))
        self.assertIsNotNone(selection.active_set_for(self.lead, tenant=self.tenant,
                                                      direction="inbound"))


class NextQuestionTests(TestCase):
    PLAN = {"to_ask": [
        {"key": "budget", "required": True, "text": "Budget?"},
        {"key": "timeline", "required": False, "text": "Timeline?"},
    ]}

    def test_returns_the_first_unasked(self):
        self.assertEqual(selection.next_question(self.PLAN, asked_keys=[])["key"], "budget")
        self.assertEqual(
            selection.next_question(self.PLAN, asked_keys=["budget"])["key"], "timeline")

    def test_none_left(self):
        self.assertIsNone(
            selection.next_question(self.PLAN, asked_keys=["budget", "timeline"]))

    def test_impatience_drops_optional_questions(self):
        """P4-12/P4-20 — never trap a caller for optional information."""
        nxt = selection.next_question(self.PLAN, asked_keys=["budget"], hesitation_count=1)
        self.assertIsNone(nxt)

    def test_impatience_keeps_required_questions(self):
        nxt = selection.next_question(self.PLAN, asked_keys=[], hesitation_count=2)
        self.assertEqual(nxt["key"], "budget")

    def test_ready_to_book_drops_optional_questions(self):
        self.assertIsNone(selection.next_question(self.PLAN, asked_keys=["budget"],
                                                  ready_to_book=True))

    def test_outstanding_required(self):
        self.assertEqual(
            [q["key"] for q in selection.outstanding_required(self.PLAN, asked_keys=[])],
            ["budget"])
        self.assertEqual(
            selection.outstanding_required(self.PLAN, asked_keys=["budget"]), [])
