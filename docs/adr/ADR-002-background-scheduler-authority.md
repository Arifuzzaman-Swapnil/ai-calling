# ADR-002 — Background Scheduler Authority

**Status:** Accepted (Phase 2, Workstream 2C) · **Date:** 2026-07-22

## Context

The system has two mechanisms that can run the periodic scheduler pass
(`crm/services/scheduler.run_pending`: stale-call sweep, due no-answer retries, 30-minute
reminders, Google Sheet polling):

1. **Celery Beat** dispatching `crm.tasks.run_scheduler_tick_task` every 60s onto the durable
   worker queue (`config/celery.py`), plus a dedicated `sync_sheets_task` every 300s.
2. An **in-process daemon thread** inside the FastAPI relay (`voice/relay_server.py` startup
   hook → `scheduler.start_background`), originally default-ON via `SCHEDULER_ENABLED`.

Running both double-executes every sweep: duplicate retry dials, duplicate reminders, and
double sheet imports. The thread also historically owned an every-5th-tick sheet sync that
overlapped Beat's dedicated task, and `_tick_count` is per-process, so under Beat the "every
Nth tick" cadence is meaningless (each worker process has its own counter).

## Decision

**Celery Beat is the authoritative scheduler in staging and production.** The relay's
in-process thread is a development convenience only.

Enforced four ways:

1. `SCHEDULER_ENABLED` now defaults **off** (opt-in) in the relay — a relay started without
   the env var can no longer silently double-run alongside Beat. Local dev opts in via
   `.env` (`SCHEDULER_ENABLED=True`, the `.env.example` default) when not running Celery.
2. Every `run_pending` job runs under a **distributed lock** (`utils/locks.py`, Redis
   SET NX EX with owner token + TTL crash-expiry; process-local fallback without Redis), so
   even a misconfigured double-topology cannot double-run a sweep — the loser skips.
3. **Sheet sync has one owner per topology:** with `CELERY_ENABLED=True`, Beat's
   `sync_sheets_task` (also lock-guarded) owns it and `run_pending` skips its in-tick sheets
   branch; without Celery (dev), the in-tick branch remains.
4. Due retries are **claimed atomically per lead** (`filter(next_retry_at__isnull=False)
   .update(next_retry_at=None)`) before dialing, so even two concurrent passes cannot
   double-dial one lead.

The no-answer retry *scheduling* mechanism was also consolidated (finding #3): retries are
persisted as `Lead.next_retry_at` and executed by the sweep — not as long-countdown Celery ETA
tasks, whose redelivery past the broker visibility timeout caused duplicate dials.
`CELERY_BROKER_TRANSPORT_OPTIONS.visibility_timeout=25h` remains as defense-in-depth.

## Consequences

- Deploy topology must run exactly one Beat instance. Duplicate Beats are tolerated by the
  locks but waste work — the compose file runs a single `celery_beat` service.
- A restore/DR bring-up MUST NOT start `celery_beat` (or set `SCHEDULER_ENABLED`) until
  carrier credentials are neutralized — the retry sweep would dial real leads
  (see `docs/operations/BACKUP_RESTORE.md`).
- Worker `-Q` flags must list every routed queue (see `docker-compose.yml`); a routed queue
  with no consumer silently never runs.

## Task audit (Phase 2, 2C — tenant context / idempotency / side effects / retry / timeout)

| Task | Tenant context | Idempotency guard | External side effect | Retry category | Stale-state behavior |
|---|---|---|---|---|---|
| `send_sms_task` | via `lead.tenant` | 10-min window dedup on (lead, kind, appointment, channel); consent+quota+quiet-hours re-checked at run time | Twilio/Telnyx SMS | autoretry infra errors, backoff+jitter, max 3; provider failure → `Message.status=failed` (2F sweep) | consent/DNC re-checked on every attempt |
| `send_email_task` | via `lead.tenant` | 10-min window dedup on mapped kind (Phase 2) | SMTP email | same as SMS | same |
| `notify_booking_task` | via `appointment.tenant` | calendar create serialized on appointment row (`select_for_update` + `google_event_id` re-check); messaging deduped downstream | Google Calendar event + SMS + email | no autoretry (dispatch-once semantics; failures logged + reconciled) | skips deleted appointments |
| `retry_call_task` | via `lead.tenant` | DNC/consent check; dialer re-checks `can_call` | outbound call | never auto-retried (money) | no-op if lead deleted/DNC |
| `run_scheduler_tick_task` | cross-tenant system job (each row carries its tenant) | distributed lock per job + atomic per-lead claim + Message-row reminder guard | dials, SMS, email | not retried (next tick supersedes) | stale `ongoing` calls swept to `no_answer` |
| `sync_sheets_task` | per-SheetSource tenant | `scheduler:sheets` lock + `last_row` cursor | lead creation + auto-dial | not retried (next beat run supersedes) | cursor prevents re-import |
| `analyze_call_task` | via `call_log.tenant` | `CallAnalysis.update_or_create` | OpenAI (optional) | autoretry, backoff+jitter, max 3 | no-op if call deleted |
| `start/fetch_*_recording_task` | via CallLog resolution | `recording_file` guard + deterministic task_id (2E lease hardens) | carrier API + storage write | backoff+jitter wired (bind), inner funcs never raise | self-times-out to `failed` |
| `purge_expired_recordings_task` | cross-tenant system job | idempotent (re-purge is a no-op) | file deletion | not retried (daily) | preserves CallLog row |

Soft/hard time limits (300s/360s, env-tunable), `acks_late` + `reject_on_worker_lost`,
`prefetch=1`, and `result_expires=24h` apply globally (`config/settings.py`). Graceful
shutdown = Celery warm shutdown on SIGTERM (in-flight tasks finish; unacked tasks requeue).
