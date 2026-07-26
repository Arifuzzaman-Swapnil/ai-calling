"""
Reconciliation sweeps (Phase 2, Workstream 2F): repair stuck/ambiguous state left behind by
lost provider callbacks, crashed workers, or unknown external outcomes — the "reconcile before
retry" half of the failure policy. Each job is idempotent, individually try/excepted, and runs
under one distributed lock via `reconcile_all` (beat task `crm.tasks.reconcile_task`).

Sweeps (per the Phase 2 spec's reconciliation-job list):
  - call status ......... owned by the existing stale-call sweep (crm/services/scheduler.py)
  - stale holds ......... expire_stale_holds (ACTIVE SlotHold past expires_at + grace)
  - recording storage ... fail_stuck_pending_recordings (lost carrier callbacks) +
                          verify_stored_objects (missing/orphan object check)
  - message status ...... fail_stuck_queued_messages (delivery callback never arrived)
  - calendar sync ....... backfill_calendar_events (create-only, NO messaging re-send)
  - pending usage ....... backfill_missing_usage (idempotent via external_ref)
  - stuck idempotency ... expire_abandoned_idempotency (crashed PROCESSING leases)
"""
import logging
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)

HOLD_GRACE_MINUTES = 2          # don't race a confirmation happening right now
RECORDING_STUCK_MINUTES = 30    # pending with no file for this long = lost callback
MESSAGE_STUCK_HOURS = 2         # queued with no delivery status = lost callback
IDEMPOTENCY_ABANDON_HOURS = 1   # PROCESSING past lease by this much = crashed holder
USAGE_BACKFILL_HOURS = 48
CALENDAR_BACKFILL_DAYS = 7
VERIFY_SAMPLE = 100


def expire_stale_holds(now=None) -> int:
    """ACTIVE SlotHolds past expiry+grace → EXPIRED. Doesn't touch availability (holds never
    blocked other leads' slots) — it closes the 'stale holds' visibility/hygiene gap."""
    from crm.models import SlotHold, SlotHoldStatus

    now = now or timezone.now()
    cutoff = now - timedelta(minutes=HOLD_GRACE_MINUTES)
    return SlotHold.objects.filter(status=SlotHoldStatus.ACTIVE,
                                   expires_at__lt=cutoff).update(status=SlotHoldStatus.EXPIRED)


def fail_stuck_pending_recordings(now=None) -> int:
    """recording_status='pending' with no file long past the call → the carrier callback was
    lost. Mark failed so the UI stops showing an eternal spinner and ops can see the gap."""
    from crm.models import CallLog

    now = now or timezone.now()
    cutoff = now - timedelta(minutes=RECORDING_STUCK_MINUTES)
    return (CallLog.objects.filter(recording_status="pending", created_at__lt=cutoff)
            .filter(recording_file="")
            # Phase 3, P3-07: name the cause, so the UI can say "the provider never sent the
            # callback" rather than a bare "failed".
            .update(recording_status="failed", recording_error="callback_lost"))


def verify_stored_objects(now=None, sample: int = VERIFY_SAMPLE) -> int:
    """Missing-object check: a CallLog says stored/verified/ready but the storage object is
    gone (disk loss, partial restore, manual deletion) → mark failed + log. Bounded sample per
    pass to keep the sweep cheap."""
    from crm.models import CallLog

    flagged = 0
    qs = (CallLog.objects.filter(recording_status__in=["stored", "verified", "ready"])
          .exclude(recording_file="")
          .order_by("-id")[:sample])
    for call_log in qs:
        try:
            exists = call_log.recording_file.storage.exists(call_log.recording_file.name)
        except Exception:
            logger.exception("verify_stored_objects: storage check failed for CallLog %s",
                             call_log.pk)
            continue  # storage outage ≠ missing object — don't flag during an outage
        if not exists:
            logger.error("verify_stored_objects: object MISSING for CallLog %s (%s)",
                         call_log.pk, call_log.recording_file.name)
            call_log.recording_status = "failed"
            call_log.recording_error = "object_missing"
            # Drop the dangling reference too (Phase 3 remediation S17). The object is gone
            # from storage, so leaving the name attached kept `has_recording` true — the UI
            # offered a player that 404s, and the retry endpoint refused with "already
            # stored". The source URL stays on the row, so a retry can re-fetch. Not
            # `.delete()`: there is nothing there to delete, and calling it would only risk
            # an exception during a sweep.
            call_log.recording_file = None
            call_log.save(update_fields=["recording_status", "recording_error",
                                         "recording_file"])
            flagged += 1
    return flagged


def fail_stuck_queued_messages(now=None) -> int:
    """Message rows stuck 'queued' (send path crashed before updating, or the provider
    delivery callback never arrived) → 'failed' so the 2F failure surface sees them."""
    from crm.models import Message

    now = now or timezone.now()
    cutoff = now - timedelta(hours=MESSAGE_STUCK_HOURS)
    return Message.objects.filter(status="queued", created_at__lt=cutoff).update(status="failed")


def backfill_calendar_events(now=None) -> int:
    """Booked, non-test appointments whose Google Calendar push failed (google_event_id empty
    but the tenant HAS a connected account) → create the event now. CREATE-ONLY; deliberately
    does NOT re-send confirmation SMS/email (their windows have long passed — resending would
    duplicate).

    Phase 3, P3-01: delegates to google_calendar.ensure_event, which owns the row lock, the
    idempotency ledger AND the `calendar_writes` kill switch. This path previously ignored
    that flag entirely, so an operator's emergency calendar stop was defeated on the next
    reconcile pass."""
    from crm.models import Appointment
    from crm.services import google_calendar

    now = now or timezone.now()
    cutoff = now - timedelta(days=CALENDAR_BACKFILL_DAYS)
    created = 0
    qs = (Appointment.objects.filter(status="booked", is_test=False, google_event_id="",
                                     created_at__gte=cutoff, start_time__gt=now)
          .select_related("tenant", "lead"))
    for appt in qs:
        try:
            if google_calendar.ensure_event(appt)["created"]:
                created += 1
        except Exception:
            logger.exception("calendar backfill failed for appointment %s", appt.id)
    return created


def backfill_missing_usage(now=None) -> int:
    """Ended calls with duration but no call_minutes usage row (usage.record failed or the
    process died between save_call steps) → re-record. Idempotent via external_ref, so calls
    that DO have their row are no-ops."""
    from tenants import usage
    from tenants.models import UsageRecord

    from crm.models import CallLog

    now = now or timezone.now()
    cutoff = now - timedelta(hours=USAGE_BACKFILL_HOURS)
    recorded = 0
    qs = (CallLog.objects.filter(ended_at__gte=cutoff, duration_seconds__gt=0,
                                 tenant__isnull=False)
          .exclude(usage__kind=UsageRecord.Kind.CALL_MINUTES))
    for call_log in qs.select_related("tenant"):
        usage.record(call_log.tenant, "call_minutes",
                     round((call_log.duration_seconds or 0) / 60.0, 2), call_log=call_log,
                     external_ref=f"call_minutes:{call_log.id}")
        recorded += 1
    if recorded:
        logger.info("usage backfill: recorded %d missing call_minutes row(s)", recorded)
    return recorded


def expire_abandoned_idempotency(now=None) -> int:
    """PROCESSING leases dead for over an hour (holder crashed mid-operation, outcome unknown)
    → EXPIRED, which acquire() treats as re-enterable. This is the automated half of
    stuck-idempotency repair; `manage.py repair_stuck_holds` is the authorized manual half."""
    from crm.models import IdempotencyRecord, IdempotencyStatus

    now = now or timezone.now()
    cutoff = now - timedelta(hours=IDEMPOTENCY_ABANDON_HOURS)
    return IdempotencyRecord.objects.filter(
        status=IdempotencyStatus.PROCESSING, locked_until__lt=cutoff,
    ).update(status=IdempotencyStatus.EXPIRED, updated_at=now)


def reconcile_all(now=None) -> dict:
    """One reconciliation pass — every job isolated, never raises. Called by
    crm.tasks.reconcile_task under the 'scheduler:reconcile' distributed lock."""
    now = now or timezone.now()
    results = {}
    for name, job in (
        ("stale_holds", expire_stale_holds),
        ("stuck_recordings", fail_stuck_pending_recordings),
        ("missing_objects", verify_stored_objects),
        ("stuck_messages", fail_stuck_queued_messages),
        ("calendar_backfill", backfill_calendar_events),
        ("usage_backfill", backfill_missing_usage),
        ("abandoned_idempotency", expire_abandoned_idempotency),
    ):
        try:
            results[name] = job(now)
        except Exception:
            logger.exception("reconciliation job %s failed", name)
            results[name] = "error"
    return results
