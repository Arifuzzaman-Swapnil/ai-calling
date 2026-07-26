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
LIVE_SESSION_MAX_SILENCE_SECONDS = 300  # a live session must heartbeat at least this often
                                        # (state.save() on every relay message) or it stops
                                        # protecting its call — bounds a crashed/orphaned
                                        # in-memory session from blocking the sweep forever
RETRY_DELAY = timedelta(hours=2)
RETRY_MAX = 2               # retries AFTER the first attempt (so 3 dials max)
REMINDER_WINDOW_MIN = 30
SHEETS_EVERY_TICKS = 5      # ~ every 5 minutes at a 60s tick
# Calendar reconciliation: repair bookings whose initial Google push failed (empty google_event_id).
RECONCILE_EVERY_TICKS = 5   # ~ every 5 minutes at a 60s tick
RECONCILE_CAP = 20          # max Google inserts per pass (protects the API on a persistent failure)
RECONCILE_WINDOW_DAYS = 14  # only reconcile the near future
RECONCILE_MIN_AGE_MIN = 3   # settle delay so we don't race the original best-effort push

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
    """Detect never-answered dials and mark lead + call 'didn't pick up' with a retry.

    Provider webhooks are the final authority on call status: a hangup webhook already
    flips CallLog.status away from "ongoing" (see api.views.telnyx_webhook), so this sweep
    only ever considers rows no webhook has resolved yet — an ongoing, empty-transcript row
    genuinely in progress (the transcript is only written at hangup) vs. one that was
    actually never answered. For that ambiguous window, a live relay session is the
    disambiguating signal, checked two ways:

      1. Exact call-id match (CallLog.retell_call_id == "{provider}:{session.call_sid}")
         when the two id systems align — the precise signal, immune to two overlapping
         calls sharing one lead.
      2. Falling back to lead_id, bounded by how recently that session actually
         heartbeated (LIVE_SESSION_MAX_SILENCE_SECONDS) rather than trusting mere
         presence in the registry — needed because Telnyx's outbound dial-time call id
         differs from its relay-websocket id (voice/state.py's _session_summary), so
         exact-id matching alone would silently stop protecting live Telnyx outbound calls.

    Session visibility requires running inside the relay process (default) or Redis-backed
    sessions when using `manage.py run_scheduler` as a separate process."""
    from crm.models import CallLog

    try:
        from voice import state

        live = state.active_sessions()
    except Exception:
        logger.exception("scheduler: could not read active sessions — skipping sweep")
        return 0

    live_exact_keys = {s["exact_key"] for s in live if s["exact_key"]}
    live_lead_heartbeats: dict[int, float] = {}
    for s in live:
        if s["lead_id"] is not None:
            live_lead_heartbeats[s["lead_id"]] = max(
                live_lead_heartbeats.get(s["lead_id"], 0.0), s["last_activity"])

    cutoff = now - timedelta(minutes=STALE_CALL_MINUTES)
    now_epoch = now.timestamp()
    # INBOUND IS EXCLUDED, and this is a safety guard rather than a tidiness one. Since P4-13
    # the relay creates a CallLog when an inbound call starts, so a crashed relay can leave an
    # orphaned "ongoing" inbound row. `mark_no_answer` treats such a row as an outbound dial we
    # failed to connect and schedules a RETRY — which would call back someone who rang US and
    # never gave outbound consent. There is also nothing to retry: we did not place the call.
    stale = (CallLog.objects
             .filter(status="ongoing", transcript="", created_at__lt=cutoff)
             .exclude(direction="inbound"))
    handled = 0
    for call in stale.select_related("lead"):
        if call.retell_call_id in live_exact_keys:
            continue  # exact match — unambiguously this call's own live session
        heartbeat = live_lead_heartbeats.get(call.lead_id) if call.lead_id else None
        if heartbeat is not None and (now_epoch - heartbeat) < LIVE_SESSION_MAX_SILENCE_SECONDS:
            continue  # a live session for this lead heartbeated recently — treat as in progress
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
        send_sms_task.delay(lead.id, Message.Kind.NO_ANSWER, ctx)
        send_email_task.delay(lead.id, "no_answer", ctx)
    except Exception:
        logger.exception("no-answer follow-up failed for lead %s", lead.id)


def _run_due_retries(now):
    """Re-dial leads whose retry window has arrived.

    Each lead is CLAIMED atomically (filter().update() clearing next_retry_at) before dialing
    (Phase 2, 2C): two overlapping passes — beat tick still running when the next fires, or
    multiple workers — can both read the same due set, but only the one whose UPDATE clears the
    field dials; the loser's update matches 0 rows and skips. The distributed lock in
    run_pending is the first line of defense; this claim is the per-row guarantee.
    """
    from crm.models import Lead
    from crm.services.retell import trigger_outbound_call
    from tenants import flags

    if not flags.is_enabled("auto_retries"):
        return 0  # operator kill (Phase 2, 2G) — leads keep next_retry_at for when re-enabled

    due = Lead.objects.filter(next_retry_at__lte=now, is_dnc=False, voice_consent=True,
                              is_archived=False)
    dialed = 0
    for lead in list(due[:10]):  # safety cap per tick; materialized so the in-loop UPDATE can't
        # re-evaluate the sliced queryset mid-iteration.
        # Atomically CLAIM the lead first so a second scheduler thread / run_scheduler process can't
        # double-dial it: only the updater that flips next_retry_at from due→None proceeds.
        claimed = Lead.objects.filter(id=lead.id, next_retry_at__lte=now).update(
            next_retry_at=None, updated_at=now)
        if not claimed:
            continue  # another worker already claimed this due lead

        try:
            result = trigger_outbound_call(lead, call_type="follow-up")
            logger.info("scheduler: retry dial lead %s → %s", lead.id, result.get("reason"))
            dialed += 1
        except Exception:
            logger.exception("scheduler: retry dial failed for lead %s", lead.id)
            # Don't lose the retry on a dial failure — reschedule a short backoff (only if nothing
            # else re-armed it in the meantime).
            Lead.objects.filter(id=lead.id, next_retry_at__isnull=True).update(
                next_retry_at=now + timedelta(minutes=15))
    return dialed


def _send_30min_reminders(now):
    """Email (+SMS) reminder for appointments starting within REMINDER_WINDOW_MIN."""
    from crm.models import Appointment, Message
    from crm.tasks import send_email_task, send_sms_task
    from tenants import flags

    if not flags.is_enabled("auto_reminders"):
        return 0  # operator kill (Phase 2, 2G)

    window_end = now + timedelta(minutes=REMINDER_WINDOW_MIN)
    upcoming = Appointment.objects.filter(
        status="booked", is_test=False,
        start_time__gt=now, start_time__lte=window_end,
    ).select_related("lead")

    sent = 0
    for appt in upcoming:
        # Idempotency: one 30m reminder per appointment, ever.
        if Message.objects.filter(appointment=appt, kind=Message.Kind.REMINDER_30M).exists():
            continue
        try:
            from zoneinfo import ZoneInfo
            local = appt.start_time.astimezone(ZoneInfo(appt.timezone or "America/New_York"))
            when = local.strftime("%I:%M %p").lstrip("0")
        except Exception:
            when = appt.start_time.strftime("%I:%M %p")
        ctx = {
            "first_name": appt.lead.first_name,
            "event_type": appt.get_event_type_display(),
            "when": when,
            "manage_url": appt.manage_url,
            "reschedule_url": appt.manage_url,
            "meet_link": appt.meet_link or "",
        }
        send_email_task.delay(appt.lead_id, "reminder_30m", ctx, appt.id)
        send_sms_task.delay(appt.lead_id, Message.Kind.REMINDER_30M, ctx, appt.id)
        sent += 1
    if sent:
        logger.info("scheduler: sent %d 30-minute reminder(s)", sent)
    return sent


def _send_24h_reminders(now):
    """Email (+SMS) day-before reminder for appointments starting in ~24 hours."""
    from crm.models import Appointment, Message
    from crm.tasks import send_email_task, send_sms_task

    upcoming = Appointment.objects.filter(
        status="booked", is_test=False,
        start_time__gt=now + timedelta(hours=23, minutes=30),
        start_time__lte=now + timedelta(hours=24),
    ).select_related("lead")

    sent = 0
    for appt in upcoming:
        # Idempotency: one 24h reminder per appointment, ever.
        if Message.objects.filter(appointment=appt, kind=Message.Kind.REMINDER_24H).exists():
            continue
        try:
            from zoneinfo import ZoneInfo
            local = appt.start_time.astimezone(ZoneInfo(appt.timezone or "America/New_York"))
            when = local.strftime("%a %b %d, %I:%M %p").replace(" 0", " ")
        except Exception:
            when = appt.start_time.strftime("%a %b %d, %I:%M %p")
        ctx = {
            "first_name": appt.lead.first_name,
            "event_type": appt.get_event_type_display(),
            "when": when,
            "manage_url": appt.manage_url,
            "reschedule_url": appt.manage_url,
            "meet_link": appt.meet_link or "",
        }
        send_email_task.delay(appt.lead_id, Message.Kind.REMINDER_24H, ctx, appt.id)
        send_sms_task.delay(appt.lead_id, Message.Kind.REMINDER_24H, ctx, appt.id)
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
            # Phase 3, P3-01: was a bare create_meet_event with NO row lock and no
            # `calendar_writes` check — the weakest of the three former create paths.
            # ensure_event supplies both, plus the shared ledger.
            if google_calendar.ensure_event(appt, account=account)["created"]:
                fixed += 1
        except Exception:
            logger.exception("calendar reconcile failed for appointment %s", appt.id)
            continue
    if fixed:
        logger.info("scheduler: reconciled %d calendar event(s)", fixed)
    return fixed


# ─────────────────────────── runner ───────────────────────────

def run_pending(now=None) -> dict:
    """One scheduler pass. Never raises. Returns per-job results for tests/CLI.

    Each job runs under a distributed lock (Phase 2, 2C) so overlapping ticks — a beat tick
    still running when the next fires, duplicate workers, or the dev relay thread racing a
    stray beat — never double-run a sweep. A held lock SKIPS the job for this pass (jobs are
    periodic; the next tick picks it up), preserving the "each job isolated, never raises"
    semantics. Without Redis the lock is process-local (single-process dev topology).
    """
    from django.conf import settings as dj_settings

    from utils.locks import distributed_lock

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
            with distributed_lock(f"scheduler:{name}", ttl=120) as acquired:
                results[name] = job() if acquired else "skipped_locked"
        except Exception:
            logger.exception("scheduler job %s failed", name)
            results[name] = "error"

    # Sheet sync has ONE owner per topology (ADR-002): with Celery enabled, beat's dedicated
    # sync_sheets_task (config/celery.py) owns it — running it here too double-imported rows.
    # The in-tick path remains only for the dev thread topology (no Celery/beat).
    if not dj_settings.CELERY_ENABLED and _tick_count % SHEETS_EVERY_TICKS == 1:
        try:
            with distributed_lock("scheduler:sheets", ttl=240) as acquired:
                results["sheets"] = _sync_sheets() if acquired else "skipped_locked"
        except Exception:
            logger.exception("scheduler job sheets failed")
            results["sheets"] = "error"
    if _tick_count % RECONCILE_EVERY_TICKS == 1:  # first tick too, then every Nth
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
