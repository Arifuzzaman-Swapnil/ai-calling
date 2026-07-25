# Runbook: Phase 2 Staging Certification

## Purpose
Executable certification checklist for signing off a Phase 2 release candidate on staging. Every item is a pass/fail check with a command, an expected result, and an evidence column (paste a link: CI run URL, Sentry event, screenshot, or log excerpt). All items must pass before the GitHub Environment "production" approval is granted in deploy.yml.

## Preconditions
1. Candidate SHA built and pushed by release.yml (trivy scan green): `TAG=<git sha>`, `REGISTRY=ghcr.io/<owner>/ai-calling`.
2. Staging up via `docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile staging-db up -d`.
3. CALLING-SAFETY: staging env has blank/sandbox `TWILIO_*`/`TELNYX_*`/`RETELL_*` creds, OR flags `outbound_calls` and `provider:*` are disabled via `POST /api/admin/flags`. Verify BEFORE any drill that could start celery_beat.
4. Staff token available for `/api/admin/*` and `/api/health/dependencies`.

## Detection
You are here when: a release candidate reached staging via deploy.yml and awaits the manual production approval, or after any change touching migrations, idempotency, security middleware, or the scheduler.

## Procedure

Mark each `[ ]`, record evidence. Container names are compose-prefixed — always address services via `docker compose ... exec <service>`.

### 1. Infrastructure
| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 1.1 | [ ] Clean deploy | Trigger deploy.yml for TAG; then `curl -s https://staging.<host>/api/meta` and `/voice/meta` | Both return `git_sha == TAG`; smoke job green | |
| 1.2 | [ ] Restart django_api | `docker compose -f docker-compose.yml -f docker-compose.prod.yml restart django_api` | `/api/health/ready` returns 200 within 60s | |
| 1.3 | [ ] Restart fastapi_relay | `... restart fastapi_relay` | `/voice/health` 200; active WS reconnects | |
| 1.4 | [ ] Restart celery_worker | `... restart celery_worker` | `/api/health/workers` shows ping OK; no DeadLetter rows created | |
| 1.5 | [ ] Restart celery_beat | `... restart celery_beat` | Beat log shows run_scheduler_tick_task resuming at 60s cadence; no double-fire (distributed locks) | |
| 1.6 | [ ] Restart Postgres+Redis | `... restart db redis` (staging profile) | `/api/health/ready` 503 during outage, 200 after; workers recover without manual action | |
| 1.7 | [ ] Storage outage sim | Temporarily rename media_volume mount target or revoke S3 creds for 5 min, upload a recording | Structured error `{code, retryable:true}`; reconciliation task (15m) repairs missing storage objects after restore | |

### 2. Duplicate safety
| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 2.1 | [ ] Double-click call start | Fire the call-start API twice within 1s (same lead) | One dial; second request served from `call:start` IdempotencyRecord | |
| 2.2 | [ ] Duplicate booking fn call | Replay the fn:book payload (same lead+slot) | Replayed identical response; single SlotHold confirmed; advisory lock held | |
| 2.3 | [ ] Duplicate SMS | Send same SMS twice inside 10 min | Second suppressed by dedup window | |
| 2.4 | [ ] Webhook/usage replay | Replay a Retell webhook and a usage event | `webhook:retell` ledger hit; `UsageRecord.external_ref` unique constraint holds | |
| 2.5 | [ ] Automated suites | `docker compose ... exec django_api python manage.py test api.tests.test_concurrency api.tests.test_idempotency api.tests.test_task_safety api.tests.test_regression_scenarios.Scenario08` (test_concurrency requires Postgres, 8 scenarios) | All pass; also link the ci.yml run | |

### 3. Security
| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 3.1 | [ ] Invalid webhook signature | curl webhook endpoint with garbage signature | 401, structured error, AuditLog/SystemLog entry | |
| 3.2 | [ ] Telnyx stale-timestamp replay | Replay a valid Telnyx webhook with timestamp >5 min old | Rejected | |
| 3.3 | [ ] Cross-tenant mismatch | `... manage.py test api.tests.test_isolation api.tests.test_tenant_safety` | All pass | |
| 3.4 | [ ] Login rate limit | Loop 20 bad logins from one IP | 429 trips; recovers after window | |
| 3.5 | [ ] Oversized payload | POST >max-size body to an API endpoint | Rejected at nginx/DRF, not a 500 | |
| 3.6 | [ ] Invalid ciphertext fails visibly | `... manage.py test api.tests.test_secret_rotation`; also `rotate_encrypted_fields --dry-run` | BROKEN values reported, never silently overwritten | |
| 3.7 | [ ] Public endpoint abuse | Hammer `/api/health` and unauthenticated endpoints | Stable `{"status":"ok"}`; no data leakage; staff-only detail (`/api/health/dependencies`, worker names) requires auth | |

### 4. Recovery drills
| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 4.1 | [ ] Backup restore drill | Follow docs/operations/BACKUP_RESTORE.md on a scratch instance. FIRST blank `TWILIO_*`/`TELNYX_*`/`RETELL_*` and DO NOT start celery_beat (retry sweep dials real leads) | Restore completes; `check_tenant_integrity` clean; ZERO outbound calls started | |
| 4.2 | [ ] Key rotation drill | Add new `FIELD_ENCRYPTION_KEY`, move old to `FIELD_ENCRYPTION_KEYS_PREVIOUS`; `rotate_encrypted_fields --dry-run` then `--execute --confirm=rotate` | Idempotent; creds decrypt with `enc:v2:` prefix; then set `ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=False` and re-verify | |
| 4.3 | [ ] Dead-letter replay | Force a task failure; `manage.py replay_dead_letters --list` then `--id N` | Row visible in admin with correlation_id; replay succeeds and clears | |
| 4.4 | [ ] Reconcile drill | Create a stale SlotHold + stuck queued message; wait ≤15m for reconcile beat task | Auto-repaired; log lines with correlation ids | |
| 4.5 | [ ] repair_stuck_holds | `manage.py repair_stuck_holds` then `--execute` | Dry-run lists exactly what --execute fixes | |

### 5. Observability
| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 5.1 | [ ] Sentry event | Raise a deliberate test error in django_api and relay | Events in Sentry with release == TAG and environment == staging | |
| 5.2 | [ ] Correlation flow | Make a failing API call; capture `X-Request-ID` response header | Same id in SystemLog, Sentry event, and DeadLetter row (API→Celery→logs→Sentry) | |
| 5.3 | [ ] Alert delivery | Touch `$BACKUP_DIR/last_success` back 3h (>2× cadence) | Backup-staleness alert fires; restore mtime after | |
| 5.4 | [ ] Redaction spot-check | Grep django_api/celery logs for a test phone number and a Fernet token | No raw PII or `enc:v2:` secrets in logs | |

## Verification
1. Every row checked with evidence link — no blanks.
2. `/api/meta` and `/voice/meta` both still report `git_sha == TAG` after all drills.
3. `/api/health/ready`, `/api/health/workers`, `/voice/health` all healthy.
4. Any kill switches flipped during testing restored to intended state; confirm in AuditLog.

## Rollback / Escape hatch
- Certification FAILS on any red row: do not approve production. Fix forward on staging; re-run only the affected section plus 1.1.
- If a drill destabilized staging: `scripts/rollback.sh <previous-sha>` (redeploys ALL services — partial rollbacks forbidden; Django+relay share the TwiML contract). Migrations are additive, old code runs on newer schema.
- If a drill triggered real dialing: `POST /api/admin/flags {"key":"emergency_stop","enabled":true}` immediately (propagates ≤5s), then investigate as P0.

## Escalation
- Certification blocker on security or duplicate-safety rows: treat as P1, page backend on-call.
- Any evidence of cross-tenant leakage or a real lead dialed during a drill: P0 — emergency_stop, page immediately.
- Compliance gates (DNC/consent) are never bypassed by flags, including for certification testing.

## Sign-off
| Field | Value |
|-------|-------|
| Candidate SHA (TAG) | |
| Certified by (name) | |
| Date | |
| Decision (APPROVE / REJECT) | |
| Notes / waived items (require CTO initials) | |
