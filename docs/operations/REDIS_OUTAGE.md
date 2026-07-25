# Runbook: Redis Outage

## Purpose
Recover from loss of the managed Redis instance (Celery broker + result backend, distributed
locks, relay session store) with zero duplicate customer contact and no lost tasks.

## Preconditions
- SSH access to the VPS running Docker Compose.
- A staff account (for `/api/health/dependencies` and `/api/admin/flags`).
- Access to the managed Redis provider console.
- Know the compose project: always address services via `docker compose ps` / service names
  (`redis`, `django_api`, `celery_worker`, `celery_beat`, `fastapi_relay`) — never hardcode
  container names.

## What breaks vs. what keeps working
**Broken while Redis is down**
- Celery broker: SMS/email/calendar/recording/analysis tasks are not dispatched or consumed.
- Celery Beat dispatch: `run_scheduler_tick_task`, `sync_sheets_task`, reconcile (15m), purges.
- Distributed locks: fail OPEN by design — scheduler jobs remain guarded by row claims and the
  IdempotencyRecord ledger, so this is safe but expect lock-acquire warnings in logs.
- Voice session store: the relay falls back to in-memory, single-process state. Existing calls
  continue; do NOT restart `fastapi_relay` during the outage or in-flight session state is lost.

**Still working**
- Live calls already in progress, the HTTP API (Django), and the managed Postgres DB.
- Kill-switch flags: the flag store is DB-backed; `/api/admin/flags` still works if needed.

## Detection
1. `curl -fsS https://<host>/api/health/ready` returns **503** with `redis: false`
   (`/api/health` liveness stays `{"status":"ok"}` — that is expected).
2. `docker compose logs --since 10m celery_worker` shows broker connection errors
   (`Cannot connect to redis://...`), worker in retry loop.
3. `/api/health/workers` reports no celery pong; Sentry shows broker `OperationalError`s
   with correlation ids.
4. `docker compose ps redis` only applies on staging (profile `staging-db` stack); in
   production check the managed Redis provider status page/console.

## Procedure
1. Confirm scope: `curl -s https://<host>/api/health/ready` and (staff)
   `curl -s -H "Authorization: Bearer <staff-token>" https://<host>/api/health/dependencies`.
2. **Production (managed Redis):** open the provider console. If the instance is down,
   restart/failover it there. If the provider replaced the endpoint, update `REDIS_URL` in the
   prod env file, then redeploy the affected services:
   `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d django_api celery_worker celery_beat fastapi_relay`
   (only needed on an endpoint change — otherwise touch nothing).
3. **Staging (compose `redis` service):** `docker compose ps redis`, then
   `docker compose restart redis` or `docker compose up -d redis`.
4. Wait for `curl -fsS https://<host>/api/health/ready` to return 200 with redis healthy.
5. Watch the workers reconnect: `docker compose logs -f --since 2m celery_worker celery_beat`.
   Expect a burst of redelivered tasks — `acks_late` means anything a worker had picked up but
   not acked is re-run. This is duplicate-safe: SMS/email 10-min window dedup,
   `UsageRecord.external_ref` uniqueness, IdempotencyRecord leases, and the SlotHold
   confirmation gate absorb the replays. `visibility_timeout=25h` means ETA/countdown tasks
   scheduled before the outage survive and fire — do not re-enqueue them manually.
6. If Redis lost its data (flush/failover), queued-but-undelivered tasks are gone. Recover:
   - Dead letters: `docker compose exec django_api python manage.py replay_dead_letters --list`
     then replay by id (`--id N`) or by task name (`--task NAME`); `--discard` only for tasks
     confirmed obsolete. Also visible in Django admin (DeadLetter table).
   - Stale state: `docker compose exec django_api python manage.py repair_stuck_holds --execute`.
   - Let the 15-minute reconciliation beat task run (or wait one cycle): it repairs stale holds,
     stuck pending recordings, stuck queued messages, missing usage rows, and abandoned
     idempotency leases. Messages stuck `queued` >2h are flipped to `failed` — treat those rows
     as the marker for what was dropped and needs manual/replayed resend.
7. Sanity-check integrity: `docker compose exec django_api python manage.py check_tenant_integrity`.

## Verification
1. `/api/health/ready` → 200; `/api/health/workers` → celery pong present.
2. `docker compose logs --since 5m celery_beat` shows ticks dispatching
   (`run_scheduler_tick_task` every 60s).
3. Send a test SMS/email via the app; confirm one and only one delivery.
4. DeadLetter list is empty or only contains triaged/expected entries.
5. No new broker errors in Sentry for 15 minutes.

## Rollback / Escape hatch
- If redelivery is causing visible harm (e.g., a dedup gap): flip the narrowest kill switch —
  `POST /api/admin/flags {"key":"messaging","enabled":false,"note":"redis recovery"}` or
  `auto_retries` / `auto_reminders`; propagation ≤5s, every flip is audited. `emergency_stop`
  only for P0-scale harm. Never bypass DNC/consent gates — flags cannot and must not.
- If the worker burst is overwhelming a recovering Redis:
  `docker compose stop celery_worker celery_beat`, let Redis stabilize, then start `celery_worker`
  first, `celery_beat` last.
- If Redis cannot be recovered quickly, keep the API up (it degrades gracefully) and treat as P1;
  do NOT restart `fastapi_relay` while it holds in-memory sessions.

## Escalation
- Redis down and calls/tasks unavailable → **P1**: page on-call lead, open provider ticket.
- Evidence of duplicate outbound calls or messages to real leads → **P0**: flip
  `outbound_calls` (or `emergency_stop`) immediately, then investigate.
- Degraded-but-functioning (slow broker, intermittent) → **P2**: track in the incident channel,
  monitor DeadLetter growth and the reconcile task output.
- Attach `X-Request-ID` / correlation ids from failing requests to the incident and Sentry issues.
