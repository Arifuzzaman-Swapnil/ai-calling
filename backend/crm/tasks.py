"""
Async tasks: outbound retry sequence + appointment reminders (spec §3.1, §10).

When CELERY_ENABLED=False these run eagerly (synchronously), so the scaffold works
with no Redis/worker. In prod, run a Celery worker + beat and schedule reminders
relative to appointment start times.
"""
import logging

from celery import shared_task

from crm.models import Appointment, Lead, Message
from crm.services.twilio_sms import send_sms
from crm.utils.consent import can_email, can_sms
from templates_sms.messages import render

logger = logging.getLogger(__name__)


# Marketing-adjacent kinds respect the lead-local quiet-hours window; appointment
# confirmations/reminders don't (the caller chose the appointment — a reminder 30 minutes
# before it must not be silenced because it falls outside the calling window).
_QUIET_HOURS_KINDS = frozenset({
    Message.Kind.POST_CALL, Message.Kind.FOLLOWUP, Message.Kind.NO_ANSWER,
    Message.Kind.CALLBACK_CONFIRM,
})

# A duplicate dispatch of the same logical message inside this window sends nothing —
# covers a double-fired save_call / redelivered task without a broker-level dedup story.
_SMS_DEDUP_WINDOW_MINUTES = 10


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def send_sms_task(lead_id: int, kind: str, ctx: dict, appointment_id: int | None = None):
    """Consent-gated, quota-gated, quiet-hours-aware, idempotent SMS send used by all
    messaging flows.

    Retry note (Phase 2, 2C): provider failures are swallowed inside send_sms (persisted as
    Message status=failed for the 2F reconciliation sweep) — autoretry_for only catches
    infrastructure errors (DB down, template crash) with exponential backoff + jitter. The
    window dedup below makes any redelivery/retry duplicate-safe."""
    from datetime import timedelta

    from django.utils import timezone as djtz

    lead = Lead.objects.filter(id=lead_id).first()
    if not lead:
        return
    allowed, reason = can_sms(lead, respect_quiet_hours=(kind in _QUIET_HOURS_KINDS))
    if not allowed:
        logger.info("SMS skipped for lead %s: %s", lead_id, reason)
        return

    # Idempotency (Part P1.12): same (lead, kind, appointment) recently sent → no-op.
    recent = Message.objects.filter(
        lead=lead, kind=kind, appointment_id=appointment_id,
        channel=Message.Channel.SMS,
        created_at__gte=djtz.now() - timedelta(minutes=_SMS_DEDUP_WINDOW_MINUTES),
    ).exclude(status="failed")
    if recent.exists():
        logger.info("SMS deduped for lead %s (kind=%s, appointment=%s)",
                    lead_id, kind, appointment_id)
        return

    from tenants import usage

    tenant = getattr(lead, "tenant", None)
    ok, quota_reason = usage.within_sms_quota(tenant)
    if not ok:
        logger.info("SMS blocked for lead %s (tenant %s): %s", lead_id,
                    getattr(tenant, "slug", None), quota_reason)
        return
    appointment = Appointment.objects.filter(id=appointment_id).first() if appointment_id else None
    body = render(kind, ctx)
    msg = send_sms(lead, kind=kind, body=body, appointment=appointment)
    # external_ref keyed on the Message row that was just persisted (Phase 3, P3-01): an
    # acks_late redelivery that gets past the window dedup above would otherwise meter a
    # second time. Dedupes the METERING of one message, not two genuine messages.
    usage.record(tenant, "sms", 1, external_ref=f"sms:{msg.id}" if msg else "")


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def send_email_task(lead_id: int, kind: str, ctx: dict, appointment_id: int | None = None):
    """Consent-gated, idempotent email send (confirmation / reminder / reschedule).

    Window dedup mirrors send_sms_task (Phase 2, 2C): with acks_late enabled, a worker crash
    redelivers this task — the same (lead, mapped kind, appointment) inside the window is a
    no-op instead of a duplicate email. Keyed on the kind send_email actually STORES (unknown
    email kinds map to CONFIRMATION in crm/services/email_send.py)."""
    from datetime import timedelta

    from django.utils import timezone as djtz

    from crm.emails import render as render_email
    from crm.services.email_send import send_email

    lead = Lead.objects.filter(id=lead_id).first()
    if not lead:
        return
    allowed, reason = can_email(lead)
    if not allowed:
        logger.info("Email skipped for lead %s: %s", lead_id, reason)
        return

    stored_kind = kind if kind in dict(Message.Kind.choices) else Message.Kind.CONFIRMATION
    recent = Message.objects.filter(
        lead=lead, kind=stored_kind, appointment_id=appointment_id,
        channel=Message.Channel.EMAIL,
        created_at__gte=djtz.now() - timedelta(minutes=_SMS_DEDUP_WINDOW_MINUTES),
    ).exclude(status="failed")
    if recent.exists():
        logger.info("Email deduped for lead %s (kind=%s, appointment=%s)",
                    lead_id, kind, appointment_id)
        return

    appointment = Appointment.objects.filter(id=appointment_id).first() if appointment_id else None
    subject, body = render_email(kind, ctx)
    msg = send_email(lead, kind=kind, subject=subject, body=body, appointment=appointment)
    from tenants import usage

    usage.record(getattr(lead, "tenant", None), "email", 1,
                 external_ref=f"email:{msg.id}" if msg else "")


@shared_task
def notify_booking_task(appointment_id: int, *, kind="confirmation", email_kind=None):
    """
    Fire the SMS + email for a booking event (confirmation / reschedule / cancel), and push
    the Google Calendar event first if connected. Runs entirely in a worker — the caller
    (voice tool handler on the live-call thread, or an HTTP request thread) never blocks on
    Google/Twilio/SMTP network calls. Takes an id, not the ORM object, per Celery convention
    (task args must be serializable, and a worker may run in a different process).

    Also the single hook for Google Calendar two-way sync: if the tenant's Google account
    is connected, the booking is pushed as a Calendar event with a **Google Meet link**
    (create on first confirmation, patch on reschedule), and the link is included in the
    messages so both the lead and the user can join. The calendar push runs BEFORE the
    messages are rendered so meet_link reflects what was actually just created — the two
    steps must stay in this order within one task, not two independently-scheduled ones.
    """
    appointment = Appointment.objects.filter(id=appointment_id).select_related("lead").first()
    if not appointment:
        return
    lead = appointment.lead

    # ── Google Calendar push + Meet link (best-effort, never blocks messaging) ──
    # Creation goes through google_calendar.ensure_event (Phase 3, P3-01), which owns the
    # is_test / calendar_writes / account checks, the shared idempotency ledger and the
    # per-appointment row lock. The reschedule PATCH stays here: it is naturally idempotent
    # (same event id, new time) and has nothing to serialize.
    try:
        from crm.services import google_calendar

        if appointment.google_event_id and email_kind == "reschedule_confirm":
            from tenants import flags

            if not getattr(appointment, "is_test", False) and flags.is_enabled(
                    "calendar_writes", tenant=appointment.tenant):
                account = google_calendar.account_for_tenant(appointment.tenant)
                if account is not None:
                    google_calendar.patch_event_time(account, appointment)
        else:
            google_calendar.ensure_event(appointment)
    except Exception:
        logger.exception("Google Calendar push failed for appointment %s", appointment.id)

    # Format the time in the APPOINTMENT's timezone (not server UTC).
    when = ""
    if appointment.start_time:
        try:
            from zoneinfo import ZoneInfo

            local = appointment.start_time.astimezone(ZoneInfo(appointment.timezone or "America/New_York"))
        except Exception:
            local = appointment.start_time
        when = local.strftime("%A %b %d, %I:%M %p").replace(" 0", " ")

    ctx = {
        "first_name": lead.first_name,
        "event_type": appointment.get_event_type_display(),
        "when": when,
        "manage_url": appointment.manage_url,
        "reschedule_url": appointment.manage_url,
        "meet_link": appointment.meet_link or "",
    }
    # SMS uses Message.Kind values; email may use the same or a special key.
    sms_kind = kind if kind in dict(Message.Kind.choices) else Message.Kind.CONFIRMATION
    send_sms_task.delay(lead.id, sms_kind, ctx, appointment.id)
    send_email_task.delay(lead.id, email_kind or kind, ctx, appointment.id)


def notify_booking(appointment, *, kind="confirmation", email_kind=None):
    """Dispatch notify_booking_task to a worker once the current transaction commits (fires
    immediately if no transaction is open) — every existing call site (voice tools, REST
    booking/reschedule views) keeps working unchanged; only the sync-vs-async dispatch
    point moves here.

    Test-writer note: Django's TestCase wraps each test in a transaction that's rolled back,
    never committed — on_commit() callbacks registered inside one never fire. A test that
    needs to assert on notify_booking_task's effects should use
    django.test.TestCase.captureOnCommitCallbacks (or call notify_booking_task directly)."""
    from django.db import transaction

    transaction.on_commit(
        lambda: notify_booking_task.delay(appointment.id, kind=kind, email_kind=email_kind)
    )


@shared_task
def sync_sheets_task():
    """Periodic Google Sheet import — the SINGLE owner of sheet sync when Celery runs
    (ADR-002). Locked (Phase 2, 2C): a sync outliving the 300s beat cadence, or duplicate
    workers, would otherwise overlap and double-import (and auto-dial) new rows."""
    from crm.services.sheets_sync import sync_all
    from utils.locks import distributed_lock

    with distributed_lock("scheduler:sheets", ttl=240) as acquired:
        if not acquired:
            logger.info("sync_sheets_task: previous sync still running — skipped")
            return "skipped_locked"
        return sync_all()


@shared_task
def prune_idempotency_task():
    """Beat-scheduled hourly: bound the IdempotencyRecord ledger via expires_at (Phase 2, 2E;
    cadence raised in Phase 3 when usage:record joined the ledger)."""
    from crm.services.idempotency import prune_expired

    return prune_expired()


@shared_task
def beat_heartbeat_task():
    """Liveness marker for Celery Beat (Phase 3, P3-04).

    Beat has no inspect API — `inspect().ping()` reports WORKERS, not the scheduler — so the
    only honest proof Beat is running is a periodic task that actually fired. Written to the
    SHARED cache alias so the web process can read it; on a LocMem-only deployment the health
    probe correctly reports `unknown` rather than a false negative.
    """
    from django.core.cache import caches
    from django.utils import timezone as djtz2

    from api.health_probes import BEAT_HEARTBEAT_KEY

    caches["shared"].set(BEAT_HEARTBEAT_KEY, djtz2.now().isoformat(), 900)
    return "ok"


@shared_task
def reconcile_task():
    """Beat-scheduled reconciliation pass (Phase 2, 2F): stale holds, stuck recordings/
    messages, missing storage objects, calendar backfill, missing usage, abandoned
    idempotency leases. Locked so overlapping passes skip."""
    from crm.services.reconciliation import reconcile_all
    from utils.locks import distributed_lock

    with distributed_lock("scheduler:reconcile", ttl=600) as acquired:
        if not acquired:
            return "skipped_locked"
        return reconcile_all()


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def analyze_call_task(call_log_id: int):
    """Post-call quality evaluation (Part P2.5) — deterministic rules + optional LLM
    layer, persisted as a CallAnalysis row. Dispatched by voice/postcall.save_call.
    Idempotent (CallAnalysis.update_or_create), so backoff-retry on transient failure
    is duplicate-safe."""
    from crm.services.call_evaluator import analyze_call

    analyze_call(call_log_id)


@shared_task
def run_scheduler_tick_task():
    """Beat-scheduled entry point for the existing DB-driven scheduler (stale-call sweep,
    due retries, 30-min reminders) — see crm.services.scheduler.run_pending, unchanged.
    In production this is the durable alternative to the thread embedded in the relay
    process (SCHEDULER_ENABLED=False there disables the thread so this doesn't double-run
    the same tick); a worker restart doesn't lose a tick the way a killed thread would."""
    from crm.services import scheduler

    return scheduler.run_pending()


# No-answer retry backoff (spec §3.1): attempt 2 → +12m, attempt 3 → +24h.
_RETRY_BACKOFF_SECONDS = {2: 12 * 60, 3: 24 * 60 * 60}


def schedule_retry(lead_id: int, attempt: int):
    """Schedule the next no-answer retry via the durable `next_retry_at` sweep (Phase 2, 2C).

    Previously this enqueued a Celery ETA task with a countdown of up to 24h — longer than
    Redis's visibility timeout, so the still-waiting task could be REDELIVERED to another
    worker and the same lead dialed twice (finding #3). Writing next_retry_at instead makes
    the scheduler sweep (crm/services/scheduler._run_due_retries) the single retry owner: it
    claims each lead atomically before dialing, survives worker restarts, and re-checks
    DNC/consent at dial time. Past max attempts, fall back to the SMS/email follow-up exactly
    as the sweep's mark_no_answer path does."""
    from datetime import timedelta

    from django.utils import timezone as djtz

    lead = Lead.objects.filter(id=lead_id, is_dnc=False).first()
    if not lead:
        return
    if attempt > 3:
        # Exhausted voice attempts → switch to SMS follow-up (was retry_call_task's branch).
        send_sms_task.delay(lead_id, Message.Kind.NO_ANSWER, {"first_name": lead.first_name})
        return
    delay = _RETRY_BACKOFF_SECONDS.get(attempt, 12 * 60)
    Lead.objects.filter(id=lead_id).update(next_retry_at=djtz.now() + timedelta(seconds=delay))


@shared_task
def retry_call_task(lead_id: int, attempt: int):
    """
    Outbound retry sequence (spec §3.1): immediate → +12m → +24h → SMS/email.
    Enqueue the next step from the post-call handler on a no-answer disposition.
    """
    from crm.services.retell import trigger_outbound_call

    lead = Lead.objects.filter(id=lead_id).first()
    if not lead or lead.is_dnc:
        return
    if attempt > 3:
        # Exhausted voice attempts → switch to SMS follow-up.
        send_sms_task.delay(lead_id, Message.Kind.NO_ANSWER, {"first_name": lead.first_name})
        return
    trigger_outbound_call(lead, call_type="follow-up")
