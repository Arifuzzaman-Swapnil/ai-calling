"""
Phase 4, Tranche C — call notes, appointment briefs, booking policy, question analytics
(P4-17 … P4-21).

The two things these tests exist to protect:

1. **Provenance survives into the note and the brief.** A confirmed fact and an AI guess must
   never end up in the same section — that separation is the entire point of P4-17, and it is
   the kind of thing a refactor silently collapses.
2. **Nothing internal reaches the customer.** P4-18's last requirement. `Appointment.notes`
   feeds the confirmation SMS/email and the Google Calendar description, so it is pinned
   against ever carrying scores, briefs or private notes.
"""
from datetime import timedelta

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
from crm.models import Appointment
from crm.services import booking
from intelligence.models import (
    AnswerStatus,
    AnswerType,
    AppointmentBrief,
    CallNote,
    FactCategory,
    FactSource,
    QuestionSet,
    QuestionSetItem,
    QuestionStatDaily,
)
from intelligence.services import analytics, answers as answer_service, briefs, facts, notes
from intelligence.tests.test_questions import make_question
from tenants.models import TenantConfig, TenantMembership


def admin_client(tenant):
    user = make_user(f"cadmin_{tenant.slug}")
    TenantMembership.objects.create(tenant=tenant, user=user,
                                    role=TenantMembership.Role.ADMIN)
    return auth_client(user), user


# ─────────────────────────── P4-17 call notes ───────────────────────────

class CallNoteTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("c-note")
        self.lead = make_lead(self.tenant, 1, message="Looking for a 3-bed in Queens")
        self.call = make_call(self.tenant, self.lead, disposition="qualified_manual_followup",
                              transcript="agent: hi\ncaller: hello")

    def _confirmed_fact(self):
        return facts.record_fact(
            lead=self.lead, tenant=self.tenant, fact_key="budget.max", value="700k",
            category=FactCategory.BUDGET, source_call=self.call,
            evidence_text="up to about seven hundred k", confidence=0.95,
            explicitly_confirmed=True)[0]

    def test_a_confirmed_fact_lands_in_the_confirmed_section_with_its_quote(self):
        self._confirmed_fact()
        note = notes.build_note(self.call)
        confirmed = note.structured["confirmed"]
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0]["value"], "700k")
        self.assertIn("seven hundred", confirmed[0]["evidence"])

    def test_an_unconfirmed_fact_is_kept_separate(self):
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="timeline",
                          value="3 months", category=FactCategory.TIMELINE,
                          source_call=self.call, evidence_text="maybe three months",
                          confidence=0.6)
        note = notes.build_note(self.call)
        self.assertEqual(note.structured["confirmed"], [])
        self.assertEqual(len(note.structured["unconfirmed"]), 1)

    def test_an_ai_inference_is_interpretation_not_a_fact(self):
        """The distinction P4-17 exists for: a model's read of someone is not something they
        said, however confident it was."""
        self.call.collected_fields = {
            "motivations": [{"key": "space", "value": "needs more space",
                             "evidence": "we're running out of room", "confidence": 0.95,
                             "speaker": "caller"}],
        }
        self.call.save(update_fields=["collected_fields"])
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="need.property_type",
                          value="condo", category=FactCategory.NEED,
                          source_type=FactSource.AI_INFERENCE, source_call=self.call,
                          evidence_text="sounded like a condo", confidence=0.9)

        note = notes.build_note(self.call)
        self.assertEqual(note.structured["confirmed"], [])
        self.assertEqual(note.structured["unconfirmed"], [],
                         "an AI inference is not merely unverified — it is interpretation")
        claims = [i["claim"] for i in note.structured["interpretation"]]
        self.assertIn("needs more space", claims)

    def test_outstanding_questions_are_collected(self):
        self.call.collected_fields = {
            "unanswered_questions": [{"key": "rentals", "value": "do you handle rentals?",
                                      "evidence": "do you handle rentals?",
                                      "confidence": 0.9, "speaker": "caller"}],
        }
        self.call.save(update_fields=["collected_fields"])
        note = notes.build_note(self.call)
        self.assertIn("do you handle rentals?",
                      [o["question"] for o in note.structured["outstanding"]])

    def test_lead_and_business_commitments_stay_apart(self):
        for name, value in (("business_email_fees", "email the fee breakdown"),
                            ("lead_ask_wife", "talk to his wife")):
            facts.record_fact(
                lead=self.lead, tenant=self.tenant,
                fact_key=f"commitment.{name}", value=value,
                category=FactCategory.COMMITMENT, source_call=self.call,
                evidence_text=value, confidence=0.9, explicitly_confirmed=True)

        commitments = notes.build_note(self.call).structured["commitments"]
        self.assertEqual(len(commitments["business"]), 1)
        self.assertEqual(len(commitments["lead"]), 1)

    def test_corrections_are_recorded_with_old_and_new(self):
        self._confirmed_fact()
        facts.correct_fact(lead=self.lead, fact_key="budget.max", value="650k",
                           evidence_text="actually six fifty", source_call=self.call,
                           category=FactCategory.BUDGET)
        corrections = notes.build_note(self.call).structured["corrections"]
        self.assertEqual(corrections[0]["old"], "700000")
        self.assertEqual(corrections[0]["new"], "650000")

    def test_the_crm_note_labels_each_section(self):
        self._confirmed_fact()
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="timeline",
                          value="3 months", category=FactCategory.TIMELINE,
                          source_call=self.call, evidence_text="maybe three months",
                          confidence=0.6)
        prose = notes.build_note(self.call).crm_note
        self.assertIn("Confirmed with the caller:", prose)
        self.assertIn("NOT confirmed", prose)

    def test_rebuilding_is_idempotent(self):
        self._confirmed_fact()
        notes.build_note(self.call)
        notes.build_note(self.call)
        self.assertEqual(CallNote.objects.filter(call_log=self.call).count(), 1)

    def test_counts_are_stored_for_list_views(self):
        self._confirmed_fact()
        note = notes.build_note(self.call)
        self.assertEqual(note.confirmed_count, 1)

    def test_the_note_works_with_no_data_at_all(self):
        bare_lead = make_lead(self.tenant, 2)
        bare_call = make_call(self.tenant, bare_lead)
        note = notes.build_note(bare_call)
        self.assertEqual(note.structured["confirmed"], [])
        self.assertTrue(note.short_summary)


# ─────────────────────── P4-18 / P4-19 appointments ───────────────────────

class AppointmentIntelligenceTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("c-appt")
        self.lead = make_lead(self.tenant, 1, message="Wants a 3-bed in Queens")
        self.call = make_call(self.tenant, self.lead)
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="700k", category=FactCategory.BUDGET, source_call=self.call,
                          evidence_text="seven hundred k", confidence=0.95,
                          explicitly_confirmed=True)
        facts.record_fact(lead=self.lead, tenant=self.tenant,
                          fact_key="objection.commission", value="commission feels high",
                          category=FactCategory.OBJECTION, source_call=self.call,
                          evidence_text="that commission sounds high", confidence=0.9,
                          explicitly_confirmed=True)

    def _book(self, summary="Wants to view 3 units"):
        return booking.book_for_lead(
            lead=self.lead, start=timezone.now() + timedelta(days=3),
            event_type="buyer_consultation", tz="America/New_York",
            summary=summary, call_log=self.call)

    def test_booking_attaches_the_collected_intelligence(self):
        appt = self._book()
        appt.refresh_from_db()
        self.assertEqual(appt.source_call_id, self.call.id)
        self.assertEqual(appt.collected["budget"], "700k")
        self.assertEqual(len(appt.collected["objections"]), 1)

    def test_customer_facing_notes_never_carry_internal_data(self):
        """P4-18: no internal AI scores or private staff notes in customer-facing text.
        `Appointment.notes` reaches the confirmation SMS/email and the Calendar description."""
        appt = self._book()
        appt.refresh_from_db()
        lowered = appt.notes.lower()
        for forbidden in ("confidence", "ai_score", "objection", "commission",
                          "interpretation", "brief"):
            self.assertNotIn(forbidden, lowered,
                             f"customer-facing notes must not contain {forbidden!r}")
        self.assertIn("view 3 units", appt.notes)

    def test_booking_generates_the_preparation_brief(self):
        appt = self._book()
        brief = AppointmentBrief.objects.get(appointment=appt)
        self.assertEqual(brief.content["identity"]["phone"], self.lead.phone)
        self.assertIn("Queens", brief.content["original_enquiry"])
        self.assertEqual(len(brief.content["objections"]), 1)

    def test_the_brief_lists_only_confirmed_requirements(self):
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="location.target",
                          value="Astoria", category=FactCategory.LOCATION,
                          source_call=self.call, evidence_text="maybe Astoria",
                          confidence=0.5)
        appt = self._book()
        brief = AppointmentBrief.objects.get(appointment=appt)
        labels = [r["label"] for r in brief.content["confirmed_requirements"]]
        self.assertIn("budget up to", labels)
        self.assertNotIn("area", labels, "an unconfirmed guess is not a requirement")

    def test_a_test_booking_gets_no_brief(self):
        appt = booking.book_for_lead(
            lead=self.lead, start=timezone.now() + timedelta(days=4),
            event_type="buyer_consultation", tz="America/New_York", is_test=True)
        self.assertFalse(AppointmentBrief.objects.filter(appointment=appt).exists())

    def test_the_brief_links_the_call_transcript_and_recording(self):
        self.call.transcript = "agent: hi"
        self.call.recording_status = "verified"
        self.call.save(update_fields=["transcript", "recording_status"])
        appt = self._book()
        links = AppointmentBrief.objects.get(appointment=appt).content["links"]
        self.assertEqual(links["call_id"], self.call.id)
        self.assertTrue(links["transcript_available"])
        self.assertTrue(links["recording_available"])

    def test_rebuilding_bumps_the_version(self):
        appt = self._book()
        first = AppointmentBrief.objects.get(appointment=appt).version
        briefs.build_brief(appt)
        self.assertEqual(AppointmentBrief.objects.get(appointment=appt).version, first + 1)

    def test_a_corrected_fact_refreshes_an_upcoming_brief(self):
        """P4-19: refresh when appointment-relevant information changes."""
        with self.captureOnCommitCallbacks(execute=True):
            appt = self._book()
        before = AppointmentBrief.objects.get(appointment=appt).version

        with self.captureOnCommitCallbacks(execute=True):
            facts.correct_fact(lead=self.lead, fact_key="budget.max", value="900k",
                               evidence_text="actually nine hundred",
                               category=FactCategory.BUDGET)

        brief = AppointmentBrief.objects.get(appointment=appt)
        self.assertGreater(brief.version, before)
        self.assertEqual(brief.content["budget"], "900k")

    def test_a_past_appointments_brief_is_not_rewritten(self):
        """Rebuilding a finished meeting's brief would rewrite the record of what the rep
        actually walked in with."""
        past = make_appointment(self.tenant, self.lead, status="booked",
                                start_time=timezone.now() - timedelta(days=2))
        briefs.build_brief(past)
        before = AppointmentBrief.objects.get(appointment=past).version

        with self.captureOnCommitCallbacks(execute=True):
            facts.correct_fact(lead=self.lead, fact_key="budget.max", value="900k",
                               evidence_text="nine hundred", category=FactCategory.BUDGET)

        self.assertEqual(AppointmentBrief.objects.get(appointment=past).version, before)


# ─────────────────────────── P4-20 booking policy ───────────────────────────

class RequiredQuestionPolicyTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("c-policy")
        self.lead = make_lead(self.tenant, 1)
        self.config = TenantConfig.objects.create(tenant=self.tenant)
        self.question = make_question(self.tenant, "budget", is_required=True,
                                      answer_type=AnswerType.CURRENCY)

    def _policy(self, value):
        self.config.required_question_policy = value
        self.config.save(update_fields=["required_question_policy"])

    def test_default_policy_books_with_missing_answers(self):
        may_book, missing, policy = booking.check_required_questions(self.lead)
        self.assertTrue(may_book)
        self.assertEqual(policy, "allow_missing")

    def test_require_answers_blocks_and_names_what_is_missing(self):
        self._policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        may_book, missing, _ = booking.check_required_questions(self.lead)
        self.assertFalse(may_book)
        self.assertEqual([m["key"] for m in missing], ["budget"])

    def test_an_authorised_override_still_books(self):
        """Never trap a caller who is ready to book over a field nobody can fill in."""
        self._policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        may_book, _, _ = booking.check_required_questions(self.lead, override=True)
        self.assertTrue(may_book)

    def test_override_can_be_switched_off(self):
        self._policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        self.config.allow_required_override = False
        self.config.save(update_fields=["allow_required_override"])
        may_book, _, _ = booking.check_required_questions(self.lead, override=True)
        self.assertFalse(may_book)

    def test_book_and_notify_books_but_reports_the_gap(self):
        self._policy(TenantConfig.RequiredQuestionPolicy.BOOK_AND_NOTIFY)
        may_book, missing, policy = booking.check_required_questions(self.lead)
        self.assertTrue(may_book)
        self.assertEqual(len(missing), 1)
        self.assertEqual(policy, "book_and_notify")

    def test_an_answered_required_question_clears_the_block(self):
        self._policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        call = make_call(self.tenant, self.lead)
        answer_service.record_answer(
            question=self.question, call_log=call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k", explicitly_confirmed=True)

        may_book, missing, _ = booking.check_required_questions(self.lead)
        self.assertTrue(may_book)
        self.assertEqual(missing, [])

    def test_the_check_fails_open_on_error(self):
        from unittest.mock import patch

        self._policy(TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS)
        with patch("intelligence.services.briefs.missing_required",
                   side_effect=RuntimeError("boom")):
            may_book, _, _ = booking.check_required_questions(self.lead)
        self.assertTrue(may_book, "a bug in question config must not stop bookings")

    def test_missing_required_appears_on_the_brief(self):
        appt = booking.book_for_lead(
            lead=self.lead, start=timezone.now() + timedelta(days=3),
            event_type="buyer_consultation", tz="America/New_York")
        brief = AppointmentBrief.objects.get(appointment=appt)
        self.assertEqual([m["key"] for m in brief.missing_required], ["budget"])
        self.assertIn("Collect the missing required details",
                      brief.content["recommended_next_step"])


# ─────────────────────────── P4-21 analytics ───────────────────────────

class AnalyticsTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("c-stats")
        self.question = make_question(self.tenant, "budget", answer_type=AnswerType.CURRENCY)

    def _answer(self, status=AnswerStatus.ANSWERED, *, disposition="", n=1, confirmed=True):
        for i in range(n):
            lead = make_lead(self.tenant, 1000 + i + hash(status) % 500)
            call = make_call(self.tenant, lead, disposition=disposition)
            from intelligence.models import CallQuestionAnswer

            CallQuestionAnswer.objects.create(
                tenant=self.tenant, call_log=call, lead=lead, question=self.question,
                question_version=1, answer_status=status, raw_answer="500k",
                explicitly_confirmed=confirmed)

    def test_rollup_counts_by_status(self):
        self._answer(AnswerStatus.ANSWERED, n=3)
        self._answer(AnswerStatus.REFUSED, n=2, confirmed=False)
        analytics.rollup_day(timezone.now().date())

        stat = QuestionStatDaily.objects.get(question=self.question)
        self.assertEqual(stat.answered, 3)
        self.assertEqual(stat.refused, 2)
        self.assertEqual(stat.asked, 5)

    def test_rollup_is_idempotent(self):
        self._answer(n=2)
        analytics.rollup_day(timezone.now().date())
        analytics.rollup_day(timezone.now().date())
        self.assertEqual(QuestionStatDaily.objects.filter(question=self.question).count(), 1)

    def test_skipped_answers_do_not_count_as_asked(self):
        self._answer(AnswerStatus.SKIPPED, n=3, confirmed=False)
        analytics.rollup_day(timezone.now().date())
        stat = QuestionStatDaily.objects.get(question=self.question)
        self.assertEqual(stat.asked, 0)
        self.assertEqual(stat.skipped, 3)

    def test_report_includes_todays_answers_before_the_rollup_runs(self):
        self._answer(n=4)
        rows = analytics.report(self.tenant, days=7)["rows"]
        self.assertEqual(rows[0]["asked"], 4)

    def test_small_samples_are_flagged_as_insufficient(self):
        self._answer(n=3)
        row = analytics.report(self.tenant, days=7)["rows"][0]
        self.assertFalse(row["sufficient_sample"])

    def test_no_recommendations_without_enough_data(self):
        self._answer(AnswerStatus.REFUSED, n=5, confirmed=False)
        self.assertEqual(analytics.report(self.tenant, days=7)["recommendations"], [])

    def test_a_high_refusal_rate_suggests_making_it_optional(self):
        self._answer(AnswerStatus.ANSWERED, n=15)
        self._answer(AnswerStatus.REFUSED, n=10, confirmed=False)
        report = analytics.report(self.tenant, days=7)
        kinds = [r["kind"] for r in report["recommendations"]]
        self.assertIn("make_optional", kinds)

    def test_recommendations_carry_their_evidence(self):
        self._answer(AnswerStatus.ANSWERED, n=15)
        self._answer(AnswerStatus.REFUSED, n=10, confirmed=False)
        rec = analytics.report(self.tenant, days=7)["recommendations"][0]
        self.assertIn("evidence", rec)
        self.assertIn("advice", rec)
        self.assertGreaterEqual(rec["sample"], analytics.MIN_SAMPLE)

    def test_recommendations_never_change_the_question(self):
        """P4-21: never change production questions automatically without approval."""
        self._answer(AnswerStatus.REFUSED, n=30, confirmed=False)
        before = (self.question.is_required, self.question.is_active,
                  self.question.question_text, self.question.version)
        analytics.report(self.tenant, days=7)
        self.question.refresh_from_db()
        self.assertEqual(
            (self.question.is_required, self.question.is_active,
             self.question.question_text, self.question.version), before)


# ─────────────────────────── API ───────────────────────────

class TrancheCApiTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("c-api")
        self.client_api, self.user = admin_client(self.tenant)
        self.lead = make_lead(self.tenant, 1, message="3-bed in Queens")
        self.call = make_call(self.tenant, self.lead, disposition="booked_appointment")
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="budget.max",
                          value="700k", category=FactCategory.BUDGET, source_call=self.call,
                          evidence_text="seven hundred k", confidence=0.95,
                          explicitly_confirmed=True)
        self.appt = make_appointment(self.tenant, self.lead, status="booked")

    def test_call_note_is_built_on_demand(self):
        resp = self.client_api.get(f"/api/calls/{self.call.id}/note")
        self.assertEqual(resp.status_code, 200)
        note = resp.json()["note"]
        self.assertEqual(len(note["structured"]["confirmed"]), 1)
        self.assertIn("Confirmed with the caller", note["crm_note"])

    def test_appointment_brief_is_built_on_demand(self):
        resp = self.client_api.get(f"/api/appointments/{self.appt.id}/brief")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Queens", resp.json()["brief"]["content"]["original_enquiry"])

    def test_regenerating_a_brief_bumps_the_version_and_audits(self):
        from tenants.models import AuditLog

        self.client_api.get(f"/api/appointments/{self.appt.id}/brief")
        resp = self.client_api.post(f"/api/appointments/{self.appt.id}/brief", {},
                                    format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(resp.json()["brief"]["version"], 1)
        self.assertTrue(AuditLog.objects.filter(
            action="appointment.brief_regenerated").exists())

    def test_a_non_admin_can_read_but_not_regenerate(self):
        member = make_user("c-member")
        TenantMembership.objects.create(tenant=self.tenant, user=member,
                                        role=TenantMembership.Role.MEMBER)
        client = auth_client(member)
        self.assertEqual(
            client.get(f"/api/appointments/{self.appt.id}/brief").status_code, 200)
        self.assertEqual(
            client.post(f"/api/appointments/{self.appt.id}/brief", {},
                        format="json").status_code, 403)

    def test_question_metrics(self):
        question = make_question(self.tenant, "budget_q")
        from intelligence.models import CallQuestionAnswer

        CallQuestionAnswer.objects.create(
            tenant=self.tenant, call_log=self.call, lead=self.lead, question=question,
            question_version=1, answer_status=AnswerStatus.ANSWERED, raw_answer="500k")

        body = self.client_api.get("/api/metrics/questions?days=7").json()
        self.assertEqual(body["rows"][0]["key"], "budget_q")
        self.assertEqual(body["totals"]["asked"], 1)

    def test_metrics_reject_an_unknown_question_set(self):
        resp = self.client_api.get("/api/metrics/questions?question_set=999999")
        self.assertEqual(resp.status_code, 400)


class TrancheCIsolationTests(TestCase):
    def setUp(self):
        self.t1, self.t2 = make_tenant("c-iso-1"), make_tenant("c-iso-2")
        self.client1, _ = admin_client(self.t1)
        self.victim_lead = make_lead(self.t2, 1, message="Other tenant's enquiry")
        self.victim_call = make_call(self.t2, self.victim_lead)
        self.victim_appt = make_appointment(self.t2, self.victim_lead, status="booked")

    def test_cannot_read_another_tenants_call_note(self):
        self.assertEqual(
            self.client1.get(f"/api/calls/{self.victim_call.id}/note").status_code, 404)

    def test_cannot_read_or_regenerate_another_tenants_brief(self):
        self.assertEqual(
            self.client1.get(f"/api/appointments/{self.victim_appt.id}/brief").status_code,
            404)
        self.assertEqual(
            self.client1.post(f"/api/appointments/{self.victim_appt.id}/brief", {},
                              format="json").status_code, 404)

    def test_metrics_are_scoped(self):
        question = make_question(self.t2, "theirs")
        from intelligence.models import CallQuestionAnswer

        CallQuestionAnswer.objects.create(
            tenant=self.t2, call_log=self.victim_call, lead=self.victim_lead,
            question=question, question_version=1,
            answer_status=AnswerStatus.ANSWERED, raw_answer="secret")

        body = self.client1.get("/api/metrics/questions").json()
        self.assertEqual(body["rows"], [])


class QuestionSetLinkTests(TestCase):
    """A booking made from a call that ran a question set records which set it was."""

    def test_set_is_linked_when_supplied(self):
        tenant = make_tenant("c-set")
        lead = make_lead(tenant, 1)
        call = make_call(tenant, lead)
        question = make_question(tenant, "budget")
        qs = QuestionSet.objects.create(tenant=tenant, name="Buyer", is_active=True)
        QuestionSetItem.objects.create(question_set=qs, question=question)

        appt = Appointment.objects.create(
            tenant=tenant, lead=lead, start_time=timezone.now() + timedelta(days=2),
            event_type="buyer_consultation", timezone="America/New_York")
        briefs.enrich_appointment(appt, call_log=call, question_set=qs)

        appt.refresh_from_db()
        self.assertEqual(appt.question_set_id, qs.id)
        self.assertEqual(appt.source_call_id, call.id)
