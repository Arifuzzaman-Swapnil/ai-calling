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
def refresh_on_appointment_change(sender, instance, **kwargs):
    """P4-04: an appointment booked, rescheduled or cancelled changes "where things stand"."""
    _refresh(getattr(instance, "lead", None), channel="appointment")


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
