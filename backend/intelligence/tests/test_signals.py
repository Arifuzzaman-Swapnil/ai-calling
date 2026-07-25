"""
Phase 4, P4-03/P4-04 — automatic snapshot maintenance.

These exist because the requirements are about COVERAGE, not about a function working. Both
services were correct and fully unit-tested before this, and both were nonetheless inert in
production: nothing called `capture_first_interaction` at all, and `refresh_latest` ran only
on the post-call path, so a lead who booked by SMS had no current-state snapshot.

Every test body runs inside `captureOnCommitCallbacks(execute=True)`. The signals dispatch
via `transaction.on_commit` — deliberately, so an intake that rolls back never leaves a
snapshot behind — and `TestCase` wraps each test in a transaction it never commits, so
without this the callbacks would silently never run and these tests would assert nothing.
"""
from django.test import TestCase
from django.utils import timezone

from api.tests.factories import make_appointment, make_lead, make_tenant
from crm.models import Appointment, AppointmentStatus, Lead, Message
from intelligence.models import LeadFirstInteraction, LeadLatestInteraction


class CommitCaseMixin:
    def commit(self):
        """Shorthand for the on-commit capture block."""
        return self.captureOnCommitCallbacks(execute=True)


class FirstInteractionCaptureTests(CommitCaseMixin, TestCase):
    def setUp(self):
        self.tenant = make_tenant("sig-a")

    def test_creating_a_lead_captures_the_snapshot(self):
        with self.commit():
            lead = make_lead(self.tenant, 1, message="Looking for a 2-bed in Astoria",
                             service_interest="rental")
        snap = LeadFirstInteraction.objects.get(lead=lead)
        self.assertEqual(snap.original_message, "Looking for a 2-bed in Astoria")
        self.assertEqual(snap.original_service_interest, "rental")

    def test_capture_happens_however_the_lead_was_created(self):
        """Any path that creates a Lead is covered — that is the point of the signal."""
        with self.commit():
            lead = Lead.objects.create(tenant=self.tenant, phone="+15550009999",
                                       message="Direct ORM create")
        self.assertTrue(LeadFirstInteraction.objects.filter(lead=lead).exists())

    def test_a_later_save_does_not_overwrite_the_snapshot(self):
        with self.commit():
            lead = make_lead(self.tenant, 1, message="Original enquiry")
        with self.commit():
            lead.message = "Something else entirely"
            lead.save(update_fields=["message"])

        snap = LeadFirstInteraction.objects.get(lead=lead)
        self.assertEqual(snap.original_message, "Original enquiry")
        self.assertEqual(LeadFirstInteraction.objects.filter(lead=lead).count(), 1)

    def test_consent_is_snapshotted_as_it_stood_at_intake(self):
        with self.commit():
            lead = make_lead(self.tenant, 1)  # factory grants all three
        snap = LeadFirstInteraction.objects.get(lead=lead)
        self.assertTrue(snap.consent_snapshot["voice"])

        with self.commit():
            lead.voice_consent = False
            lead.save(update_fields=["voice_consent"])
        snap.refresh_from_db()
        self.assertTrue(snap.consent_snapshot["voice"],
                        "a later revocation must not rewrite what consent was at intake")

    def test_lead_creation_works_without_a_tenant(self):
        with self.commit():
            lead = Lead.objects.create(phone="+15550008888", message="tenant-less")
        self.assertTrue(LeadFirstInteraction.objects.filter(lead=lead).exists())


class LatestInteractionRefreshTests(CommitCaseMixin, TestCase):
    def setUp(self):
        self.tenant = make_tenant("sig-b")
        with self.captureOnCommitCallbacks(execute=True):
            self.lead = make_lead(self.tenant, 1)

    def test_booking_an_appointment_refreshes_the_snapshot(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.next_appointment_id, appt.id)

    def test_cancelling_an_appointment_refreshes_the_snapshot(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        self.assertEqual(
            LeadLatestInteraction.objects.get(lead=self.lead).next_appointment_id, appt.id)

        with self.commit():
            appt.status = AppointmentStatus.CANCELLED
            appt.save(update_fields=["status"])

        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertIsNone(snap.next_appointment_id,
                          "a cancelled appointment must stop being 'the next one'")

    def test_rescheduling_refreshes_the_snapshot(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        with self.commit():
            appt.start_time = timezone.now() + timezone.timedelta(days=9)
            appt.save(update_fields=["start_time"])

        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.next_appointment_id, appt.id)

    def test_sending_a_message_refreshes_the_snapshot(self):
        with self.commit():
            Message.objects.create(tenant=self.tenant, lead=self.lead,
                                   channel=Message.Channel.SMS,
                                   kind=Message.Kind.FOLLOWUP,
                                   destination=self.lead.phone, body="following up")
        snap = LeadLatestInteraction.objects.get(lead=self.lead)
        self.assertEqual(snap.latest_channel, "sms")

    def test_a_delivery_status_update_does_not_re_refresh(self):
        """Status callbacks are bookkeeping, not a new interaction."""
        with self.commit():
            msg = Message.objects.create(tenant=self.tenant, lead=self.lead,
                                         channel=Message.Channel.SMS,
                                         kind=Message.Kind.FOLLOWUP,
                                         destination=self.lead.phone, body="x")
        before = LeadLatestInteraction.objects.get(lead=self.lead).updated_at

        with self.commit():
            msg.status = "delivered"
            msg.save(update_fields=["status"])

        after = LeadLatestInteraction.objects.get(lead=self.lead).updated_at
        self.assertEqual(before, after)

    def test_snapshot_failure_never_breaks_the_write_that_triggered_it(self):
        from unittest.mock import patch

        with patch("intelligence.services.snapshots.refresh_latest",
                   side_effect=RuntimeError("boom")):
            with self.commit():
                appt = make_appointment(self.tenant, self.lead, status="booked")
        # The appointment must still exist — a snapshot problem is not worth a lost booking.
        self.assertTrue(Appointment.objects.filter(id=appt.id).exists())
