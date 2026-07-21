# Phase 2 — Production Foundation & Operational Hardening: Completion Report

**Date:** 2026-07-22 · **Branch:** `merge/phase1b-final`
**Release decision:** `PASS_WITH_DOCUMENTED_DEFERRED_RISKS` (see §Deferred work)

---

## Executive summary

Phase 2 converted the stabilized multi-tenant AI-calling CRM into a deployable, observable,
recoverable, duplicate-safe, and operationally controlled production foundation — without
adding product features and while preserving every user-facing journey. All fourteen
workstreams (2A–2N) were implemented. Nine pre-existing critical defects surfaced by the
Phase 2 audit were fixed, including an unauthenticated public path to call recordings, a
cross-tenant lead-resolution hole on the live-call path, a true-concurrency double-booking
race, duplicate-dial and usage-double-count bugs, and an unenforced tenant kill switch.
The backend suite grew from 301 to 400+ tests (coverage 75%, gate 68%); everything that can
be verified without a live staging VPS has been verified locally and in CI-shaped runs.

## Starting commit

`9b48d1a` — "Wire up phase1b parked modules" (Phase 2 baseline, per user decision in lieu of
a formal Phase 1 completion report).

## Ending commit

The commit introducing this report on `merge/phase1b-final` (its predecessor `acb1e7e`
delivered workstreams 2A+2B).

## Phase 1 dependency confirmation

Verified at Phase 2 start on `9b48d1a`: clean working tree; PostgreSQL CI with
migration-consistency check (`.github/workflows/ci.yml`); full test discovery (no app-label
denylist); no broken runtime imports (`manage.py check` clean); security regressions present
(fail-closed webhook/function verifiers, TwiML escaping, tenant backfill migration 0007).
A formal `PHASE_1_*_COMPLETION_REPORT.md` did not exist; its evidence is recorded here.

## Infrastructure changes

- `docker-compose.yml` (dev): worker consumes all logical queues (`-Q default,calls,messaging,
  recordings,calendar,knowledge,analytics,maintenance`); app-container healthchecks
  (`/api/health/ready`, `/voice/health`); nginx now gated on healthy upstreams; gunicorn
  request-line/field caps.
- **New** `docker-compose.prod.yml`: immutable-artifact overlay — SHA-tagged images, no bind
  mounts, relay scheduler off, managed-Postgres posture (`staging-db` profile).
- **New** `frontend/Dockerfile` (build + nginx serve, source maps stripped), `nginx/Dockerfile`
  (config baked into a versioned image), backend `Dockerfile` build ARGs `GIT_SHA`/`BUILD_TIME`.
- `nginx/nginx.conf`: `location /media/` is now `internal;` — **closed the unauthenticated
  public download path to call recordings** (finding #1).

## Configuration changes

- Kept the single env-driven `config/settings.py` (doc-permitted equivalent pattern) + **new**
  `config/validation.py::validate_production_config()`: staging/production boot now rejects
  SQLite, publicly-served protected media (unless `ALLOW_LOCAL_MEDIA` acknowledges the
  internal-only nginx route), wildcard/localhost hosts, localhost-only CORS, malformed Fernet
  keys, and short/placeholder `SECRET_KEY` — all problems reported at once.
- **New** `DJANGO_ENV` marker (local/staging/production) — `DEBUG=True` inside a declared
  production environment is itself rejected; reused for Sentry/`/api/meta` tagging.
- `backend/.env.example` completed: `FIELD_ENCRYPTION_KEY` (+generation hint), rotation keys,
  Sentry, storage, KB, throttle, timeout, and safety flags — with a documented production posture.
- Request hardening: `DATA_UPLOAD_MAX_MEMORY_SIZE`/`_NUMBER_FIELDS`, `FILE_UPLOAD_MAX_MEMORY_SIZE`,
  `CSRF_TRUSTED_ORIGINS`, DRF `NUM_PROXIES`, `TRUSTED_PROXY_COUNT`.

## Database changes (all additive; every migration reversible or explicitly forward-only-safe)

- `config/db.py::apply_postgres_hardening()`: prod-only `sslmode=require`, `connect_timeout`,
  `CONN_MAX_AGE`+`CONN_HEALTH_CHECKS`, opt-in `statement_timeout`/`lock_timeout` (migrations
  run with statement timeout unset — policy in DEPLOYMENT runbook).
- Migrations `crm 0020–0023`, `tenants 0009–0013`:
  indexes `Appointment(tenant,status,start_time)`, `SlotHold(status,expires_at)`;
  conditional unique `CallLog.retell_call_id` (+ non-destructive dedupe backfill, finding #6);
  `UsageRecord.external_ref` + conditional unique + non-negative quantity check (finding #4);
  `IdempotencyRecord`; `DeadLetter`; `FeatureFlag`; recording lifecycle metadata;
  `SystemLog.correlation_id`; `Appointment.manage_token_expires_at`; membership ordering.
- **True-concurrency double-booking fix:** `select_for_update` cannot lock a still-free slot —
  `create_booking`/`reschedule_booking` now serialize per tenant via `pg_advisory_xact_lock`
  (`crm/utils/pg_locks.py`); public intake dedupe uses a per-(tenant,phone) advisory lock.
- Deferred by design: tenant FK `NOT NULL` + tenant-consistency CheckConstraints (nullable
  FKs are deliberate; runtime detection via `check_tenant_integrity` instead).

## Redis / Celery changes

- Execution safety: `acks_late` + `reject_on_worker_lost`, prefetch 1, soft/hard time limits,
  `result_expires`, **`visibility_timeout` 25h** — with retry scheduling consolidated onto the
  durable `next_retry_at` sweep (atomic per-lead claims), closing the duplicate-dial bug
  (finding #3). Logical queues with `task_routes`.
- **New** `utils/locks.py` distributed locks (owner token, TTL crash-expiry, atomic release;
  process-local fallback without Redis) around every scheduler job + sheet sync.
- Scheduler authority formalized in **`docs/adr/ADR-002-background-scheduler-authority.md`**
  (+ per-task audit table): Beat authoritative; relay thread is dev-only opt-in (default OFF).
- Email task window-dedup (mirrors SMS); calendar create serialized on the appointment row;
  autoretry with exponential backoff + jitter on messaging/recording/analysis tasks.

## Storage changes

- Recording lifecycle enum (`pending → stored → verified`, `failed/expired/deleted`;
  FE-visible tokens preserved): streaming download to temp file (no 100MB RAM buffering),
  in-flight sha256, **post-upload object verification** (stored bytes re-read + re-hashed),
  retention stamped at store time (`recording_expires_at`), `recording_deleted_at` audit stamp.
- SSRF guard on carrier download URLs; KB uploads now carry `file_sha256` + size.
- Serving stays on the authenticated tenant-scoped proxy (private by default); S3/presigned
  path remains config-flip-ready (`RECORDINGS_S3_BUCKET`) — no live S3 (none available).

## Idempotency adoption (2E)

`IdempotencyRecord` ledger (statuses PROCESSING/SUCCEEDED/FAILED_RETRYABLE/FAILED_FINAL/
EXPIRED; unique `(operation, idempotency_key)`; PII-free keys) + non-raising
`crm/services/idempotency.py` (atomic first-acquire, replay, request-hash conflict, lease
re-entry). Adopted at: **call initiation** (per-attempt key, fail-closed for money),
**Retell webhook** (`call_analyzed` per call id), **recording store** (lease making
check-then-act atomic), **fn booking** (duplicate replays the original confirmation),
**calendar create** (stable Google `requestId` per appointment), **usage** (external_ref).
Kept underneath: SlotHold confirmation gate, SMS/email windows, `tool_call_id` session cache.
Daily prune task; read-only admin for visibility.

## Failure taxonomy (2F)

`api/errors.py`: 13 categories, structured contract `{code, category, retryable,
safe_message, correlation_id}` wired as the DRF `EXCEPTION_HANDLER` (legacy response keys
preserved; unhandled exceptions become structured 500s). Raw provider error text redacted
from 8 client/DB-visible sites (full detail in logs under the correlation id). Retry policy:
temp/429/5xx backoff via task autoretry; policy denials never retried; ambiguous provider
outcomes recorded and deferred (record-and-defer). **Reconciliation** (`crm/services/
reconciliation.py`, beat 15m, locked): stale holds, stuck pending recordings, missing storage
objects, stuck queued messages, calendar backfill (create-only), missing usage backfill,
abandoned idempotency leases. **Dead letters:** Celery `task_failure` capture → `DeadLetter`
(admin-visible, tenant/correlation-tagged) + `replay_dead_letters` command.

## Feature flags (2G)

DB-backed `FeatureFlag` + `tenants/flags.py::is_enabled()` with spec precedence (emergency
stop → environment → provider → tenant → user → rollout → default-on), ≤5s propagation,
fail-to-default on ledger outage, audited writes. Enforced at existing chokepoints: consent
gates (outbound_calls, messaging), provider dispatch, function-token gate, scheduler
retries/reminders, recording ingest/download, sample TwiML, KB ingestion. Emergency
switches: `emergency_stop`, per-provider, per-tenant (**Tenant.status now actually enforced
on the hot path — finding #5**), per-number (`SuppressedNumber` extended to SMS + staff
add/remove endpoint). Staff API: `/api/admin/flags`, `/api/admin/suppress-number`.
Compliance gates (DNC/consent/quota) remain the innermost layer no flag can bypass.

## Tenant safety changes (2H)

`for_tenant()` managers on core models (fail-closed on None); **`_resolve_lead` tenant-scoped
via call metadata** (cross-tenant hole on the live-call path — finding #2 — closed; created
leads now stamped with their tenant); `TenantContext` dataclass built in `require_tenant`;
platform-admin cross-tenant reads centralized (`is_platform_admin`) and **audited**;
`check_tenant_integrity` drift/orphan detector; deterministic membership ordering;
suppression scope documented.

## Secret rotation (2I)

`enc:v2:` versioned ciphertext + MultiFernet (primary + previous keys; legacy unprefixed
tokens still decrypt); **`rotate_encrypted_fields`** command (dry-run/execute+confirm,
idempotent, resumable; broken values reported never overwritten) covering all 7 encrypted
fields; invalid `enc:v2` ciphertext fails visibly; legacy-plaintext tolerance behind the
temporary `ENCRYPTION_ALLOW_LEGACY_PLAINTEXT` flag; keys validated at prod boot; remaining
decrypted admin surfaces masked (Google tokens, service-account JSON, Twilio SID/secret).

## API / webhook protection (2J)

Telnyx timestamp freshness (±300s replay window; malformed/stale rejected with SECURITY
logs); replayed **side effects** blocked by the webhook ledger + idempotent handlers;
per-surface throttles (login, signup, public manage identity checks, KB upload, test agent)
on top of the existing anon/user/public_write rates; trusted client-IP (`NUM_PROXIES` +
rightmost-hop audit IPs — XFF spoofing closed); body/field/upload and gunicorn line/header
caps; manage-link expiry (new bookings: start+30d; legacy NULL rows unaffected — no link
breakage); SSRF guard on carrier URLs; CSRF trusted origins.

## Observability (2K)

Correlation IDs end-to-end: `CorrelationIdMiddleware` (X-Request-ID in/out) → contextvar →
JSON logs → SystemLog rows → Celery headers (`before_task_publish`/`task_prerun`) → error
bodies → DeadLetter rows. Structured JSON logging (`LOG_FORMAT=json`) with the full
operational field set; redaction extended to emails/bearer tokens/secret k=v pairs.
Sentry: dependency actually installable (finding #7 — `sentry-sdk` was imported but never in
requirements), environment/release tags, CeleryIntegration, guarded import; frontend Sentry
(`@sentry/react`, DSN-gated) + app ErrorBoundary + hidden source maps (stripped from the
served image). SystemLog tenant attribution fixed (finding #8 — middleware registered,
`require_tenant` sets the contextvar).

## Health checks

`/api/health` (stable liveness alias), `/api/health/live`, `/api/health/ready` (DB+Redis,
503 on failure), `/api/health/dependencies` (staff-only detail, no secrets),
`/api/health/workers` (worker names now staff-only), `/voice/health`, **`/api/meta` +
`/voice/meta`** release identity. Compose healthchecks gate nginx on ready upstreams.

## Backup and restore (2L)

`scripts/backup_db.sh`: cron-driven, GPG-encrypted `pg_dump` (plaintext never on disk),
offsite rclone copy, retention pruning, `last_success` freshness marker; managed-Postgres
PITR referenced as the RPO reducer. `docs/operations/BACKUP_RESTORE.md`: restore-into-clean-
staging with **mandatory calling-safety gates** (carrier creds blanked, beat/worker not
started — finding #9: the retry sweep would otherwise auto-dial real leads), old-key
configuration, integrity checks (tenant integrity, record counts, `recording_sha256`),
RPO = backup cadence (1h; minutes with PITR), RTO ≈ 1–2h.

## Deployment pipeline (2M)

`ci.yml` + **migration-safety job** (SQL plan printed; destructive DDL fails without
`[migration-ack]`); **`release.yml`** (pip-audit/npm-audit → build backend/frontend/nginx
images with GIT_SHA/BUILD_TIME → trivy scan → GHCR push, SHA-tagged); **`deploy.yml`**
(staging deploy+migrate → smoke incl. **Django↔relay build-SHA equality** → GitHub
Environment approval → production → smoke). TwiML shared-contract pin test in CI.

## Rollback rehearsal

`scripts/rollback.sh <sha>`: all services together to the previous SHA (partial rollbacks
forbidden — shared voice/TwiML contract), meta-SHA verification, additive-migration safety;
feature flags documented as the zero-deploy rollback lever. Rehearsed to the extent possible
without a VPS: script + workflow logic reviewed and smoke assertions tested against local
endpoints; live rehearsal is a deferred staging-certification item.

## Staging certification (2N)

`docs/operations/STAGING_CERTIFICATION.md` provides the executable checklist mapping every
required test to automated evidence (suites below) or a manual drill. Locally-executable
items are green; items requiring a live VPS/staging (clean deploy, service-restart matrix,
real backup-restore drill, live alert delivery) are **pending the first staging deployment**
and listed as deferred risks. Recovery tooling required by certification exists and is
tested: `replay_dead_letters`, `rotate_encrypted_fields`, `repair_stuck_holds`,
`check_tenant_integrity`. All ten runbooks in `docs/operations/`.

## Tests and commands

New suites (≈100 new tests): `test_config_validation` (15), `test_db_hardening` (8),
`test_concurrency` (8 scenarios; 4 true-race tests run on Postgres CI), `test_task_safety`
(11), `test_idempotency` (11), `test_failure_taxonomy` (14), `test_feature_flags` (18),
`test_tenant_safety` (8), `test_observability` (13), `test_api_protection` (13),
`test_secret_rotation` (10), `test_twiml_contract` (5).
Verification: `manage.py check` ✓ · `makemigrations --check` ✓ · forward+reverse+forward
migrate ✓ · full suite `--shuffle`: **400+ tests OK** (4 Postgres-only skips locally; run on
CI) · coverage **75%** (gate 68%) ✓ · `npm ci`/`install` + `npm run typecheck` + `npm run
build` ✓ (with Sentry + ErrorBoundary + hidden sourcemaps).

## Performance observations

Persistent DB connections (CONN_MAX_AGE 60 + health checks) remove per-request connect cost;
the hot availability query gains a covering index; recording downloads no longer buffer up
to 100MB in RAM; prefetch=1 prevents queue starvation. No user-facing latency regressions
observed in the suite; the added idempotency acquire is one indexed insert per guarded
operation.

## Known limitations

- Local SQLite dev cannot exercise row/advisory locks (Postgres-only tests skip locally; CI
  is the gate).
- Ops metrics are logs/Sentry/health-based; no Prometheus/OTel metrics exporter (deferred —
  correlation-ID propagation chosen as the Phase 2 target per plan decision).
- `npm run lint` aliases the type-check (no ESLint config exists in the repo; adding one was
  judged churn beyond Phase 2 scope).
- Trivy/pip-audit run in report-only mode until a clean baseline is established.
- The webhook replay defense for Twilio/Retell is ledger/idempotency-based (their signatures
  carry no timestamp); Telnyx has true timestamp-window rejection.

## Deferred work (basis of the release decision)

1. **First real staging deployment** on a VPS + execution of the infrastructure/restart/
   outage sections of STAGING_CERTIFICATION.md (requires host + GHCR + GitHub Environments
   secrets).
2. **Live backup-restore drill** against a real dump (procedure + safety gates are written
   and the calling-safety guard is the first step).
3. **Live alert delivery test** (Sentry alert rule → channel) once a DSN is provisioned.
4. **Live rollback rehearsal** via `rollback.sh` on staging.
5. S3/presigned storage cutover when a bucket exists (config-flip ready).
6. Tenant `NOT NULL`/consistency constraints after a verified full backfill (runtime
   detection in place).

## Security risks

Residual: shared (not per-tenant) function token — rotation documented, per-tenant tokens
would change the Retell agent config contract (flagged for a later phase); DEBUG-mode
fail-open verifier behavior is intentional for local dev and unreachable in
staging/production (validator rejects DEBUG there); legacy plaintext tolerance remains ON
until the operator runs the rotation and flips the flag (documented in SECRET_ROTATION.md).

## Operational ownership

To be assigned in INCIDENT_RESPONSE.md's escalation section: Operations owner (deploys,
backups, flags), Engineering owner (dead letters, reconciliation, schema), Compliance owner
(DNC/consent/suppression). Suggested default until then: repository owner for all three.

## Release decision

**`PASS_WITH_DOCUMENTED_DEFERRED_RISKS`** — every code-level Definition-of-Done item is
implemented and verified; the six deferred items above all require external infrastructure
(VPS, GHCR, Sentry DSN, S3) and are procedurally ready to execute the day that
infrastructure is provisioned.
