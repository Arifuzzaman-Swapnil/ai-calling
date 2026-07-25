"""
Phase 4, P4-03/P4-04 — first- and latest-interaction snapshots, and the two destructive
overwrites they exist to stop.

The overwrite tests are the important ones. Both paths were shipping code that silently
destroyed lead history (audit cross-cutting defect 2), and both are the kind of regression
that reappears the moment someone "simplifies" the write path — so they are pinned here
rather than left to the service-level tests.
"""
from django.test import TestCase
from django.utils import timezone

from api.tests.factories import make_appointment, make_call, make_lead, make_tenant
from crm.services import booking
from intelligence.models import (
    FactStatus,
    ImmutableRecordError,
    LeadFact,
    LeadFirstInteraction,
    LeadLatestInteraction,
)
from intelligence.services import facts, snapshots


class FirstInteractionTests(TestCase):
    """P4-03: "Prevent later updates from deleting the original snapshot."."""

    def setUp(self):
        self.tenant = make_tenant("snap-a")
        self.lead = make_lead(
            self.tenant, 1, message="Looking for a 3-bed in Queens under 700k",
            service_interest="buying", lead_source="website_form",
            utm_campaign="spring-2026", target_locations="Queens",
        )

    def test_capture_freezes_the_original_enquiry(self):
        snap = snapshots.capture_first_interaction(self.lead)
        self.assertEqual(snap.original_message, "Looking for a 3-bed in Queens under 700k")
        self.assertEqual(snap.original_service_interest, "buying")
        self.assertEqual(snap.utm_campaign, "spring-2026")
        self.assertEqual(snap.consent_snapshot["voice"], True)

    def test_capture_is_idempotent(self):
        first = snapshots.capture_first_interaction(self.lead)
        second = snapshots.capture_first_interaction(self.lead)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(LeadFirstInteraction.objects.filter(lead=self.lead).count(), 1)

    def test_intake_fields_are_frozen_from_the_moment_the_row_exists(self):
        snap = snapshots.capture_first_interaction(self.lead)
        snap.original_message = "rewritten"
        with self.assertRaises(ImmutableRecordError):
            snap.save(update_fields=["original_message"])
        with self.assertRaises(ImmutableRecordError):
            snap.save()  # a full save would rewrite everything

    def test_first_contact_result_may_be_written_once_then_seals(self):
        snap = snapshots.capture_first_interaction(self.lead)
        call = make_call(self.tenant, self.lead)

        snapshots.seal_first_interaction(self.lead, result="booked_appointment", call=call)

        snap.refresh_from_db()
        self.assertEqual(snap.first_contact_result, "booked_appointment")
        self.assertEqual(snap.first_contact_call_id, call.id)
        self.assertIsNotNone(snap.sealed_at)

        # Sealed: nothing may change again, not even the first-contact fields.
        snap.first_contact_result = "no_answer"
        with self.assertRaises(ImmutableRecordError):
            snap.save(update_fields=["first_contact_result"])

    def test_sealing_twice_is_a_no_op(self):
        snapshots.capture_first_interaction(self.lead)
        snapshots.seal_first_interaction(self.lead, result="booked_appointment")
        snapshots.seal_first_interaction(self.lead, result="no_answer")
        snap = LeadFirstInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.first_contact_result, "booked_appointment")

    def test_the_snapshot_survives_a_later_qualification_correction(self):
        """The whole point: correcting a fact must not touch the original enquiry."""
        snapshots.capture_first_interaction(self.lead)
        facts.correct_fact(lead=self.lead, fact_key="location.target", value="Brooklyn",
                           evidence_text="actually Brooklyn now", category="location")
        snap = LeadFirstInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.location, "Queens")
        self.assertIn("Queens", snap.original_message)


class BookingOverwriteTests(TestCase):
    """Regression pin for audit defect 2a: `book_for_lead` used to do `lead.message = summary`."""

    def setUp(self):
        self.tenant = make_tenant("snap-b")
        self.lead = make_lead(self.tenant, 1,
                              message="Original enquiry: interested in a rental in Astoria")

    def _book(self, summary):
        start = timezone.now() + timezone.timedelta(days=3)
        return booking.book_for_lead(
            lead=self.lead, start=start, event_type="buyer_consultation",
            tz="America/New_York", summary=summary,
        )

    def test_booking_does_not_overwrite_the_original_enquiry(self):
        original = self.lead.message
        self._book("Caller wants to view 3 units on Saturday")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.message, original,
                         "the booking recap must never replace the lead's original enquiry")

    def test_the_recap_still_reaches_the_appointment(self):
        appt = self._book("Caller wants to view 3 units on Saturday")
        self.assertIn("view 3 units", appt.notes)

    def test_confirmed_contact_details_still_persist(self):
        start = timezone.now() + timezone.timedelta(days=4)
        booking.book_for_lead(
            lead=self.lead, start=start, event_type="buyer_consultation",
            tz="America/New_York", first_name="Dana", last_name="Reyes",
            email="dana@example.test", summary="wants Saturday",
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.first_name, "Dana")
        self.assertEqual(self.lead.email, "dana@example.test")
        self.assertEqual(self.lead.status, "booked")

    def test_appointment_notes_fall_back_to_the_enquiry_when_no_summary(self):
        appt = self._book("")
        self.assertIn("Astoria", appt.notes)


class UpdateLeadDetailsTests(TestCase):
    """Regression pin for audit defect 2b: `_update_lead_details` used to assign straight
    onto Lead columns, so a corrected budget destroyed the previous value."""

    def setUp(self):
        self.tenant = make_tenant("snap-c")
        self.lead = make_lead(self.tenant, 1)

    def _session(self):
        from voice.state import Session

        return Session(call_sid="test-sid", lead_id=self.lead.id, tenant_id=self.tenant.id,
                       provider="twilio")

    def test_details_are_written_as_facts_with_evidence(self):
        from voice import tools

        tools._update_lead_details(
            self._session(), timeline="3 months", target_locations="Queens",
            evidence="I'd like to move in about three months, ideally Queens",
        )
        stored = facts.fact_map(self.lead)
        self.assertIn("timeline", stored)
        self.assertIn("location.target", stored)
        self.assertIn("three months", stored["timeline"].evidence_text)
        self.assertFalse(stored["timeline"].explicitly_confirmed,
                         "a volunteered aside is not a confirmation")

    def test_confirmed_flag_marks_the_fact_confirmed(self):
        from voice import tools

        tools._update_lead_details(
            self._session(), timeline="3 months",
            evidence="so that's three months — correct?  yes",
            confirmed=True,
        )
        self.assertTrue(facts.fact_map(self.lead)["timeline"].explicitly_confirmed)

    def test_a_corrected_detail_preserves_the_previous_value(self):
        from voice import tools

        session = self._session()
        tools._update_lead_details(session, budget_max="500k", evidence="up to five hundred k")
        tools._update_lead_details(session, budget_max="650k", evidence="actually six fifty")

        chain = list(facts.history_for(self.lead, "budget.max"))
        self.assertEqual(len(chain), 2, "the old budget must still exist")
        self.assertEqual(chain[0].normalised_value, "650000")
        self.assertEqual(chain[0].status, FactStatus.ACTIVE)
        self.assertEqual(chain[1].normalised_value, "500000")
        self.assertEqual(chain[1].status, FactStatus.SUPERSEDED)

    def test_lead_columns_stay_in_step_as_a_derived_cache(self):
        from voice import tools

        tools._update_lead_details(
            self._session(), service_interest="rent", target_locations="Astoria",
            budget_max="650k", evidence="renting in Astoria, up to six fifty",
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.service_interest, "rental")
        self.assertEqual(self.lead.target_locations, "Astoria")
        self.assertEqual(self.lead.budget_max, 650000)

    def test_freeform_notes_append_rather_than_replace(self):
        from voice import tools

        session = self._session()
        tools._update_lead_details(session, notes="wants a garage", evidence="a garage please")
        tools._update_lead_details(session, notes="and a home office", evidence="home office too")
        self.lead.refresh_from_db()
        self.assertIn("garage", self.lead.qualification_notes)
        self.assertIn("home office", self.lead.qualification_notes)

    def test_contradicting_a_confirmed_value_routes_to_review_not_the_record(self):
        from voice import tools

        session = self._session()
        tools._update_lead_details(session, timeline="3 months",
                                   evidence="three months, that's right", confirmed=True)
        result = tools._update_lead_details(session, timeline="2 years",
                                            evidence="mumbled something about two years")

        self.assertIn("double-check", result.user_message)
        self.assertEqual(facts.fact_map(self.lead)["timeline"].normalised_value, "3 months")

    def test_unknown_lead_folds_details_into_the_call_summary(self):
        from voice import tools

        session = self._session()
        session.lead_id = None
        result = tools._update_lead_details(session, timeline="ASAP", evidence="as soon as I can")
        self.assertFalse(result.data.get("saved"))
        self.assertIn("ASAP", session.summary)


class LatestInteractionTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("snap-d")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, disposition="booked_appointment")

    def test_refresh_creates_and_populates_the_snapshot(self):
        facts.record_fact(lead=self.lead, fact_key="budget.max", value="700k",
                          category="budget", evidence_text="seven hundred k",
                          confidence=0.9, explicitly_confirmed=True)
        appt = make_appointment(self.tenant, self.lead, status="booked")

        snap = snapshots.refresh_latest(self.lead, call=self.call)

        self.assertIsNotNone(snap)
        self.assertEqual(snap.latest_call_id, self.call.id)
        self.assertEqual(snap.latest_outcome, "booked_appointment")
        self.assertEqual(snap.next_appointment_id, appt.id)
        keys = [r["fact_key"] for r in snap.confirmed_requirements]
        self.assertIn("budget.max", keys)

    def test_only_confirmed_facts_reach_confirmed_requirements(self):
        facts.record_fact(lead=self.lead, fact_key="budget.max", value="700k",
                          category="budget", evidence_text="maybe seven hundred",
                          confidence=0.5)
        snap = snapshots.refresh_latest(self.lead, call=self.call)
        self.assertEqual(snap.confirmed_requirements, [],
                         "an unconfirmed guess is not a requirement")

    def test_requirements_carry_a_citation_to_their_source_call(self):
        facts.record_fact(lead=self.lead, fact_key="timeline", value="2 months",
                          category="timeline", source_call=self.call,
                          evidence_text="two months", confidence=0.95,
                          explicitly_confirmed=True)
        snap = snapshots.refresh_latest(self.lead, call=self.call)
        row = next(r for r in snap.confirmed_requirements if r["fact_key"] == "timeline")
        self.assertEqual(row["call_id"], self.call.id)

    def test_current_objection_is_surfaced(self):
        facts.record_fact(lead=self.lead, fact_key="objection.price", value="too expensive",
                          category="objection", evidence_text="that's too expensive",
                          confidence=0.8)
        snap = snapshots.refresh_latest(self.lead, call=self.call)
        self.assertEqual(snap.current_objection, "too expensive")

    def test_refresh_is_idempotent(self):
        snapshots.refresh_latest(self.lead, call=self.call)
        snapshots.refresh_latest(self.lead, call=self.call)
        self.assertEqual(LeadLatestInteraction.objects.filter(lead=self.lead).count(), 1)

    def test_refresh_never_raises_on_a_broken_lead(self):
        self.assertIsNone(snapshots.refresh_latest(None))


class TenantScopingTests(TestCase):
    def test_snapshots_are_tenant_scoped_and_fail_closed(self):
        t1, t2 = make_tenant("snap-iso-a"), make_tenant("snap-iso-b")
        l1, l2 = make_lead(t1, 1), make_lead(t2, 2)
        for lead in (l1, l2):
            snapshots.capture_first_interaction(lead)
            snapshots.refresh_latest(lead)

        self.assertEqual(LeadFirstInteraction.objects.for_tenant(t1).count(), 1)
        self.assertEqual(LeadLatestInteraction.objects.for_tenant(t2).count(), 1)
        self.assertEqual(LeadFirstInteraction.objects.for_tenant(None).count(), 0)
        self.assertEqual(LeadFact.objects.for_tenant(None).count(), 0)
