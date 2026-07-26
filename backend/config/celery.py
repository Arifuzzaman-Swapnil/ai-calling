import os

from celery import Celery
from celery.schedules import crontab
from celery.signals import before_task_publish, task_failure, task_prerun

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("aicalling")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


# ── Correlation-id propagation across the broker (Phase 2, 2K) ──
# The API request's correlation id rides in the task headers, so a task's log lines and any
# dead letter it produces trace back to the request/webhook that dispatched it.

@before_task_publish.connect
def _attach_correlation_id(headers=None, **_):
    try:
        from utils.correlation import _correlation_id

        cid = _correlation_id.get()
        if cid and headers is not None:
            headers.setdefault("correlation_id", cid)
    except Exception:  # pragma: no cover
        pass


@task_prerun.connect
def _restore_correlation_id(task=None, **_):
    try:
        from utils.correlation import set_correlation_id

        cid = (getattr(task.request, "correlation_id", "") or "") if task else ""
        if cid:
            set_correlation_id(cid)
    except Exception:  # pragma: no cover
        pass


@task_failure.connect
def _capture_dead_letter(sender=None, task_id=None, exception=None, args=None,
                         kwargs=None, **_):
    """Dead-letter capture (Phase 2, 2F): a task that exhausted its retries lands in the
    DeadLetter table — visible in the admin, replayable via `manage.py replay_dead_letters` —
    instead of vanishing into a log line. Best-effort: capture must never mask the original
    failure (and is skipped entirely if the DB itself is the problem)."""
    try:
        from api.errors import categorize
        from crm.models import DeadLetter
        from utils.correlation import get_correlation_id

        DeadLetter.objects.create(
            task_name=getattr(sender, "name", str(sender or "")),
            task_id=task_id or "",
            args=list(args or []),
            kwargs=dict(kwargs or {}),
            error_code=type(exception).__name__ if exception else "",
            error_message=str(exception)[:300] if exception else "",
            # Phase 3, P3-05: forward-only — historical rows keep "".
            error_category=categorize(exception),
            correlation_id=get_correlation_id(),
        )
    except Exception:  # pragma: no cover — never compound a failing task
        pass

# Beat schedule: periodic jobs dispatched onto the durable worker queue instead of an
# in-process thread (see crm.tasks.run_scheduler_tick_task / sync_sheets_task docstrings for
# why each one is here — a worker restart doesn't lose a tick the way a killed thread would).
# Requires `celery -A config beat` running alongside the worker(s) in production.
app.conf.beat_schedule = {
    "run-scheduler-tick": {
        "task": "crm.tasks.run_scheduler_tick_task",
        "schedule": 60.0,
    },
    "sync-sheets": {
        "task": "crm.tasks.sync_sheets_task",
        "schedule": 300.0,
    },
    "purge-expired-recordings": {
        "task": "voice.recording.purge_expired_recordings_task",
        "schedule": 24 * 3600.0,
    },
    # Bound the shared idempotency ledger (Phase 2, 2E). HOURLY since Phase 3 (P3-01):
    # `usage:record` joined the ledger and is by far its highest-cardinality writer, and
    # prune_expired deletes at most 5000 rows per run — a daily cadence under-drains.
    "prune-idempotency-records": {
        "task": "crm.tasks.prune_idempotency_task",
        "schedule": 3600.0,
    },
    # Reconciliation sweeps: stale holds, stuck recordings/messages, missing objects,
    # calendar/usage backfill, abandoned idempotency leases (Phase 2, 2F).
    "reconcile": {
        "task": "crm.tasks.reconcile_task",
        "schedule": 15 * 60.0,
    },
    # Beat liveness marker (Phase 3, P3-04). Beat has no inspect API, so the health probe
    # reads the timestamp this leaves in the shared cache. Cheap by design — one SET/minute.
    "beat-heartbeat": {
        "task": "crm.tasks.beat_heartbeat_task",
        "schedule": 60.0,
    },
    # Question analytics rollup (Phase 4, P4-21). CRONTAB, not an interval, because
    # rollup_day() with no argument aggregates *yesterday*: an interval schedule restarts its
    # countdown on every beat restart, so a deploy cadence under 24h would silently skip days
    # forever and the 7/30/90-day report would stay empty. 08:10 UTC is after the
    # America/New_York day (TIME_ZONE, settings.py:197) has closed, so the window
    # rollup_day builds is never still being written to.
    # Backfill a missed day explicitly: rollup_question_stats_task.delay("2026-07-26").
    "rollup-question-stats": {
        "task": "intelligence.tasks.rollup_question_stats_task",
        "schedule": crontab(hour=8, minute=10),
    },
}
