# Runbook: Database Outage (Postgres Unavailable)

**Severity: P1** — API is down, calls cannot be logged, workers crash-loop. Treat as a full stop.

## Purpose

Restore service when the managed Postgres instance is unreachable, degraded, or has failed over,
and bring app services back in a safe order that does not fire the retry sweep against stale or
half-recovered data.

## Preconditions

- SSH access to the VPS running Docker Compose (production overlay: `docker-compose.yml` +
  `docker-compose.prod.yml`).
- `psql` available on the VPS (or run it inside a container).
- Access to the managed-Postgres provider console (status page, failover controls, PITR).
- Staff credentials for `/api/admin/flags` in case `auto_retries` must be paused.
- `DATABASE_URL` (with `sslmode=require`) from the production env file.

## Detection

You are in this scenario when several of the following hold:

1. `/api/health/ready` returns **503** with `db: false`; `/api/health` (liveness) may still be ok.
2. Django API returns 500s across the board; Sentry shows `OperationalError` /
   `could not connect to server` bursts sharing correlation ids.
3. `docker compose ps` shows `celery_worker` / `celery_beat` restarting (crash-loop on broker/DB
   connect at startup) — note: **never** hardcode container names, they are project-prefixed.
4. `psql "$DATABASE_URL" -c 'SELECT 1;'` from the VPS fails or hangs.
5. `/voice/health` may still pass (relay is up) but calls fail to persist.

If only Redis is down, `/api/health/ready` reports the Redis check failing instead — that is a
different runbook. Confirm it is the DB before proceeding.

## Procedure

### 1. Confirm scope

```bash
cd /opt/ai-calling            # compose project root
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
curl -sS https://<prod-host>/api/health/ready
psql "$DATABASE_URL" -c 'SELECT 1;'
```

- `SELECT 1` fails from the VPS → provider-side outage or network path. Go to step 2.
- `SELECT 1` succeeds but the app still 503s → check connection limits:
  `psql "$DATABASE_URL" -c "SELECT count(*) FROM pg_stat_activity;"` vs the plan's max
  connections. If exhausted, restart `django_api` and `celery_worker` to shed leaked
  connections (order in step 4 still applies).

### 2. Check the managed-Postgres provider

1. Open the provider status page / console for the instance.
2. If a **failover** is in progress: wait for it or trigger promotion per the provider's
   procedure. Do NOT restart app services mid-failover.
3. After failover, confirm the connection string: some providers rotate the host. Compare the
   console's connection string against `DATABASE_URL` in the prod env file. It must keep
   `sslmode=require`. If the host changed, update the env file now.
4. Re-run `psql "$DATABASE_URL" -c 'SELECT 1;'` until it succeeds consistently (3 runs, a few
   seconds apart).

### 3. Decide on the retry sweep (calling safety)

Celery Beat's `run_scheduler_tick_task` runs every 60s and **dials real leads** whose
`next_retry_at` is due. If the outage lasted more than ~15 minutes, a backlog of due retries has
accumulated and will fire on Beat's first tick.

For a long outage, pause auto-retries BEFORE bringing Beat back:

```bash
curl -sS -X POST https://<prod-host>/api/admin/flags \
  -H "Authorization: Bearer <staff-token>" -H "Content-Type: application/json" \
  -d '{"key": "auto_retries", "enabled": false, "note": "DB outage <incident-id>: pausing retry sweep for backlog review"}'
```

Propagation is ≤5s and the flip is audit-logged.

### 4. Restart app services — in this exact order

Note: Django's `CONN_HEALTH_CHECKS` recycles stale connections automatically, so a short blip may
self-heal without restarts. Restart anyway if anything crash-looped or if 500s persist.

```bash
cd /opt/ai-calling
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart django_api
# wait for ready:
curl -sS https://<prod-host>/api/health/ready        # expect 200
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart fastapi_relay
curl -sS https://<prod-host>/voice/health            # expect 200
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart celery_worker
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart celery_beat   # LAST
```

Beat goes **last** because its first scheduler tick runs the retry sweep against the recovered
data. If you disabled `auto_retries` in step 3, review the due leads before re-enabling:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec django_api \
  python manage.py shell -c "from crm.models import Lead; from django.utils import timezone; print(Lead.objects.filter(next_retry_at__lte=timezone.now()).count())"
```

Confirm the count is sane (no mass mis-scheduled dials), then re-enable via the same flags
endpoint with `"enabled": true`.

## Verification

1. `curl -sS https://<prod-host>/api/health/ready` → 200, and `/api/health/workers` shows the
   worker responding to ping (staff-only names).
2. `/api/meta` and `/voice/meta` both return the expected `git_sha` (no accidental version drift).
3. Run integrity check and inspect dead letters:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec django_api \
  python manage.py check_tenant_integrity
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec django_api \
  python manage.py replay_dead_letters --list
```

4. Replay legitimate failures (`replay_dead_letters --id N` or `--task NAME`); `--discard` only
   for tasks that must not re-run.
5. The 15-minute reconciliation beat task will auto-repair stale SlotHolds, stuck recordings,
   queued messages, and abandoned idempotency leases — verify it ran within 30 minutes. For
   urgent cleanup run `python manage.py repair_stuck_holds --execute` manually.
6. Watch Sentry for 15 minutes: DB error rate should return to baseline.

## Rollback / Escape hatch

- **Suspected corruption or data loss** (wrong/missing rows after recovery, failover lost
  transactions): stop here, keep `auto_retries` OFF, do not let Beat dial. Follow
  `docs/operations/BACKUP_RESTORE.md` and use provider PITR to a point **before** the incident.
  Remember: any restore/drill bring-up must blank carrier creds (`TWILIO_*`/`TELNYX_*`/`RETELL_*`)
  and must not start `celery_beat`.
- **Harm in progress** (wrong calls being placed post-recovery): flip the narrowest kill switch —
  `outbound_calls`, or `emergency_stop` if in doubt. Compliance gates (DNC/consent) are never
  bypassed by flags.
- Code rollback (`scripts/rollback.sh <previous-sha>`) is NOT a fix for a DB outage — only use it
  if the outage was triggered by a bad deploy (e.g. connection-pool regression), and roll back
  ALL services together.

## Escalation

- No recovery ETA from the provider within 30 minutes → escalate to the managed-Postgres
  provider's support with the instance id; keep the incident channel updated every 15 minutes.
- Any sign of data loss, cross-tenant data exposure, or mass wrong calls → reclassify **P0**,
  flip `emergency_stop`, and page the engineering lead immediately.
- Persistent `check_tenant_integrity` drift after reconciliation → engage the backend owner
  before re-enabling `auto_retries`.
