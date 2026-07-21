# Runbook: Standard Deploy (Staging → Production)

## Purpose
Deploy a new backend/frontend build (single backend image, SHA-tagged) to staging, verify it,
then promote to production via the gated deploy.yml workflow. Covers the manual compose fallback
and the migration policy.

## Preconditions
1. CI green on `main` for the target commit (`.github/workflows/ci.yml`): tests, 68% coverage
   gate, and the **migration-safety job** all passed.
2. `release.yml` completed for that commit: images built, Trivy scan clean, pushed to
   `ghcr.io/<owner>/ai-calling` tagged with the git SHA.
3. You know the **current** production SHA (for rollback): `curl -s https://<prod>/api/meta | jq .git_sha`.
4. Migrations in the release are additive (expand-contract). Anything destructive is a separate,
   later release. Irreversible migrations = forward-fix only; note this before you start.
5. No active P0/P1 incident, `emergency_stop` flag not set (`GET /api/admin/flags` as staff).

## Detection (when to use this runbook)
- A release is merged to `main` and needs to reach production, or
- deploy.yml is paused at the "production" environment approval and you are the approver, or
- deploy.yml failed and you must deploy manually on the host.

## Procedure

### A. Standard path — deploy.yml
1. GitHub → Actions → **deploy.yml** → Run workflow with `TAG=<git sha>` (or it auto-runs on main).
2. Workflow deploys **staging** first, then runs smoke tests. Smoke asserts:
   - `/api/health/ready` returns 200 (DB `SELECT 1` + Redis ping),
   - `/api/health/workers` shows Celery responding,
   - `/api/meta git_sha == /voice/meta git_sha == TAG` (Django and relay must ship together —
     they share the TwiML contract).
3. On staging-smoke success the workflow pauses on the GitHub Environment **"production"**
   approval. Before approving, manually spot-check staging:
   ```
   curl -s https://<staging>/api/health/ready
   curl -s https://<staging>/api/meta | jq '.git_sha, .environment'
   curl -s https://<staging>/voice/meta | jq .git_sha
   ```
   Place one test call on a staging tenant if the release touched voice paths.
4. Approve the "production" environment. The workflow deploys prod and reruns the same smoke.
5. Watch the run to completion. A failed prod smoke = go to Rollback below.

### B. Manual compose fallback (on the VPS host)
Use only if Actions is unavailable. Same order: staging host first, then prod host.
```
export REGISTRY=ghcr.io/<owner>/ai-calling
export TAG=<git sha>
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
docker compose ps        # never guess container names; they are project-prefixed
```
All services (django_api, fastapi_relay, celery_worker, celery_beat, nginx) move to the same TAG
in one `up -d`. Never bump a subset.

### C. Migrations (part of every deploy)
Policy: additive/expand-contract only in Phase 2 — old code must run on the new schema, which is
what makes rollback safe.
1. Migrations run against the **managed** Postgres (`DATABASE_URL`, `sslmode=require`).
2. Run with `DB_STATEMENT_TIMEOUT` **unset** and `DB_LOCK_TIMEOUT=5s` so a migration can run long
   but cannot sit on a lock:
   ```
   docker compose -f docker-compose.yml -f docker-compose.prod.yml exec \
     -e DB_STATEMENT_TIMEOUT= -e DB_LOCK_TIMEOUT=5s \
     django_api python manage.py migrate --no-input
   ```
   If it fails on lock timeout, retry once traffic quiets; do not raise the lock timeout.
3. Large-table indexes: pre-build out-of-band with `CREATE INDEX CONCURRENTLY` via psql against
   the managed DB, then apply the corresponding migration with
   `python manage.py migrate <app> <migration> --fake`.

## Verification (post-deploy checklist)
1. `curl -s https://<prod>/api/health/ready` → 200.
2. `curl -s https://<prod>/api/meta | jq .git_sha` equals TAG; same for `/voice/meta`;
   `/voice/health` OK.
3. `/api/health/workers` (staff) — worker AND beat responding; confirm beat tasks fire
   (run_scheduler_tick_task 60s cadence visible in logs).
4. `/api/health/dependencies` (staff) — all green.
5. Sentry: no new error spike for the release SHA in the first 15 minutes.
6. `python manage.py replay_dead_letters --list` — no new dead letters accumulating.
7. Place/observe one real call flow end-to-end on a test tenant if voice code changed.
8. Grep a request's `X-Request-ID` through logs to confirm correlation ids still flow.

## Rollback / Escape hatch
1. Full rollback (all services, one command — partial rollbacks are forbidden):
   ```
   scripts/rollback.sh <previous-sha>
   ```
2. Do NOT reverse migrations; they are additive, old code tolerates the newer schema.
   Irreversible migration gone wrong = forward-fix on a new SHA.
3. If the bad release is actively harming calls while you roll back, flip the narrowest kill
   switch first, e.g. `POST /api/admin/flags {"key":"outbound_calls","enabled":false,"note":"deploy <sha> rollback"}`
   (propagates ≤5s, audited). Re-enable after rollback smoke passes.
4. Re-run the Verification checklist against the previous SHA.

## Escalation
- Prod smoke fails twice or rollback does not restore `/api/health/ready`: treat as **P1**
  (calls/DB unavailable), page the on-call lead.
- Any sign of wrong-tenant data or unexpected dialing after deploy: **P0** — set
  `emergency_stop` immediately, then page. Compliance gates (DNC/consent) are never bypassed.
- Migration stuck holding locks on the managed DB: kill the backend via the provider console,
  escalate to the DB owner; do not retry blindly.
- Reference: ADR-002 (docs/adr/) for scheduler authority; celery_beat must only ever run in the
  real environments — never in restore/drill bring-ups with live carrier creds.
