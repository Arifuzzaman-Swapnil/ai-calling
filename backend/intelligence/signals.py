"""
Automatic snapshot maintenance (roadmap P4-03, P4-04).

P4-03 says the first-interaction snapshot must exist for every lead; P4-04 says the
latest-interaction snapshot must update "after every call, message or appointment change".
Both are coverage requirements — they hold only if EVERY write path maintains them, and the
write paths are many: web intake, the Sheets importer, mid-call lead creation, the bulk
importer, the dashboard, three booking paths, two messaging paths.

Signals are the right tool precisely because of that. Calling the snapshot service from each
site would guarantee the next new path forgets, and "forgot to snapshot" is invisible — the
lead simply has no history and nobody notices until a rep needs it.

Everything here is best-effort and non-blocking: a snapshot failure must never roll back the
lead, appointment or message that triggered it. `capture_first_interaction` and
`refresh_latest` both swallow their own exceptions; the guards here are for the dispatch.
"""
import logging

from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

logger = logging.getLogger(__name__)


@receiver(post_save, sender="crm.Lead", dispatch_uid="intelligence_capture_first_interaction")
def capture_first_interaction_on_create(sender, instance, created, **kwargs):
    """Freeze the original enquiry the moment a lead exists (P4-03).

    `created` only: this must capture what the lead looked like AT INTAKE, so a later save
    (a correction, a status change) must not get a second chance to write it. The service is
    idempotent too, so a race between two intake paths still yields one snapshot.
    """
    if not created:
        return
    from intelligence.services import snapshots

    def _run():
        try:
            snapshots.capture_first_interaction(
                instance, tenant=getattr(instance, "tenant", None))
        except Exception:
            logger.exception("first-interaction capture failed for lead %s", instance.pk)

    # on_commit: an intake that rolls back must not leave a snapshot for a lead that
    # never existed.
    transaction.on_commit(_run)


@receiver(post_save, sender="crm.Appointment",
          dispatch_uid="intelligence_refresh_on_appointment")
@receiver(post_delete, sender="crm.Appointment",
          dispatch_uid="intelligence_refresh_on_appointment_delete")
def refresh_on_appointment_change(sender, instance, created=None, **kwargs):
    """P4-04: an appointment booked, rescheduled or cancelled changes "where things stand".

    Also emits the P4-02 appointment timeline events. Those event types existed in the enum
    from the start and were written by nothing — an unwritten enum value is not support.

    And rebuilds the appointment's own prep brief (P4-19). `refresh_briefs_on_intelligence_change`
    below already covers the data *behind* a brief — facts and answers — but nothing covered the
    appointment itself, so a reschedule left the rep holding a brief that still named the old time.
    """
    deleted = kwargs.get("signal") is not post_save
    _refresh(getattr(instance, "lead", None), channel="appointment")
    _appointment_event(instance, created=created, deleted=deleted)
    if not deleted:
        _refresh_brief(instance)


def _refresh_brief(appointment) -> None:
    """Queue a rebuild of this appointment's preparation brief (P4-19).

    Scoped exactly like `refresh_briefs_on_intelligence_change`: booked, not a test, and still
    upcoming. Rebuilding the brief for a meeting that already happened would rewrite the record
    of what the rep actually walked in with.

    Dispatched to a worker rather than built inline because this receiver fires on the live
    booking path — `build_brief` reads facts, answers, both snapshots and the call note, and the
    caller is waiting on a phone call. `post_delete` is excluded by the caller: there is nothing
    left to build a brief for.
    """
    from django.utils import timezone

    if getattr(appointment, "is_test", False):
        return
    if getattr(appointment, "status", "") != "booked":
        return
    start = getattr(appointment, "start_time", None)
    if start is None or start < timezone.now():
        return
    appointment_id = getattr(appointment, "pk", None)
    if not appointment_id:
        return

    def _run():
        try:
            from intelligence.tasks import refresh_appointment_brief_task

            refresh_appointment_brief_task.delay(appointment_id)
        except Exception:
            logger.exception("brief refresh dispatch failed for appointment %s", appointment_id)

    transaction.on_commit(_run)


def _appointment_event(appointment, *, created=None, deleted=False) -> None:
    """Record booked / rescheduled / cancelled on the lead's timeline (P4-02).

    Distinguishing the three from a `post_save` alone is imperfect — Django does not tell us
    which fields changed — so the status drives it: a cancelled row is a cancellation, a new
    row is a booking, and any other save on a booked row is treated as a reschedule.

    A DELETE is its own case, and getting it wrong was a live bug: `post_delete` shares this
    receiver and arrives with `created=None`, so a deleted booked appointment fell through to
    the reschedule branch — claiming on the lead's permanent timeline that a meeting had MOVED
    when it had in fact been erased. It then tried to FK the event at a row that no longer
    exists, which Django refuses ("save() prohibited to prevent data loss due to unsaved
    related object"), so the write was lost to the `_emit` handler and only ever appeared in
    the logs. A deletion is a cancellation, and it carries the id in the payload rather than
    the FK.
    """
    from intelligence.models import MemoryEventType

    lead = getattr(appointment, "lead", None)
    if lead is None or not getattr(lead, "pk", None):
        return
    if getattr(appointment, "is_test", False):
        return

    status = getattr(appointment, "status", "")
    if deleted:
        event_type = MemoryEventType.APPOINTMENT_CANCELLED
        summary = "Appointment removed"
    elif status == "cancelled":
        event_type = MemoryEventType.APPOINTMENT_CANCELLED
        summary = "Appointment cancelled"
    elif created:
        event_type = MemoryEventType.APPOINTMENT_BOOKED
        summary = f"Booked {appointment.get_event_type_display()}"
    elif status == "booked":
        event_type = MemoryEventType.APPOINTMENT_RESCHEDULED
        summary = f"Appointment moved — {appointment.get_event_type_display()}"
    else:
        return

    when = appointment.start_time.isoformat() if appointment.start_time else None
    payload = {"new": when, "event_type": appointment.event_type,
               "timezone": appointment.timezone}
    if deleted:
        # Captured here, synchronously: `post_delete` still carries the pk, but `_emit` writes
        # on commit — by which point Django has nulled it on the instance.
        payload["deleted_appointment_id"] = appointment.pk
    _emit(lead, event_type, summary,
          appointment=None if deleted else appointment, payload=payload)


def _emit(lead, event_type, summary, *, payload=None, appointment=None, call=None) -> None:
    """Write one timeline row on commit. Never raises — a timeline write must not roll back
    the thing it describes."""
    def _run():
        try:
            from intelligence.models import LeadMemoryEvent

            LeadMemoryEvent.objects.create(
                tenant=getattr(lead, "tenant", None), lead=lead, event_type=event_type,
                summary=(summary or "")[:300], payload=payload or {},
                appointment=appointment, call=call,
            )
        except Exception:
            logger.exception("timeline event %s failed for lead %s", event_type, lead.pk)

    transaction.on_commit(_run)


@receiver(post_save, sender="crm.Consent", dispatch_uid="intelligence_consent_event")
def consent_event(sender, instance, created, **kwargs):
    """P4-02 consent events. `crm.Consent` is already append-only, so every row is a change."""
    if not created:
        return
    from intelligence.models import MemoryEventType

    lead = getattr(instance, "lead", None)
    if lead is None:
        return
    _emit(lead, MemoryEventType.CONSENT_CHANGED,
          f"{instance.get_channel_display()} consent {instance.get_action_display().lower()}",
          payload={"channel": instance.channel, "action": instance.action,
                   "source": instance.source})


@receiver(post_save, sender="crm.Message", dispatch_uid="intelligence_refresh_on_message")
def refresh_on_message(sender, instance, created, **kwargs):
    """P4-04: an outbound SMS/email is an interaction too.

    `created` only — the status callbacks that follow (queued → sent → delivered) are
    delivery bookkeeping, not a new interaction, and refreshing on each would triple the
    work for no change in what the snapshot says.
    """
    if not created:
        return
    _refresh(getattr(instance, "lead", None),
             channel=getattr(instance, "channel", "") or "message")


def _refresh(lead, *, channel: str) -> None:
    if lead is None or not getattr(lead, "pk", None):
        return
    from intelligence.services import snapshots

    def _run():
        try:
            snapshots.refresh_latest(lead, channel=channel,
                                     tenant=getattr(lead, "tenant", None))
        except Exception:
            logger.exception("latest-interaction refresh failed for lead %s (%s)",
                             lead.pk, channel)

    transaction.on_commit(_run)


@receiver(post_save, sender="intelligence.LeadFact",
          dispatch_uid="intelligence_refresh_brief_on_fact")
@receiver(post_save, sender="intelligence.CallQuestionAnswer",
          dispatch_uid="intelligence_refresh_brief_on_answer")
def refresh_briefs_on_intelligence_change(sender, instance, **kwargs):
    """Rebuild upcoming briefs when the data behind them changes (P4-19).

    "Generate or refresh the brief when appointment-relevant information changes" is only
    true if EVERY path that changes a fact or an answer triggers it — a rep opening a brief
    built from a budget the caller corrected yesterday is worse than no brief, because it
    reads as authoritative.

    Scoped to UPCOMING appointments: rebuilding the brief for a meeting that already happened
    would rewrite the record of what the rep actually walked in with.
    """
    lead = getattr(instance, "lead", None)
    if lead is None or not getattr(lead, "pk", None):
        return

    def _run():
        try:
            from django.utils import timezone

            from crm.models import Appointment
            from intelligence.services.briefs import build_brief

            upcoming = Appointment.objects.filter(
                lead=lead, status="booked", is_test=False,
                start_time__gte=timezone.now(),
            ).select_related("lead", "source_call")[:5]
            for appointment in upcoming:
                build_brief(appointment)
        except Exception:
            logger.exception("brief refresh failed for lead %s", lead.pk)

    transaction.on_commit(_run)
