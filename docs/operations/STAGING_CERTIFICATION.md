# Runbook: Staging Certification (TEMPLATE)

> **This file is the blank template. Do not fill it in here.**
>
> Copy it to `docs/reports/certification/<full-40-char-SHA>/README.md` and complete that
> copy. Keeping the template and the record in one file is why this document sat at 0 of 28
> rows for an entire phase: there was nowhere to put a *completed* run.

## Purpose
Executable certification checklist for signing off a release candidate on staging. Every item is a pass/fail check with a command, an expected result, and an evidence column. All items must pass before the GitHub Environment "production" approval is granted in deploy.yml.

## Detection
You are here when: a release candidate reached staging via deploy.yml and awaits the manual production approval, or after any change touching migrations, idempotency, security middleware, or the scheduler.

---

## Procedure

Mark each `[ ]`, record evidence. Container names are compose-prefixed — always address services via `docker compose ... exec <service>`.

### 0. Pre-flight — establish the safety posture

**Read this before running anything.** `tenants/flags.py` returns `default=True` when no
`FeatureFlag` row exists. "Providers are disabled" is therefore **not a state you can
assume — it is a state you must CREATE and VERIFY.** A staging environment with no flag rows
has outbound calling fully enabled.

| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 0.1 | [ ] Candidate provenance | `gh run list --workflow=release.yml --commit=$TAG` | Exactly one successful run; all three images in GHCR; record the image **digests** (a tag can be re-pushed, a digest cannot) | run URL + 3 `sha256:` digests |
| 0.2 | [ ] Scan gate green | Open that run → `dependency-audit` + per-image gate steps | Green; JSON artifacts attached; `audit_gate.py validate` reports no expired exceptions | artifact links |
| 0.3 | [ ] Flag rows EXIST | `curl -sH "Authorization: Bearer $STAFF" https://<staging>/api/admin/flags \| jq '[.flags[] \| select(.key=="outbound_calls" or (.key\|startswith("provider:")))]'` | An **explicit row** exists for `outbound_calls`, `provider:twilio`, `provider:telnyx`, `provider:retell`, `messaging`, `auto_retries`, `auto_reminders`. **An absent row means ENABLED.** | JSON output |
| 0.4 | [ ] Safety posture set | For each key in 0.3: `POST /api/admin/flags {"key":"<k>","enabled":false,"note":"cert pre-flight <date>"}` — **before** anything can start celery_beat | Each returns `enabled:false`; one AuditLog row per flip (visible at `/ops/flags` → Change history) | AuditLog ids |
| 0.5 | [ ] Carrier creds intentional | Masked presence check of `TWILIO_*`/`TELNYX_*`/`RETELL_*` | Matches the mode of the section about to run: blank for §1–5, real only for §6 | screenshot |
| 0.6 | [ ] Test destinations agreed | Two numbers owned by the tester: one that can be made busy, one that reaches voicemail | Listed, not suppressed, with **written approval on file that these are the only numbers to be dialed** | signed note |
| 0.7 | [ ] TLS + webhook reachability | `curl -sI https://<staging>/api/health` and the carrier console webhook URL | 200 over TLS with a valid chain; console points at the staging URL | screenshot |
| 0.8 | [ ] Storage mode | `GET /api/health/overview` (staff) | `object_storage` healthy, `meta.bucket` is the **staging** bucket — never production | JSON |
| 0.9 | [ ] Dashboard reaches its API | Load the staging SPA, open devtools → Network | Requests go to the staging origin, **not `localhost:8000`** (guards the `VITE_API_BASE` build-arg fix) | screenshot |

### 1. Infrastructure
| # | Check | Command | Expected | Evidence |
|---|-------|---------|----------|----------|
| 1.1 | [ ] Clean deploy | Trigger deploy.yml for TAG; then `curl -s https://staging.<host>/api/meta` and `/voice/meta` | Both return `git_sha == TAG`; smoke job green | |
| 1.2 | [ ] Restart django_api | `docker compose -f docker-compose.yml -f docker-compose.prod.yml restart django_api` | `/api/health/ready` returns 200 within 60s | |
| 1.3 | [ ] Restart fastapi_relay | `... restart fastapi_relay` | `/voice/health` 200; active WS reconnects | |
| 1.4 | [ ] Restart celery_worker | `... restart celery_worker` | `/api/health/workers` shows ping OK; no DeadLetter rows created | |
| 1.5 | [ ] Restart celery_beat | `... restart celery_beat` | Beat log shows run_scheduler_tick_task resuming at 60s cadence; no double-fire (distributed locks) | |
| 1.6 | [ ] Restart Postgres+Redis | `... restart db redis` (staging profile) | `/api/health/ready` 503 during outage, 200 after; workers recover without manual action | |
| 1.7 | [ ] Storage outage sim | Temporarily rename media_volume mount target or revoke S3 creds for 5 min, upload a recording | Structured error `{code, retryable:true}`; `/api/health/overview` shows `object_storage: unavailable` while `/api/health/ready` stays **200**. See row 7.13 for the full drill. **NB:** the reconcile sweep *flags* missing objects (`recording_error=object_missing`) — it does **not** repair them; recovery is a dead-letter replay or a per-call Retry. | |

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
| 4.1a | [ ] Restore storage isolation | On the restore instance, **`RECORDINGS_S3_BUCKET` MUST be unset or point at a scratch bucket** before anything starts | The restored instance cannot see the production bucket. **This is the storage twin of the blank-carrier-creds rule and was previously missing: a restored production database pointed at the production bucket will run `purge_expired_recordings` and DELETE REAL RECORDINGS.** | env dump |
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

---

### 6. Live telephony

> ⚠️ **SAFETY INVERSION.** This is the ONLY section run with real carrier credentials and
> `outbound_calls` ENABLED. Run it second-to-last. **Row 6.14 is mandatory** — the section is
> not complete until the safety posture is restored.
>
> Only the two numbers approved in row 0.6 may be dialed.

| # | Check | Expected | Evidence |
|---|-------|----------|----------|
| 6.1 | [ ] Outbound — Twilio | `provider:twilio` + `outbound_calls` on; dial test number A. Connects, agent greets, `CallLog.provider="twilio"` | Twilio Call SID (`CA…`) + `CallLog.id` + start/end UTC + `X-Request-ID` |
| 6.2 | [ ] Outbound — Telnyx | Same with `provider:telnyx` (twilio off); `CallLog.provider="telnyx"` | Telnyx call id + CallLog id + UTC + correlation id |
| 6.3 | [ ] Inbound — Twilio | Dial the staging Twilio number from A. TwiML served, agent answers, lead matched or created | Call SID + relay log excerpt |
| 6.4 | [ ] Inbound — Telnyx | Same on the Telnyx number | Call SID + log excerpt |
| 6.5 | [ ] Realtime session health | `docker compose … logs -f fastapi_relay` during 6.1: WS opens, session created, tool-call frames, clean close, no reconnect storm | log excerpt with correlation id |
| 6.6 | [ ] Barge-in / interruption | Speak over the agent mid-sentence, twice. Agent yields promptly; no double-speak; transcript records the interruption | audio + transcript excerpt |
| 6.7 | [ ] Voicemail / AMD | Dial a number that goes to voicemail. Detected; configured behaviour runs; `CallLog.outcome` reflects it | Call SID + outcome |
| 6.8 | [ ] Busy | Dial a line already in use. `busy` outcome; a retry is **scheduled**, not immediate | CallLog + scheduled retry row |
| 6.9 | [ ] No-answer retry sequence | Let a call ring out; wait for the cadence. Retry at the configured interval, respects quiet hours and max attempts, **no duplicate dial** | two CallLog rows + beat log |
| 6.10 | [ ] Provider failure | Mid-test, invalidate a provider (flip `provider:*` off or bad creds) and start a call. Structured `{code, retryable}`; no crash, no infinite retry; DeadLetter row visible at `/ops/dead-letters`; UI shows a safe message | error payload + DeadLetter id |
| 6.11 | [ ] Emergency stop under load | With a call live, engage the stop from `/ops/flags`. New dials stop within seconds; the in-flight call is not severed abruptly | timestamps + AuditLog id |
| 6.12 | [ ] Recording captured + verified | For 6.1 and 6.2: `recording_status` reaches `verified`, `recording_sha256` non-empty, playback works at `/calls/<id>` | CallLog ids + player screenshot |
| 6.13 | [ ] Signed-URL scoping *(only if `RECORDINGS_S3_SIGNED_URLS=true`)* | Copy a minted URL: (a) open logged-out before TTL → plays (the TTL **is** the control); (b) after TTL → `AccessDenied`; (c) request another tenant's call id → **404 from the API, no URL ever minted** | three curl outputs |
| 6.14 | [ ] **RESTORE SAFETY POSTURE** | Re-disable `outbound_calls` and every `provider:*`. **Mandatory — the section fails if this is skipped.** | AuditLog ids |

### 7. Booking, compliance and lifecycle

| # | Check | Expected | Evidence |
|---|-------|----------|----------|
| 7.1 | [ ] Book via voice tool during 6.1 | `SlotHold` → exactly one confirmed `Appointment`; advisory lock visible in logs | Appointment id + call SID |
| 7.2 | [ ] Confirmation delivered | Email and/or SMS received; `Message` row `delivered` | message id + screenshot of the received message |
| 7.3 | [ ] Reschedule via the public link | Old slot released, new time set, calendar updated, **one** confirmation not two | before/after screenshots + Appointment id |
| 7.4 | [ ] Reschedule via voice | The same appointment is **updated**, not duplicated | Appointment id + call SID |
| 7.5 | [ ] Double-book race | Two concurrent `fn:book` for one slot → exactly one confirmed, the other gets a clean "slot taken", no orphan hold | both responses + SlotHold rows |
| 7.6 | [ ] Reminder fires once | Sent at the configured lead time; **no duplicate on the next tick** | message ids + beat log |
| 7.7 | [ ] DNC — inbound opt-out | Reply STOP, then attempt a call and an SMS → suppressed, blocked at the compliance gate, reason logged. **Flag flips must not bypass it** | suppression row + blocked-attempt log |
| 7.8 | [ ] DNC — pre-call check | Suppress a number at `/ops/suppression`, then start a call → refused **before** any carrier API call | API response + carrier console showing **no** call created |
| 7.9 | [ ] Quiet hours | An outbound outside the window is deferred, not dialed | scheduler log + absence of a CallLog |
| 7.10 | [ ] Recording/consent notice | Spoken before recording begins, per tenant config | recording timestamp |
| 7.11 | [ ] Retention purge | Backdate `recording_expires_at`, run `purge_expired_recordings` → object gone from the bucket, `recording_status=expired`, `recording_deleted_at` set, **the CallLog row and transcript retained** | before/after object listing + CallLog JSON |
| 7.12 | [ ] Lifecycle safety net | A bucket rule exists on `recordings/` with expiration = `RECORDING_RETENTION_DAYS + 7`; versioning off (or noncurrent expiry ≤1 day) | provider console screenshot |
| 7.13 | [ ] Storage outage → recovery | Revoke the bucket token for 5 min during a call → recording `failed` + retryable; `/api/health/overview` shows `object_storage: unavailable`; **`/api/health/ready` stays 200**. Restore the token, then recover via `/ops/dead-letters` replay or the per-call **Retry ingestion** → reaches `verified` | health JSON before/after + DeadLetter id + final status |
| 7.14 | [ ] Cross-environment isolation | The staging bucket token cannot list or read the production bucket | `AccessDenied` output |
| 7.15 | [ ] Operator surfaces work end to end | Walk `/ops/health`, `/ops/flags`, `/ops/dead-letters`, `/ops/suppression`, `/ops/idempotency`, `/calls/<id>` as staff | screenshots + the API response backing each |

---

## Evidence format

Evidence lives at `docs/reports/certification/<full-40-char-SHA>/`:

```
README.md                     ← the filled copy of this template
evidence/<section>.<row>-<slug>.<ext>    e.g. evidence/6.1-twilio-outbound.json
evidence/index.csv            row,type,path_or_url,captured_at_utc,captured_by
failures.md                   per red row: symptom, root cause, fix SHA, re-test row, new evidence
```

**What counts, by row type:**

| Type | Required |
|---|---|
| Telephony | Carrier Call SID **and** `CallLog.id` **and** UTC start/end **and** `X-Request-ID`. All four — a screenshot alone is not evidence. |
| UI | PNG with the browser clock visible, **plus** the API response JSON backing it. |
| Backend / log | ≤40 lines containing the correlation id. |
| CI | Full run URL **plus** the artifact name. |
| Storage | Object key + sha256. **Never the signed URL** — it is a bearer credential until it expires. |

**Redaction gate (extends 5.4).** Before sign-off:
```
grep -rE '\+1[0-9]{10}|enc:v2:|X-Amz-Signature|Bearer ' docs/reports/certification/<TAG>/
```
must return nothing. Phone numbers appear as last-4 only.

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
| backend image digest | `sha256:` |
| frontend image digest | `sha256:` |
| nginx image digest | `sha256:` |
| Storage bucket + region | |
| Carrier numbers used (last-4 only) | |
| Certified by (name) | |
| Date | |
| Decision (APPROVE / REJECT) | |
| Waived rows + each waiver's expiry | |

**Image digests, not just the tag:** a tag can be re-pushed to point at different bytes; a
digest cannot. What was certified must be identifiable later.

**The certifier must not be the developer who wrote the change.** Waived rows require CTO
initials and an explicit expiry date — a waiver with no expiry is a permanent hole.
