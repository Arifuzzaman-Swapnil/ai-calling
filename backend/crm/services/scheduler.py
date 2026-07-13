"""
Lightweight DB-driven scheduler (no Celery/Redis required).

Runs every ~60s (a daemon thread inside the relay server, and/or the standalone
`manage.py run_scheduler`). Each pass executes four idempotent jobs, each isolated
in its own try/except so one failure never blocks the others:

  1. stale-call sweep — a dialed call whose relay session never opened (nobody picked up)
     is still `ongoing` with no transcript after STALE_CALL_MINUTES → mark it and the lead
     "no_answer" ("Didn't pick up") and schedule an auto-retry.
  2. due retries — leads whose `next_retry_at` has passed get re-dialed (max RETRY_MAX
     retries, RETRY_DELAY between attempts), consent/DNC re-checked by the dialer.
  3. 30-minute reminders — booked, non-test appointments starting within 30 minutes get
     an email (+ SMS best-effort). A Message(kind=REMINDER_30M) row is the idempotency
     guard so a reminder is sent exactly once.
  4. sheet auto-sync — every SHEETS_EVERY_TICKS pass, poll enabled Google Sheets for new
     rows (new rows become leads; `auto_call` dials them).
"""
import logging
import threading
import time
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)

STALE_CALL_MINUTES = 3      # dial happened, relay never connected → treat as no-answer
RETRY_DELAY = timedelta(hours=2)
RETRY_MAX = 2               # retries AFTER the first attempt (so 3 dials max)
REMINDER_WINDOW_MIN = 30
SHEETS_EVERY_TICKS = 5      # ~ every 5 minutes at a 60s tick

# Calendar reconciliation (durability): a booking's initial Google Calendar push is best-effort and
# never retried, so a transient API/auth blip leaves the appointment with no event/Meet link. This
# sweep repairs those, bounded so it can't hammer the API or scan the whole table.
RECONCILE_EVERY_TICKS = 5   # ~ every 5 minutes
RECONCILE_WINDOW_DAYS = 30  # only UPCOMING appointments within this horizon
RECONCILE_MIN_AGE_MIN = 10  # let the live booking flow finish before we retry its push
RECONCILE_CAP = 20          # max Google inserts per pass

_tick_count = 0


# ─────────────────────────── jobs ───────────────────────────

def mark_no_answer(call, now=None):
    """Mark one never-answered call + its lead 'didn't pick up' and schedule the auto-retry.
    Shared by the stale-call sweep and the Telnyx hangup webhook."""
    from crm.models import Disposition

    now = now or timezone.now()
    call.status = "no_answer"
    call.disposition = Disposition.NO_ANSWER
    call.ended_at = now
    call.save(update_fields=["status", "disposition", "ended_at"])

    lead = call.lead
    if lead and not lead.is_dnc and lead.status != "booked":
        lead.status = "no_answer"
        lead.disposition = Disposition.NO_ANSWER
        # call_attempts was incremented at dial time: 1 = first try. Retry while
        # we have used fewer than 1 + RETRY_MAX attempts.
        if (lead.call_attempts or 1) <= RETRY_MAX:
            lead.next_retry_at = now + RETRY_DELAY
            lead.next_action = f"auto-retry at {(now + RETRY_DELAY):%H:%M} (didn't pick up)"
        else:
            lead.next_retry_at = None
            lead.next_action = "max call attempts reached — follow up by SMS/email"
            _no_answer_followup(lead)
        lead.save(update_fields=["status", "disposition", "next_retry_at",
                                 "next_action", "updated_at"])


def _sweep_stale_calls(now):
    """Detect never-answered dials and mark lead + call 'didn't pick up' with a retry."""
    from crm.models import CallLog

    cutoff = now - timedelta(minutes=STALE_CALL_MINUTES)
    stale = CallLog.objects.filter(status="ongoing", transcript="", created_at__lt=cutoff)
    handled = 0
    for call in stale.select_related("lead"):
        mark_no_answer(call, now)
        handled += 1
    if handled:
        logger.info("scheduler: marked %d stale call(s) as no-answer", handled)
    return handled


def _no_answer_followup(lead):
    """Exhausted retries → best-effort SMS + email follow-up."""
    try:
        from crm.models import Message
        from crm.tasks import send_email_task, send_sms_task

        ctx = {"first_name": lead.first_name}
        send_sms_task(lead.id, Message.Kind.NO_ANSWER, ctx)
        send_email_task(lead.id, "no_answer", ctx)
    except Exception:
        logger.exception("no-answer follow-up failed for lead %s", lead.id)


def _run_due_retries(now):
    """Re-dial leads whose retry window has arrived."""
    from django.db import transaction
    from crm.models import Lead
    from crm.services.retell import trigger_outbound_call

    dialed = 0
    # Process one at a time to keep transactions very short and prevent deadlocks
    # between multiple scheduler workers grabbing the same slice.
    while True:
        with transaction.atomic():
            lead = Lead.objects.filter(
                next_retry_at__lte=now, is_dnc=False, voice_consent=True, is_deleted=False
            ).select_for_update(skip_locked=True).first()
            
            if not lead or dialed >= 10:  # safety cap per tick
                break
                
            lead.next_retry_at = None
            lead.save(update_fields=["next_retry_at", "updated_at"])
            
        # Execute dial outside the DB transaction to avoid blocking other workers
        # during the API request.
        try:
            result = trigger_outbound_call(lead, call_type="follow-up")
            logger.info("scheduler: retry dial lead %s → %s", lead.id, result.get("reason"))
            
            # If the call was blocked by the calling window, don't drop the lead.
            # Requeue it for the next valid morning.
            if not result.get("started") and "outside calling window" in (result.get("reason") or ""):
                from crm.utils.hours import get_next_morning
                lead.next_retry_at = get_next_morning(lead, now)
                lead.next_action = f"auto-retry at {lead.next_retry_at:%b %d, %H:%M} (was outside window)"
                lead.save(update_fields=["next_retry_at", "next_action", "updated_at"])
                logger.info("scheduler: rescheduled lead %s to next morning due to window", lead.id)
                
            dialed += 1
        except Exception:
            logger.exception("scheduler: retry dial failed for lead %s", lead.id)
            
    return dialed


def _send_30min_reminders(now):
    """Email (+SMS) reminder for appointments starting within REMINDER_WINDOW_MIN."""
    from crm.models import Appointment, Message
    from crm.tasks import send_email_task, send_sms_task

    window_end = now + timedelta(minutes=REMINDER_WINDOW_MIN)
    upcoming = Appointment.objects.filter(
        status="booked", is_test=False,
        start_time__gt=now, start_time__lte=window_end,
    ).exclude(lead__is_deleted=True).select_related("lead")  # no reminders for binned leads

    sent = 0
    for appt in upcoming:
        # Idempotency: one 30m reminder per appointment, ever.
        if Message.objects.filter(appointment=appt, kind=Message.Kind.REMINDER_30M).exists():
            continue
        from crm.utils.tzfmt import format_when
        when = format_when(appt.start_time, appt.timezone, getattr(appt.lead, "timezone", ""), with_date=False)
        ctx = {
            "first_name": appt.lead.first_name,
            "event_type": appt.get_event_type_display(),
            "when": when,
            "manage_url": appt.manage_url,
            "reschedule_url": appt.manage_url,
            "meet_link": appt.meet_link or "",
        }
        send_email_task(appt.lead_id, "reminder_30m", ctx, appt.id)
        send_sms_task(appt.lead_id, Message.Kind.REMINDER_30M, ctx, appt.id)
        sent += 1
    if sent:
        logger.info("scheduler: sent %d 30-minute reminder(s)", sent)
    return sent


def _send_24h_reminders(now):
    """Email (+SMS) reminder for appointments starting within 24 hours."""
    from crm.models import Appointment, Message
    from crm.tasks import send_email_task, send_sms_task

    window_end = now + timedelta(hours=24)
    upcoming = Appointment.objects.filter(
        status="booked", is_test=False,
        start_time__gt=now + timedelta(hours=23, minutes=30), start_time__lte=window_end,
    ).exclude(lead__is_deleted=True).select_related("lead")  # no reminders for binned leads

    sent = 0
    for appt in upcoming:
        # Idempotency: one 24h reminder per appointment, ever.
        if Message.objects.filter(appointment=appt, kind=Message.Kind.REMINDER_24H).exists():
            continue
        from crm.utils.tzfmt import format_when
        when = format_when(appt.start_time, appt.timezone, getattr(appt.lead, "timezone", ""))
        ctx = {
            "first_name": appt.lead.first_name,
            "event_type": appt.get_event_type_display(),
            "when": when,
            "manage_url": appt.manage_url,
            "reschedule_url": appt.manage_url,
            "meet_link": appt.meet_link or "",
        }
        # In a real app we might have a separate email template, but for now we reuse.
        send_email_task(appt.lead_id, "reminder_30m", ctx, appt.id)
        send_sms_task(appt.lead_id, Message.Kind.REMINDER_24H, ctx, appt.id)
        sent += 1
    if sent:
        logger.info("scheduler: sent %d 24-hour reminder(s)", sent)
    return sent



def _sync_sheets():
    """Poll enabled Google Sheets for new lead rows."""
    from crm.services.sheets_sync import sync_all

    totals = sync_all()
    if totals.get("created"):
        logger.info("scheduler: sheet sync %s", totals)
    return totals


def _reconcile_calendar(now):
    """Durability sweep: create the Google Calendar event + Meet link for any UPCOMING booked
    appointment whose initial best-effort push failed (google_event_id still empty). Skips tenants
    with no Google account connected; bounded to the near future, past a settle delay, with a
    per-pass cap so a persistent auth failure can't hammer the API or scan the whole table."""
    from crm.models import Appointment
    from crm.services import google_calendar

    horizon = now + timedelta(days=RECONCILE_WINDOW_DAYS)
    settle = now - timedelta(minutes=RECONCILE_MIN_AGE_MIN)
    pending = (Appointment.objects
               .filter(status="booked", is_test=False, google_event_id="",
                       start_time__gt=now, start_time__lte=horizon, created_at__lt=settle)
               .select_related("tenant", "lead")
               .order_by("start_time")[:RECONCILE_CAP])

    accounts: dict = {}   # tenant_id -> GoogleAccount|None (resolved once per pass)
    fixed = 0
    for appt in pending:
        tid = appt.tenant_id
        if tid not in accounts:
            accounts[tid] = google_calendar.account_for_tenant(appt.tenant)
        account = accounts[tid]
        if account is None:
            continue  # skip non-Google tenants — nothing to reconcile against
        try:
            google_calendar.create_meet_event(account, appt)  # sets google_event_id on success
        except Exception:
            logger.exception("calendar reconcile failed for appointment %s", appt.id)
            continue
        if appt.google_event_id:
            fixed += 1
    if fixed:
        logger.info("scheduler: reconciled %d calendar event(s)", fixed)
    return fixed


# ─────────────────────────── runner ───────────────────────────

def run_pending(now=None) -> dict:
    """One scheduler pass. Never raises. Returns per-job results for tests/CLI."""
    global _tick_count
    _tick_count += 1
    now = now or timezone.now()
    results = {}
    for name, job in (
        ("stale_calls", lambda: _sweep_stale_calls(now)),
        ("retries", lambda: _run_due_retries(now)),
        ("reminders", lambda: _send_30min_reminders(now)),
        ("reminders_24h", lambda: _send_24h_reminders(now)),
    ):
        try:
            results[name] = job()
        except Exception:
            logger.exception("scheduler job %s failed", name)
            results[name] = "error"
    if _tick_count % SHEETS_EVERY_TICKS == 1:  # first tick too, then every Nth
        try:
            results["sheets"] = _sync_sheets()
        except Exception:
            logger.exception("scheduler job sheets failed")
            results["sheets"] = "error"
    if _tick_count % RECONCILE_EVERY_TICKS == 1:
        try:
            results["calendar"] = _reconcile_calendar(now)
        except Exception:
            logger.exception("scheduler job calendar failed")
            results["calendar"] = "error"
    return results


_started = False
_lock = threading.Lock()


def start_background(interval_seconds: int = 60):
    """Start the scheduler daemon thread (idempotent; used by the relay server)."""
    from django.conf import settings
    if getattr(settings, "CELERY_ENABLED", False):
        logger.info("scheduler thread skipped (CELERY_ENABLED=True, relying on Celery Beat)")
        return

    global _started
    with _lock:
        if _started:
            return
        _started = True

    def _loop():
        logger.info("scheduler thread started (every %ss)", interval_seconds)
        while True:
            try:
                run_pending()
            except Exception:  # belt & braces — run_pending shouldn't raise
                logger.exception("scheduler pass crashed")
            time.sleep(interval_seconds)

    threading.Thread(target=_loop, name="crm-scheduler", daemon=True).start()
