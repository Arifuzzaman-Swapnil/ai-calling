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
from intelligence.models import (
    AppointmentBrief,
    LeadFirstInteraction,
    LeadLatestInteraction,
    LeadMemoryEvent,
    MemoryEventType,
)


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


class AppointmentBriefRefreshTests(CommitCaseMixin, TestCase):
    """P4-19 "generate or refresh the brief when appointment-relevant information changes".

    `refresh_briefs_on_intelligence_change` already covered facts and answers. Nothing covered
    the appointment ITSELF, so a reschedule left the rep opening a brief that still named the
    old time — the exact failure the requirement is about.

    Every test drives an `Appointment.save()` rather than calling `build_brief`, because the
    bug was never in `build_brief`: it was that nothing invoked it.
    """

    def setUp(self):
        self.tenant = make_tenant("sig-c")
        with self.commit():
            self.lead = make_lead(self.tenant, 1)

    def test_booking_builds_a_brief(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        self.assertTrue(AppointmentBrief.objects.filter(appointment=appt).exists())

    def test_rescheduling_rebuilds_the_brief_with_the_new_time(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        first = AppointmentBrief.objects.get(appointment=appt)

        moved_to = timezone.now() + timezone.timedelta(days=9)
        with self.commit():
            appt.start_time = moved_to
            appt.save(update_fields=["start_time"])

        brief = AppointmentBrief.objects.get(appointment=appt)
        self.assertGreater(brief.version, first.version, "a reschedule must rebuild the brief")
        self.assertEqual(brief.content["appointment"]["start_time"], moved_to.isoformat(),
                         "the rebuilt brief must carry the NEW time, not the old one")

    def test_a_past_appointment_is_never_rebuilt(self):
        """The brief is the record of what the rep walked in with. Rewriting it afterwards
        destroys that record, so only upcoming meetings are refreshed."""
        past = timezone.now() - timezone.timedelta(days=2)
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked", start_time=past)
        before = AppointmentBrief.objects.filter(appointment=appt).first()

        with self.commit():
            appt.notes = "rep added something after the meeting"
            appt.save(update_fields=["notes"])

        after = AppointmentBrief.objects.filter(appointment=appt).first()
        if before is None:
            self.assertIsNone(after)
        else:
            self.assertEqual(after.version, before.version)

    def test_cancelling_does_not_rebuild(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        before = AppointmentBrief.objects.get(appointment=appt).version

        with self.commit():
            appt.status = AppointmentStatus.CANCELLED
            appt.save(update_fields=["status"])

        self.assertEqual(AppointmentBrief.objects.get(appointment=appt).version, before,
                         "a cancelled meeting needs no prep")

    def test_test_appointments_are_skipped(self):
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked", is_test=True)
        self.assertFalse(AppointmentBrief.objects.filter(appointment=appt).exists())

    def test_deleting_an_appointment_does_not_dispatch_a_rebuild(self):
        """`post_delete` shares this receiver. There is nothing left to build a brief for, and
        the task would only spend a worker slot to find the row gone."""
        from unittest.mock import patch

        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")

        with patch("intelligence.tasks.refresh_appointment_brief_task.delay") as delay:
            with self.commit():
                appt.delete()
        delay.assert_not_called()

    def test_deleting_records_a_cancellation_not_a_reschedule(self):
        """Regression. `post_delete` shares this receiver and arrives with `created=None`, so a
        deleted booked appointment used to fall through to the reschedule branch — telling the
        lead's permanent timeline the meeting had MOVED when it had been erased. It then tried
        to FK the event at the deleted row, which Django refuses on commit, so the timeline row
        was lost entirely and the failure only ever showed up in the logs."""
        with self.commit():
            appt = make_appointment(self.tenant, self.lead, status="booked")
        appt_id = appt.id
        LeadMemoryEvent.objects.filter(lead=self.lead).delete()

        with self.commit():
            appt.delete()

        events = list(LeadMemoryEvent.objects.filter(lead=self.lead))
        self.assertEqual(len(events), 1, "the deletion must reach the timeline, not the logs")
        self.assertEqual(events[0].event_type, MemoryEventType.APPOINTMENT_CANCELLED)
        self.assertIsNone(events[0].appointment_id, "cannot point at a row that is gone")
        self.assertEqual(events[0].payload.get("deleted_appointment_id"), appt_id)

    def test_a_brief_failure_never_breaks_the_booking(self):
        from unittest.mock import patch

        with patch("intelligence.services.briefs.build_brief",
                   side_effect=RuntimeError("boom")):
            with self.commit():
                appt = make_appointment(self.tenant, self.lead, status="booked")
        self.assertTrue(Appointment.objects.filter(id=appt.id).exists())
