# Roadmap Gap Analysis — Codebase vs. Combined Development Roadmap (Phases 3–9)

**Source roadmap:** `AI_Calling_Platform_Combined_Development_Roadmap.md` (25 July 2026)
**Audited tree:** branch `fix/phase1b-merge-audit-fixes`, HEAD `2a19de3`
**Method:** exhaustive full-coverage audit: 17 file-group readers over every backend (.py) and frontend (src) file (~40k lines), 8 per-phase verifiers checking every requirement bullet, adversarial reconciliation, then a gap-fill pass over every remaining non-code artifact plus two-reviewer adversarial refutation of every claimed defect.

**Coverage notes — now full repository coverage.** The first pass read all 209 backend `.py` files and all 43 `frontend/src` files in full. The gap-fill pass closed the three remaining holes:

- **`backend/knowledge/*.md`** — the live production system prompt (`agent_prompt_realestate.md`, 274 lines / 19.4 KB, loaded verbatim by `voice/agent.py _default_prompt()`), plus `faq.md` and `compliance.md`, read end to end (see [The live system prompt vs the code](#the-live-system-prompt-vs-the-code)).
- **Backend non-Python config** — `requirements.txt`, `.coveragerc`, `Dockerfile`, `.env.example`.
- **All 45 files under `docs/`** — read in full, not sampled (see [Documentation drift and first-party claims](#documentation-drift-and-first-party-claims)).
- **Frontend build/CI config** — `frontend/package.json`, `vite`/`tsconfig` setup, `.github/workflows/ci.yml` frontend job.

Code and tests use an internal phase numbering (Phase 1a–2M, Tiers, T0.x/P1.x) that does not map 1:1 onto the roadmap's P3–P9 IDs, so every verdict is a code-level mapping, not a label match.

**Legend:** ✅ IMPLEMENTED · 🟡 PARTIAL · ❌ MISSING

---

## Executive summary

61 roadmap tasks audited. **0 fully implemented, 46 partial, 15 missing.**

| Phase | ✅ | 🟡 | ❌ | One-line verdict |
|---|---|---|---|---|
| Phase 3 — Operational dashboard & Phase 2 remainder (10 tasks) | 0 | 9 | 1 | Backend primitives are largely built (flags, suppression, health, DLQ capture, logs, recording lifecycle, S3 scaffold) but there is **almost zero operator UI**, scans are report-only, and staging certification is entirely unexecuted. |
| Phase 4 — Lead intelligence, memory, custom questions (21 tasks) | 0 | 13 | 8 | **No Phase-4 data model exists** (no LeadFact, memory timeline, AIQuestion, CallQuestionAnswer); lead data is mutable columns that are destructively overwritten; only prompt-level and per-lead-script analogues exist. |
| Phase 5 — Dynamic prompt & call plan (8 tasks) | 0 | 7 | 1 | Whole-prompt versioning + weighted A/B and a per-lead call script exist, but there is no component split, no stage engine, and `script_for_dial` reuses saved scripts instead of generating fresh plans. |
| Phase 6 — Safe self-learning (8 tasks) | 0 | 5 | 3 | Real per-call QA (`CallAnalysis`, 7 rules + LLM score) and a genuine offline evaluator exist; no proposals, no clustering, no canary machinery, and the production hallucination check is transcript-only. |
| Phase 7 — Natural conversations (6 tasks) | 0 | 6 | 0 | Runtime is carrier ConversationRelay **text** (realtime audio bridge removed); prompt-level conversation smarts are real, but no carrier adapters, voice-behavior config, objection library, or NBA engine. |
| Phase 8 — Knowledge & RAG (4 tasks) | 0 | 2 | 2 | Solid ingestion pipeline and pure in-Python cosine retrieval; no approval lifecycle, no hybrid retrieval/rerank, no conflict detection, no freshness monitoring. |
| Phase 9 — Testing & measurement (4 tasks) | 0 | 4 | 0 | Strongest area: substantial isolation/e2e/eval suites plus a working dashboard; missing scenario breadth, canary calls, cost metrics, and dashboard filters. |

**Effect of the gap-fill pass on these counts: none.** The full-repository sweep (knowledge prompts, backend config, all 45 `docs/` files, frontend build/CI) added a large amount of *evidence* but changed **zero of the 61 task verdicts**. The counts above still read **0 implemented / 46 partial / 15 missing**. Reasoning, task by task where new evidence landed:

- **P5-01, P5-02, P5-04, P5-05, P5-07, P7-04, P7-05** — the prompt findings are all *corroborating*. They confirm the prompt is a hand-written monolith with prose flows and no stage/checklist/objection machinery, which is exactly why these were already 🟡/❌. Four newly found prompt-vs-code contradictions (business hours, inverted "context above", the greeting collision, `lookup_current_info`) are new *defects inside an already-partial* task, not new capability.
- **P8-01** — `faq.md` is confirmed as the real source `_kb_facts()` inlines, but only for tenants ingested via `manage.py ingest_knowledge --defaults`; dashboard and onboarding rebuilds pass `include_default_files=False`, so those tenants silently get an empty Approved-facts block. This *deepens* the existing 🟡 (there is still no approval lifecycle) without changing it.
- **P9-03** — confirming that **no frontend test runner exists at all** does not move P9-03, whose requirements are about *call* test coverage (backend). It is recorded below and in the Phase 9 preamble as a standing gap.
- **P3-10** — the exact checkbox/evidence counts (28 rows, 0 ticked, 28 blank evidence cells, 5 blank sign-off fields) confirm the existing ❌ MISSING rather than altering it.
- **P3-09, P3-08, P3-01** — Dockerfile/`requirements.txt`/`.coveragerc` findings add supply-chain and coverage-integrity evidence but do not satisfy or invalidate any requirement bullet.

Four previously-listed cross-cutting defects **were refuted** by the adversarial pass (see [Claims that did not survive verification](#claims-that-did-not-survive-verification)). None of them backed a task verdict, so no counts move on that account either.

---

## Phase 3 — Operational Dashboard and Remaining Phase 2 Work

The overwhelming Phase 3 gap is unchanged: **the React dashboard has no page for any operational control.** No UI exists for feature flags/emergency stop, number suppression, system health detail, or the dead-letter queue. Existing pages: Admin (AI providers/tenants/audit cards), Logs, LiveCalls, Settings, Prompts, TestAgent, Overview, Leads/LeadDetail/Bin, Appointments, Calendar, auth and public pages (16 page components in `frontend/src/pages`, all routed in `App.tsx`).

⚠ **Frontend build/CI constraint on all of the above:** the frontend has **no test runner installed and zero test files** — CI runs `tsc -b && vite build` and nothing else (see the [Phase 9 preamble](#phase-9--testing-measurement-and-production-certification)). Every operator page listed as missing here would therefore ship unverified beyond type-checking. Treat "add vitest + @testing-library/react" as a Sprint-1 line item, not a Phase-9 one, because Phase 3 is where the untested surface area is created.

⚠ **Documentation contradiction:** `PARKED_MODULE_INVENTORY.md`/`.yaml` and `ARCHITECTURE_CURRENT.md` §18 still record four of these pages (`LiveCalls.tsx`, `Logs.tsx`, `Prompts.tsx`, `Bin.tsx`) as removed / `ABSENT_FROM_TREE`. All four exist and are routed. See [Documentation drift and first-party claims](#documentation-drift-and-first-party-claims).

### P3-01 Complete Shared Idempotency Adoption — ✅ DONE

> **Re-verified 2026-07-27 against the code.** The 🟡 PARTIAL verdict this section previously carried was written before the migration landed and had gone stale — it cited `crm/tasks.py:161-166` as the Calendar guard, but that code no longer lives there. Both target operations are now on the shared ledger.

`calendar:create` and `usage:record` both go through `idempotency.acquire`. `google_calendar.ensure_event` is now THE single Calendar create path, and consolidating onto it also fixed two real defects: the two reconcilers never checked the `calendar_writes` kill switch, and `scheduler._reconcile_calendar` had no row lock at all.

| Requirement | Verdict | Evidence |
|---|---|---|
| Use deterministic keys for Calendar event creation and usage/billing events. | ✅ | `calendar:create` → `t{tid}:a{appt_pk}` (`backend/crm/services/google_calendar.py:498-502`); `usage:record` → `t{tid}:{kind}:{external_ref}` (`backend/tenants/usage.py:38-43`). Both call `crm/services/idempotency.acquire`. |
| Detect the same key with a different payload and return a conflict. | ✅ | Conflict clause `backend/crm/services/idempotency.py:126-127`; both target sites pass a `req_hash` (`_calendar_req_hash` at `google_calendar.py:425-441`, identity-only by design so a pre-push reschedule cannot conflict forever; usage hashes the metered quantity). The four sites that deliberately omit a hash are argued per-operation at `idempotency.py:36-52`. |
| Persist completed result references and controlled retry status. | ✅ | `mark_succeeded` stores `result_type`/`result_id`/payload (`idempotency.py:159-176`) — the Google event id rides in the payload because `result_id` is `max_length=40`. Controlled re-entry is a compare-and-swap on `updated_at` (`idempotency.py:148-156`). A failed usage write now releases its claim as `FAILED_RETRYABLE` instead of stranding it `PROCESSING` (`tenants/usage.py:56-73`). |
| Retain existing unique constraints and row-lock protections as secondary safeguards. | ✅ | `uniq_idempotency_operation_key` (`crm/models.py:697`), `uniq_usage_external_ref` (`tenants/models.py`), `select_for_update` via `_locked_appointment` (`google_calendar.py:572-577`), stable Google `requestId` (`google_calendar.py:385-393`), booked-slot unique constraint (`crm/migrations/0022`). |
| Expose all high-risk operations through one audit ledger. | ✅ | Seven operations write `IdempotencyRecord` — the original six plus `extract:call` (P4-08). Staff API `GET /api/admin/idempotency` (`tenants/admin_views.py:512-600`) and the `/ops/idempotency` page. ⚠ **Known deferred:** the Stripe webhook (`api/billing.py:89-141`) has no `event["id"]` dedup and is not on the ledger — a real money-path gap, tracked outside P3-01. |
| Acceptance: Concurrent duplicate tasks create one Calendar event. | ✅ | `test_9_concurrent_calendar_create_makes_one_event` (`api/tests/test_concurrency.py:136-174`) — two barrier-released threads, asserts one real insert and exactly one SUCCEEDED `calendar:create` row. |
| Acceptance: Concurrent duplicate usage events create one usage record. | ✅ | `test_11_concurrent_usage_record_writes_one_ledger_row` (`test_concurrency.py:206-215`) asserts one `UsageRecord` **and** one ledger row; `test_8` covers the retry path. ⚠ The earlier caveat about ref-less SMS/email callers is resolved — they now pass real `external_ref`s (`crm/tasks.py:79,121`, `api/views.py:1632`). |
| Acceptance: All protected operation types are visible in the idempotency audit trail. | ✅ | `ProtectedOperationsTests` (`api/tests/test_idempotency_adoption.py`) drives all seven and asserts set equality; the same set pins the API's `protected_operations`. The frontend's `OP_LABEL` is pinned by `frontend/src/pages/ops/Idempotency.test.tsx`, so an unlabeled new operation fails CI. |
| Acceptance: Automated concurrency and replay tests pass. | ✅ | Verified against **PostgreSQL 18.4**, not just CI — see the run note below. Replay is covered by `test_10_replay_after_success_has_no_side_effect`. ⚠ `TrueConcurrencyTests` is `@skipUnless(postgres)` (`test_concurrency.py:72`) and this project defaults to SQLite, so **a green local run without `DATABASE_URL` proves nothing about concurrency** — it silently skips all 7 threaded tests. |

### P3-02 Feature Flags and Emergency Controls Dashboard — 🟡 PARTIAL

The backend is essentially complete — resolver with precedence/rollout (`tenants/flags.py`), audited staff API `GET/POST /api/admin/flags`, `emergency_stop` and all kill-switch keys enforced at chokepoints — but there is **no dashboard at all**: `frontend/src` has no flags page, route, or API client method. Biggest remaining work: build the staff UI with confirmation, reason capture, change history and red warning states.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Manage global, environment, tenant, user and percentage-rollout flags. | 🟡 | Resolver supports all five scopes (`backend/tenants/flags.py:54-108`); staff API upserts global/env/tenant/rollout (`tenants/admin_views.py:98-136`) but **not user scope**; no UI (grep `flag` in `frontend/src` matches only lead-quality flags). **Gap:** add user-scope to the API and build the management dashboard. |
| Include emergency stop, outbound calls, SMS, email, recordings, KB ingestion, provider dispatch and Calendar writes. | ✅ | Known keys incl. `emergency_stop`, `outbound_calls`, `messaging`, `calendar_writes`, `recording_ingestion`/`downloads`, `kb_ingestion`, `provider:*` (`flags.py:26-29`); enforced at consent gates/dispatch/webhooks (`api/tests/test_feature_flags.py`). ⚠ **Reconciler caveat:** SMS and email collapse into a single `messaging` key — both `can_sms` and `can_email` gate on it (`crm/utils/consent.py:92,121`) — so they cannot be stopped independently as the bullet enumerates. |
| Require confirmation and a written reason for high-impact changes. | 🟡 | Optional `note` field on POST (`admin_views.py:125`) stored and audited; nothing requires it and there is no confirmation flow anywhere. **Gap:** enforce a required reason plus typed/confirmed flow for high-impact keys (UI + server validation). |
| Show who changed a flag, when it changed and its current scope. | 🟡 | `GET /api/admin/flags` returns scope fields and `updated_at` (`admin_views.py:129-136`); the actor is only in `AuditLog` rows (`flags.py:123-126`), not joined to the flag, and no UI displays any of it. **Gap:** surface last-changed-by alongside each flag and display it in a dashboard. |
| Use clear red warning states for platform-wide stops. | ❌ | Searched `frontend/src` for `flag`, `emergency`, `stop` — no feature-flag UI exists (`App.tsx` routes: no flags page; `Admin.tsx` has only AI providers/tenants/audit cards). **Gap:** build the flags dashboard with prominent warning treatment for `emergency_stop`/global kills. |
| Audit every write and prevent tenant admins from changing platform-wide flags. | ✅ | `set_flag` writes AuditLog `flag.set` on every flip (`flags.py:118-126`); endpoint is `IsAdminUser` (staff-only); `test_non_staff_cannot_flip_flags` (`api/tests/test_feature_flags.py:196-200`). |

### P3-03 Platform-Wide Number Suppression Dashboard — 🟡 PARTIAL

Hash-only add/remove exists via the audited staff endpoint `POST/DELETE /api/admin/suppress-number` and consent gates block suppressed numbers for calls and SMS, but there is no search/list endpoint, no creator field, no confirmation flow, and no frontend UI. Additionally **`is_suppressed` filters by tenant, so a platform-wide (tenant=NULL) row does not actually block tenant traffic.** Biggest remaining work: list/search API + dashboard UI and true global enforcement.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Add, remove and search suppressed numbers through secure hashing. | 🟡 | `POST/DELETE /api/admin/suppress-number` stores only sha256 `phone_hash` (`tenants/admin_views.py:141-170`, `tenants/urls.py:74`); no GET/list/search endpoint routed anywhere and no frontend page. **Gap:** add a search/list endpoint (by hash of an entered number) and the dashboard UI. |
| Store reason, creator and creation date. | 🟡 | `SuppressedNumber` has `reason` and `created_at` (`backend/crm/models.py:290-293`); no `created_by`/creator field — the actor exists only in the separate AuditLog entry. **Gap:** add a creator field (or join audit actor) to the suppression row. |
| Prevent suppressed numbers from being called or messaged by any tenant. | 🟡 | `can_call`/`can_sms` check `SuppressedNumber.is_suppressed` (`crm/utils/consent.py:74,107`), but `is_suppressed(phone, tenant=t)` filters `tenant=t` (`models.py:312-314`), so a platform-wide row with `tenant=NULL` never matches a tenant-scoped check. **Gap:** make the gate also match tenant-NULL (global) suppression rows. |
| Require confirmation before removal. | ❌ | DELETE deletes immediately with no confirm token (`admin_views.py:159-162`); no UI exists to host a confirmation (searched `frontend/src` for `suppress` — no matches). **Gap:** build removal flow with explicit confirmation. |
| Audit every create and delete action. | ✅ | `audit.log('number.suppress'/'number.unsuppress')` on both paths with hash prefix only (`admin_views.py:161,168`); covered by `test_suppress_number_add_and_remove` (`test_feature_flags.py:183-194`). |
| Never display raw stored numbers when only hashes are retained. | ✅ | Raw number is never persisted (model stores `phone_hash` only, `crm/models.py:286-291`); audit records `hash[:12]`; `__str__` prints hash prefix (`models.py:304-305`). |

### P3-04 System Health Dashboard — 🟡 PARTIAL

Backend health endpoints exist (`/api/health/live`, `/ready`, `/dependencies`, `/workers`, plus `/api/meta` with SHA/env/build time) covering DB, Redis and Celery with staff-gated detail, but there are no checks for object storage, telephony providers, OpenAI, Google Calendar or the relay in one view, no Healthy/Degraded/Unavailable/Unknown state model, and no frontend dashboard — only a tiny Live/Offline chip. Biggest remaining work: the operator-facing health page and the missing dependency probes.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Display Django API, FastAPI relay, PostgreSQL, Redis, Celery worker, Celery Beat, object storage, telephony providers, OpenAI and Google Calendar status. | 🟡 | Backend checks DB/Redis/Celery workers only (`backend/api/views.py:136-242`); no beat/storage/telephony/OpenAI/GCal/relay checks. Frontend shows only an API-reachable chip (`components/SystemStatus.tsx`); no health page in `App.tsx` routes. **Gap:** add the missing dependency probes and build a health dashboard page that displays them. |
| Display build SHA, environment, deployment time and release version. | 🟡 | `GET /api/meta` returns service/environment/git_sha/build_time (`api/views.py:121-133`); nothing in `frontend/src` displays it (`VITE_GIT_SHA` is used only for the Sentry release in `lib/monitoring.ts`). **Gap:** show release identity in the dashboard UI. |
| Use Healthy, Degraded, Unavailable and Unknown states. | ❌ | Grepped backend and frontend for degraded/unavailable/unknown state handling — health endpoints return booleans only (healthy/ready true-false, `views.py:164-242`). **Gap:** introduce the four-state model per component. |
| Show safe messages only; never expose stack traces or secrets. | ✅ | Dependency failures report only the exception class name (`type(exc).__name__`, `api/views.py:144,159,203`); no tracebacks or secrets in any health payload. |
| Restrict detailed dependency information to staff. | ✅ | `health_dependencies` returns 403 for non-staff (`api/views.py:181-182`); worker hostnames returned only when `request.user.is_staff` (`views.py:236-239`). |

### P3-05 Dead-Letter Queue Dashboard — 🟡 PARTIAL

Dead-letter capture works (`DeadLetter` model, task-failure signal, read-only Django admin with filters, `replay_dead_letters` management command), but none of it is exposed as staff REST endpoints or a dashboard, replay/discard write **no audit entries**, and there is no typed confirmation. Biggest remaining work: the entire REST + UI surface with audited, confirmed replay/discard.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create staff-only REST endpoints for listing, filtering, reviewing, replaying and discarding dead-letter records. | ❌ | Grepped `DeadLetter`, `dead_letter` across backend: only `crm/models.py`, read-only admin (`crm/admin.py:313-326`), and the management command — nothing in `api/urls.py` or `tenants/urls.py` routes any dead-letter endpoint. **Gap:** build the staff REST API (list/filter/replay/discard). |
| Filter by tenant, task, date, status and error category. | 🟡 | Django admin offers `list_filter` status/task_name/tenant, search on error fields, `date_hierarchy` (`crm/admin.py:318-322`); command supports `--task`/`--id` (`replay_dead_letters.py:24-38`). Not available via REST/UI. **Gap:** expose these filters through the REST endpoints and dashboard. |
| Show safe error details and replay results. | 🟡 | Admin shows `error_code`/`correlation_id`/`replayed_at`; command prints replay outcomes to stdout (`crm/management/commands/replay_dead_letters.py:40-79`); no API/UI surface for either. **Gap:** return redacted error detail and replay results from the API/UI. |
| Require typed confirmation for bulk replay or discard. | ❌ | `replay_dead_letters` has no confirmation of any kind — `--discard` acts immediately (`replay_dead_letters.py:53-58`); no bulk-confirm flow exists anywhere. **Gap:** add typed confirmation for bulk operations. |
| Audit every replay, discard and review action. | ❌ | `replay_dead_letters.py` writes no AuditLog (only stdout + status field updates); grepped `audit.log` in the command and admin — none. Docstring in `crm/admin.py:315-317` claims "authorized, logged" but no audit write exists. **Gap:** write AuditLog entries for replay/discard/review. |

### P3-06 System, Activity and Call Logs Interface — 🟡 PARTIAL

A real Logs page exists (`frontend/src/pages/Logs.tsx`: system/activity/calls tabs, search, severity, time window, staff all-tenants scope) backed by `/api/logs/*` with strong redaction, but the richer filters, correlation-ID call tracing, a call lifecycle timeline, and log CSV export are absent. Biggest remaining work: correlation-based tracing and the extended filter set.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Filter by tenant, lead, call, provider, correlation ID, error category, severity, user, webhook type and date range. | 🟡 | Implemented: `q` search, severity level, call status/disposition, `since_hours`, staff `scope=all` + `tenant_id` (`backend/api/log_views.py:85-228`; `Logs.tsx:112-151`). Missing: lead/call/provider/correlation/error-category/user/webhook-type filters and a real date range. **Gap:** add the remaining filter params to the API and UI. |
| Follow one call across Django, relay and Celery using correlation IDs. | ❌ | `SystemLog.correlation_id` exists (`tenants/models.py:371`) but `log_views.py` never exposes or filters it (grep `correlation` in `log_views.py`: none), and no trace view exists in the frontend. **Gap:** expose correlation_id in log rows and build a cross-service trace view. |
| Show a call lifecycle timeline. | ❌ | `Logs.tsx` renders flat tables only; grep `timeline` in `frontend/src` matches only the lead.timeline text field (`LeadDetail.tsx:272`). No lifecycle/timeline component. **Gap:** build a per-call lifecycle timeline (dial → webhook → recording → post-call). |
| Support safe CSV export. | 🟡 | `/api/exports` streams leads/appointments/calls CSV (`api/dashboard_views.py:145-195`); UI export button exists only for leads (`Overview.tsx:282-307`). No export of the system/activity log views. **Gap:** add CSV export for the log tables from the Logs page. |
| Preserve redaction of phones, emails, tokens and secrets. | ✅ | Logging filter masks phones, emails, bearer/authorization values and secret key=value pairs (`crm/utils/log_redaction.py:20-31`, wired in `settings.LOGGING`); tracebacks staff-gated in the API (`log_views.py:106-107`; `test_logs.py:51-58`). |

### P3-07 Recording Lifecycle Visibility — 🟡 PARTIAL

The full lifecycle exists in the backend (pending/stored/verified/failed/expired/deleted with sha256 verification, retention expiry and purge), and the UI shows explicit pending/failed/none/player states — but verified/expired/deleted are not distinguished in the UI, failure reasons, retention expiry and provider are not surfaced, and there is no operator retry or audited manual deletion. Biggest remaining work: expose lifecycle detail in API rows and add retry/delete actions.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Display Pending, Stored, Verified, Failed, Expired and Deleted states. | 🟡 | All six states modeled (`crm/models.py:338-348`) and `recording_status` exposed in call rows (`log_views.py:221`); UI renders only pending/failed/player/none (`RecordingPlayer.tsx:180-206`) — stored/verified/expired/deleted collapse into generic states. **Gap:** render the remaining states distinctly in the UI. |
| Show safe failure reasons and verification status. | 🟡 | Backend records failure via `mark_failed` error codes and verified status (`voice/recording.py:294,330-354`), but API rows carry no failure reason or verified flag; UI shows only a generic "Recording failed" banner (`RecordingPlayer.tsx:189-194`). **Gap:** expose safe failure reason + verification status in the API and UI. |
| Allow authorised retry for failed recording ingestion. | ❌ | No retry endpoint in `api/urls.py` (only webhooks + `calls/<pk>/recording`); recording tasks have automatic Celery retries (`voice/recording.py:215-225`) but no operator-triggered retry surface. **Gap:** add a staff/tenant-admin retry endpoint and button for failed ingestion. |
| Show retention expiry and source provider. | 🟡 | `recording_expires_at` stamped at store time and provider stored on CallLog (`crm/models.py:326,356`; `test_pipeline.py:1579`), but neither field is returned by `log_views.call_logs` (`log_views.py:210-226`) nor shown in any component. **Gap:** expose expiry + provider in call rows and display them. |
| Allow authorised deletion with confirmation and audit logging. | ❌ | Only the automated retention purge deletes audio (`voice/recording.py:365-397`); grep for a manual recording-delete endpoint/audit across `backend/api` — none exists, and no UI delete control. **Gap:** add a confirmed, audited manual deletion endpoint and UI. |

### P3-08 Real Object Storage Deployment — 🟡 PARTIAL

An opt-in S3 path exists (`RECORDINGS_S3_BUCKET` switches `STORAGES` to private-ACL S3Storage with prod boot validation), integrity is sha256-verified after store, and retention purge plus a `STORAGE_OUTAGE` runbook exist — but django-storages/boto3 are **deliberately not installed**, downloads are Django-streamed rather than signed URLs, and health checks do not cover storage. Biggest remaining work: actually installing/deploying the object store and adding a storage health probe.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Add django-storages and the selected provider SDK. | 🟡 | Settings import storages and configure S3Storage when `RECORDINGS_S3_BUCKET` is set (`config/settings.py:176-196`), but the package is deliberately NOT in requirements.txt (`settings.py:174-175`; grep `storages`, `boto3` in backend requirements: none). **Gap:** add `django-storages[s3]`/boto3 to requirements and deploy with a real bucket. |
| Use separate development, staging and production storage settings. | 🟡 | Env-driven: local disk default for dev, S3 via `RECORDINGS_S3_BUCKET`/`REGION`/`ENDPOINT` per environment; `validate_production_config` refuses local media in prod without `ALLOW_LOCAL_MEDIA` ack (`settings.py:200-206`; `test_config_validation.py`). **Gap:** no committed staging/production storage configuration; the S3 path has never been exercised in a deployed environment. |
| Use private buckets and signed download URLs. | 🟡 | `default_acl` "private" and `file_overwrite` False in the S3 options (`settings.py:194-195`); downloads are served through the authenticated Django streaming view (`api/views.call_recording` with Range support), not signed URLs. **Gap:** serve recordings via time-limited signed URLs (or document the authed-proxy choice as equivalent). |
| Configure retention and lifecycle deletion. | ✅ | `RECORDING_RETENTION_DAYS` (`settings.py:171`); expiry stamped at store time (`voice/recording.py:330-335`); purge task deletes files past expiry, flipping status to expired (`voice/recording.py:365-397`; `test_pipeline.py:1644-1654`). |
| Verify object integrity after upload. | ✅ | sha256 computed while streaming the download, then stored bytes re-read and compared to the expected digest — mismatch marks the recording failed (`voice/recording.py:302,330-354`). |
| Add storage health checks and recovery documentation. | 🟡 | `docs/operations/STORAGE_OUTAGE.md` exists; health endpoints check only DB/Redis/Celery (`api/views.py:136-242`) — no object-storage probe. **Gap:** add a storage read/write check to `/api/health/dependencies`. |

### P3-09 Make Security Scans Release-Blocking — 🟡 PARTIAL

All three scans run in `release.yml` (pip-audit, npm audit, trivy on every image) and production deploys sit behind a GitHub Environment approval, but **every scan is explicitly report-only** (`|| true`, trivy `exit-code: "0"`), there is no exception/waiver mechanism, and no reports are attached to runs. Biggest remaining work: flip the scans to blocking with an expiring-exception process and report artifacts.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Block critical vulnerabilities. | ❌ | pip-audit runs with `\|\| true` (`release.yml:26`), npm audit with `\|\| true` (`:32`), trivy with `exit-code: "0"` and a comment "report-only initially" (`:61-66`) — nothing can fail the pipeline. **Gap:** remove the suppressions so CRITICAL findings fail the release. |
| Block high vulnerabilities unless an approved, expiring exception exists. | ❌ | Searched `.github/workflows` and repo for any waiver/exception/allowlist mechanism (trivyignore, audit exceptions) — none exists. **Gap:** add an expiring, approved exception file consumed by the scan steps. |
| Return non-zero exit codes from required audit and container scan steps. | ❌ | Exit codes explicitly suppressed in all three scan steps (`release.yml:26,32,66`). **Gap:** make the steps exit non-zero on findings at the agreed severities. |
| Attach clear reports to failed workflow runs. | ❌ | No upload-artifact or SARIF upload steps in `release.yml`/`ci.yml` — scan output exists only in the job log. **Gap:** upload scan reports (artifact or SARIF to code scanning) on every run. |
| Require all mandatory checks before production approval. | 🟡 | Production deploy waits on staging job + GitHub Environment required-reviewers approval (`deploy.yml:65-70`), and release build needs dependency-audit (`release.yml:36`) — but since scans never fail, they are not effective mandatory checks. **Gap:** tie the approval gate to genuinely blocking scan checks. |

### P3-10 Complete Live Staging Certification — ❌ MISSING

The certification plan (`docs/operations/STAGING_CERTIFICATION.md`, 90 lines) is thorough but **entirely unexecuted**. Exact counts, verified during the gap-fill pass: **28 checkbox rows across 5 sections (1. Infrastructure 7 · 2. Duplicate safety 5 · 3. Security 7 · 4. Recovery drills 5 · 5. Observability 4); 0 ticked, 28 still `[ ]`; 28 of 28 Evidence cells empty; 5 of 5 sign-off fields blank** (Candidate SHA, Certified by, Date, Decision, Notes/waived items). No certification evidence document exists anywhere in `docs/`. Biggest remaining work: run the whole plan against a real staging environment and record the evidence. ⚠ **Reconciler caveat:** the plan's five sections cover only infra restarts, duplicate safety, security, recovery drills and observability (`STAGING_CERTIFICATION.md:19-65`) — there are **no live-call telephony or booking/reschedule/DNC scenario rows at all**, so the plan itself must be extended before it can satisfy this task.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Test Twilio, Telnyx, inbound, outbound, Realtime, interruption, voicemail, busy/no-answer retry and provider failure. | ❌ | `STAGING_CERTIFICATION.md` rows are all `[ ]` with empty Evidence columns (and per the reconciler, the plan contains no telephony scenario rows in the first place); searched `docs/` (incl. `docs/reports/`) for any executed cert or live-call evidence — only Phase 1/2 completion reports exist. **Gap:** execute the live telephony scenarios on staging and record call IDs/evidence. |
| Test booking, rescheduling, confirmations, DNC, recording verification, worker recovery, dead-letter replay, backup restore and rollback. | ❌ | Plan sections 2 (duplicate safety) and 4 (recovery drills: backup restore 4.1, dead-letter replay 4.3) exist as unchecked checklist rows (`STAGING_CERTIFICATION.md:30-57`); no execution evidence anywhere. **Gap:** run the booking/recovery drills on staging and capture results. |
| Test tenant isolation and duplicate-safety under concurrency. | 🟡 | Automated suites exist and pass (`api/tests/test_isolation`, `test_concurrency` — race tests gated to CI Postgres) and the plan references them (rows 2.5, 3.3), but no staging execution or linked CI evidence is recorded in the checklist. **Gap:** execute rows 2.5/3.3 on staging and link the CI/DB evidence. |
| Attach logs, screenshots, call IDs and timestamps. | ❌ | **28 of 28** Evidence cells in `STAGING_CERTIFICATION.md` (lines 20-65) are empty; no attachments or evidence files exist in the repo. **Gap:** attach the required evidence per checklist row. |
| Record failures, fixes and final certification status. | ❌ | Sign-off table is blank — **5 of 5** fields empty: Candidate SHA (TAG), Certified by, Date, Decision (APPROVE/REJECT), Notes/waived items (`STAGING_CERTIFICATION.md:83-90`). **Gap:** complete the sign-off with failures, fixes and final status. |
| **(Precondition, gap-fill)** The plan's own preconditions are unmet at HEAD. | ❌ | Precondition 1 requires a candidate SHA "built and pushed by release.yml (trivy scan green)" — `release.yml` triggers only on push to `main`, frozen at Phase 0 (`874e637`), so it has never produced a candidate image from real content. Precondition 2's `docker-compose.prod.yml` path bakes `backend/Dockerfile`, which still has `COPY . /app/` with **no `.dockerignore` anywhere in the repo** and no `USER` directive. **Gap:** fix the image before certifying anything built from it (see cross-cutting defect 18). |

---

## Phase 4 — Lead Intelligence, Memory and Custom AI Questions

**Headline: nothing from Phase 4 exists as a first-class data model.** No LeadFact, no memory timeline, no AIQuestion, no CallQuestionAnswer. Lead information is mutable `Lead` columns, and two write paths **destructively overwrite** intake data (`booking.py` replaces `lead.message`; `voice/tools.py` overwrites `service_interest`/`budget`/`timeline` in place). What does exist: strong tool plumbing (18 idempotent, tenant-scoped tools), a real async post-call pipeline, per-lead editable call scripts, and an LLM call note — the raw material Phase 4 must reorganise, not replace.

### P4-01 Lead Fact Model — ❌ MISSING

No `LeadFact` model exists anywhere; fact-like data lives only in the mutable `Lead` columns this task exists to replace, with no evidence, confidence, history or supersede chain. Everything must be built from scratch (the append-only `Consent` model is a reusable pattern).

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create LeadFact with tenant, lead, fact key, values, source, evidence, confidence, confirmation status, first-seen/last-confirmed times, status and superseded reference. | ❌ | Grep `LeadFact`, `lead_fact` over the repo hits only the roadmap and this document; no such model in `backend/crm/models.py` where it would live. **Gap:** build the LeadFact model, migration, and write paths end to end. |
| Support identity, needs, preferences, budget, location, timeline, financing, decision-maker, communication preferences, objection and follow-up facts. | ❌ | These categories exist only as mutable Lead columns (`backend/crm/models.py:183-191`) overwritten in place by `voice/tools.py:636 _update_lead_details` — the exact anti-pattern the task replaces; no fact records of any kind. **Gap:** define the fact-key taxonomy on the new LeadFact model. |
| Separate unknown, not asked, refused and not applicable states. | ❌ | No fact/state machinery found; blank Lead columns are the only "unknown" signal — indistinguishable from not-asked/refused/not-applicable. **Gap:** add the four-way knowledge-state distinction to LeadFact. |
| Never save an AI assumption as a confirmed fact. | ❌ | No confirmed-fact concept exists; `voice/tools.py:636-690` saves model-supplied values straight onto Lead with no confirmation flag or evidence requirement. **Gap:** introduce `explicitly_confirmed` gating on all fact writes. |

### P4-02 Lead Memory Event Timeline — 🟡 PARTIAL

Only the generic `tenants.AuditLog` (no lead FK) plus append-only `Consent` rows exist; a few relationship events (DNC, callback, booking, human follow-up) are audited, but there is no lead-scoped timeline, no fact events, and lead columns are still silently overwritten. The lead memory event model is the main build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Support fact added, confirmed and corrected events. | ❌ | Grep `MemoryEvent`, `fact` in backend code: no fact-event model; `AuditLog` (`tenants/models.py:324`) records only security actions with no fact semantics. **Gap:** create a lead-scoped memory event model with fact add/confirm/correct types. |
| Support preference, objection, commitment, follow-up, appointment, contact correction, consent and relationship-stage events. | 🟡 | `audit.log` writes `appointment.book/reschedule/cancel`, `lead.dnc`, `lead.callback`, `lead.human_followup` (`voice/tools.py:1008,1136,1262,1292,1329`); `Consent` is append-only. No preference/objection/commitment/contact-correction/stage events; AuditLog has no lead FK. **Gap:** cover the remaining event types on a lead-linked timeline. |
| Never silently overwrite important historical information. | ❌ | Actively violated: `crm/services/booking.py:46-48` overwrites `lead.message` with the booking summary; `voice/tools.py:659-681` overwrites `service_interest`/`budget`/`timeline` in place with no history. **Gap:** stop the destructive overwrites and route changes through timeline events. |
| Allow timeline filtering by call, event type and date. | 🟡 | `GET /api/logs/activity` supports `q` (action/target) + since-date + paging (`backend/api/log_views.py:118-141`) with a `Logs.tsx` UI — but it is a tenant audit trail, not a per-lead timeline, and cannot filter by call. **Gap:** add per-lead timeline querying with call and event-type filters. |

### P4-03 Immutable First-Interaction Memory — 🟡 PARTIAL

Intake fields (source, form message, service interest, UTM) are captured on `Lead` and shown in the profile, but there is no immutable snapshot — `booking.py` overwrites `lead.message` and the voice tool overwrites `service_interest`, so the original context is **actively destroyed**. The snapshot object and its protection are the main build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Store original source, form message, service interest, campaign and UTM values, urgency, location, budget, expectation, objection, consent and first contact result. | 🟡 | Lead captures `lead_source`, `message`, `source_page`, `service_interest`, `utm_source`/`utm_campaign` at intake (`backend/crm/models.py:169-180`) plus Consent rows; no urgency/expectation/objection/first-contact-result snapshot. **Gap:** create a first-interaction snapshot record with the full field set. |
| Prevent later updates from deleting the original snapshot. | ❌ | The opposite is implemented: `crm/services/booking.py:47` replaces `lead.message` with the booking summary; `voice/tools.py:659` overwrites `service_interest` mid-call. No immutability anywhere. **Gap:** freeze the original values in an append-only snapshot and fix the two overwrites. |
| Show the first-interaction summary in the lead profile and future call context when relevant. | 🟡 | `frontend/src/pages/LeadDetail.tsx:277-281` Source panel shows `lead_source`/`source_page`/`message`; `voice/agent.py` system_prompt injects current (mutable) `service_interest` but no first-interaction block. **Gap:** surface a true first-interaction summary in the profile and the live-call prompt. |

### P4-04 Latest-Interaction Memory — 🟡 PARTIAL

Post-call code updates status/urgency/next_action/disposition on the Lead and injects the last call summary + upcoming appointment into the next call's prompt, but there is no snapshot object: no current objection, unresolved questions, or contact preference, and sentiment is only written on the legacy Retell path. The structured latest-state snapshot is the main build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Store latest outcome, confirmed requirements, current objection, sentiment, appointment, promised follow-up, unresolved questions, contact preference and next best action. | 🟡 | `voice/postcall.py:118-127` writes disposition/status/urgency/next_action; `callback_datetime` + `CallLog.summary` cover follow-up/outcome; sentiment only on the Retell webhook (`api/views.py:410`). No current-objection, unresolved-questions or contact-preference fields. **Gap:** add the missing snapshot fields and populate them on the self-hosted path. |
| Give latest confirmed information higher prompt priority than older history. | 🟡 | `voice/agent.py:229-258 _history_context` injects only the most recent call summary + upcoming appointment; but qualification data (budget/timeline/locations) never reaches the live prompt and there is no confirmed-vs-old prioritisation model. **Gap:** build explicit recency/confirmation prioritisation in prompt assembly. |
| Update automatically after every call, message or appointment change. | 🟡 | Runs after every voice call (`voice/postcall.py save_call`) and Retell webhook (`api/views.py:398-425`); appointment tools update lead state; nothing updates the snapshot on inbound/outbound messages. **Gap:** trigger snapshot refresh on message and appointment mutations too. |

### P4-05 Memory Conflict Resolution — 🟡 PARTIAL

Only the appointment-time read-back gate (`SlotHold` hold→finalize, checked post-hoc by the call evaluator) exists; there is no correction detection, no old-value preservation, no supersede chain and no confirmation tasks — contact/budget values are silently overwritten. Nearly the whole conflict-resolution layer remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Give explicit caller corrections priority. | ❌ | No correction detection anywhere; `voice/tools.py:636-690` is last-write-wins on Lead columns. Grep `correct_lead_fact`, `correction` in backend code: no hits outside the roadmap. **Gap:** detect and privilege explicit caller corrections. |
| Preserve old values and evidence. | ❌ | Lead updates use `save(update_fields=...)` with no history capture (`tools.py:689`, `booking.py:49-51`); only Consent/AuditLog are append-only, and neither stores old field values. **Gap:** record prior values with evidence on every fact change. |
| Mark older values as superseded when confirmed. | ❌ | Grep `supersede` in `backend/crm/models.py`: no matches; no supersede chain exists in any model. **Gap:** add `superseded_by` linkage once LeadFact exists. |
| Create a confirmation task for low-confidence conflicts. | ❌ | `crm.models.Task` exists and is created by `create_human_followup` (`voice/tools.py:1301-1329`), but nothing detects conflicts or creates confirmation tasks for them. **Gap:** wire conflict detection to Task creation. |
| Require read-back confirmation for email, phone, address, appointment time and other critical values. | 🟡 | Appointment time has a real gate: `hold_appointment_slot` → read-back → `finalize_appointment`, enforced post-hoc by the `readback_gap` rule (`crm/services/call_evaluator.py:74-83`); finalize's schema asks for "confirmed" name/email (`tools.py:217-223`). No phone/address read-back. **Gap:** extend enforced read-back to email, phone and address changes. |

### P4-06 Lead Memory Retrieval Service — 🟡 PARTIAL

Prompt assembly in `voice/agent.py` injects a bounded returning-caller block (last call summary + upcoming appointment) with tenant-scoped lookups, but no dedicated retrieval service exists: no commitments/objections/first-interaction retrieval, no citations, and qualification data never reaches the live prompt. The objective-aware retrieval module is the main build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Prioritise open commitments, latest confirmed facts, upcoming appointments, latest interaction, first interaction and relevant older objections. | 🟡 | `voice/agent.py:229-258 _history_context` surfaces the last call summary + upcoming booked appointment; `system_prompt` (`agent.py:283-311`) adds current lead identity fields. No commitments, objections, or first-interaction; qualification columns never reach the live prompt. **Gap:** build objective-aware retrieval covering all six priority classes. |
| Avoid injecting the complete history into every prompt. | ✅ | Only the single most recent call (`agent.py:238-242`) and one upcoming appointment are injected, capped at 400 chars per line — full history is never dumped into the prompt. |
| Return citations to the source call, message or form record. | ❌ | History lines carry only a date string ("Last call (Jun 12): ...", `agent.py:241-242`); no call/message/form IDs are returned or referenced. Grep `citation` in backend: no hits. **Gap:** attach source-record citations to every retrieved memory item. |
| Apply tenant, lead and permission scoping. | 🟡 | Lookups are tenant+lead scoped (`voice/postcall.py:19-23`, `tools.get_lead` filters by tenant then id/phone); but there is no retrieval API and hence no user-permission scoping layer. **Gap:** add permission scoping when the retrieval service gets an API surface. |

### P4-07 Lead Information Update Tools — 🟡 PARTIAL

The tool plumbing is strong (18 tools, per-`tool_call_id` idempotent replay, tenant-scoped lead lookups, audit events for DNC/callback/follow-up/booking), but of the 11 requested tools only `mark_dnc` and `request_human_followup` have real equivalents (plus `schedule_callback` as a close analogue); `update_lead_details` is a destructive partial match, and no tool requires evidence/confirmation or records old values. The fact-oriented tool set is the main build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Add 11 tools: update_lead_identity, record/confirm/correct_lead_fact, record preference/objection/commitment/followup, set_next_best_action, request_human_followup, mark_do_not_contact. | 🟡 | Equivalents: `mark_dnc` (`voice/tools.py:1125`), `create_human_followup` (`:1301`), `schedule_callback` (`:1232`), `update_lead_details` (destructive, `:636`), `update_scheduling_preferences` (session-only). Grep `record_lead_fact`, `confirm_lead_fact`, `set_next_best_action`: roadmap only. **Gap:** add the fact/preference/objection/commitment/next-best-action tools. |
| Require evidence and confirmation fields. | ❌ | No tool schema in `voice/tools.py` takes evidence or confirmation arguments; `finalize_appointment` only asks for "confirmed" name/email in its description text (`tools.py:217-223`), unenforced. **Gap:** make evidence + confirmation required parameters on fact-writing tools. |
| Apply idempotency and tenant scoping to every tool call. | ✅ | `run_tool` replays cached results per `tool_call_id` via `session.executed_tool_calls` (`voice/tools.py:1359-1375`); `get_lead` is tenant-scoped; finalize also carries a SlotHold `idempotency_key`. |
| Record old and new values and write audit events. | 🟡 | `audit.log` fires for `appointment.book/reschedule/cancel`, `lead.dnc/callback/human_followup` (`tools.py:1008,1136,1262,1292,1329`) with new values in metadata; `update_lead_details` (`:636-690`) writes no audit event and old values are never captured anywhere. **Gap:** audit lead-detail updates with before/after values. |

### P4-08 Post-Call Structured Extraction — 🟡 PARTIAL

An async, idempotent post-call pipeline exists (Celery `analyze_call_task` → `CallAnalysis` with 7 deterministic rules + LLM QA, plus an LLM summary), but it extracts **no structured relationship items** — no facts/preferences/commitments/evidence spans, no per-item confidence records, and no review queue. The structured extraction schema and review queue are the main build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Extract identity updates, verified facts, preferences, motivations, pain points, objections, commitments, open questions, next action, summary, opening/closing analysis and evidence spans. | 🟡 | Post-call produces an LLM summary (`voice/postcall.py:247-279`), disposition (`:160-172`), CallAnalysis QA (`call_evaluator.py:145-185`); `CallLog.collected_fields` is populated only by the legacy Retell webhook (`api/views.py:409`). No structured fact/preference/commitment extraction. **Gap:** build the structured extraction task and its output schema. |
| Store confidence, speaker, transcript evidence, timestamp, confirmation and conflict status for every extracted item. | ❌ | No per-item extraction records exist; `CallAnalysis.rules` stores evidence for its 7 quality rules only (`call_evaluator.py:60-142`). Grep `verified_facts`, `pain_points`, `evidence_span`: roadmap only. **Gap:** persist per-item metadata once extraction exists. |
| Send low-confidence or conflicting items to a review queue. | ❌ | Closest is the `call.quality_alert` webhook + WARNING on low ai_score/hallucination (`call_evaluator.py:220-243`) — an alert, not a reviewable item queue; no review-queue model or UI. Grep `review_queue`, `needs_review`: no hits. **Gap:** add a review queue for low-confidence/conflicting extracted items. |
| Run asynchronously and idempotently. | 🟡 | `analyze_call_task` via Celery `on_commit` (`voice/postcall.py:133-141`); `CallAnalysis.update_or_create` keyed on call_log is idempotent (`call_evaluator.py:156-160`); Retell path uses `idempotency.acquire` (`api/views.py:383`). But `_ai_summary`'s LLM call runs synchronously in teardown (`postcall.py:47`). **Gap:** move the summary LLM call onto the worker alongside the future extraction task. |

### P4-09 Custom AI Question Builder — 🟡 PARTIAL

No AIQuestion model, API, or builder UI exists (no migrations, no question entity anywhere in backend). Only adjacent artifact: per-lead free-text `call_script` with a plain-string questions list, LLM-generated and editable in LeadDetail. Biggest remaining work: the entire question entity — model, CRUD API, and a builder page with types, required flags, assignment, and ordering.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create, edit, archive, enable, disable and reorder questions. | 🟡 | Only per-lead free-text list: `backend/api/views.py:1442 lead_script` GET/PATCH, `:1465 lead_script_generate`; `frontend/src/pages/LeadDetail.tsx:585-683` ScriptEditor edits questions as plain lines. No question entities to archive/enable/disable/reorder. **Gap:** build AIQuestion model + CRUD API + builder UI with archive/enable/disable and ordering. |
| Mark questions required or optional. | ❌ | Grepped `is_required`, `AIQuestion`, `question` (case-insensitive) across backend and `crm/migrations` — no model or field; expected in `backend/crm/models.py`. **Gap:** add required/optional flag on a question model and honor it in call flow. |
| Assign questions to campaigns, call types, services, appointment types, inbound or outbound calls. | ❌ | No campaign/call-type/service/appointment-type assignment anywhere; scripts are per-lead only (`Lead.call_script`, `backend/crm/models.py:216`). **Gap:** add assignment dimensions (campaign, call type, service, appointment type, direction) to questions. |
| Support previewing the spoken wording and reviewing collected answers. | 🟡 | Question text is previewable in the LeadDetail script panel (`frontend/src/pages/LeadDetail.tsx:501-508`); no collected-answer records exist to review (no CallQuestionAnswer anywhere). **Gap:** add spoken-variation preview and an answers review view once answers are stored. |
| Support short/long text, yes/no, single/multiple choice, number, currency, date, time, date-time, phone, email, address, rating and custom structured answers. | ❌ | Questions are plain strings (`backend/voice/script.py:77` coerces to str list); no answer_type/answer_options/validation_rules anywhere. **Gap:** implement typed answer schema (answer_type, options, validation rules) on the question model. |

### P4-10 Conditional Question Logic — ❌ MISSING

No condition engine, operators, or `condition_rules` exist anywhere in the codebase — the only "skip known info" behavior is soft prompt guidance from returning-caller history. Everything remains to build, dependent on P4-09 existing first.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Support equals, not equals, contains, not contains, empty, not empty, greater than, less than, before and after operators. | ❌ | Grepped `condition`, `operator`, `skip_if` in `backend/voice` and `backend/crm` — only unrelated hits (tenancy, relay, eval scenarios); no rule engine. **Gap:** build the condition operator engine. |
| Allow conditions based on another answer, lead status, call stage, campaign, service and appointment type. | ❌ | No `condition_rules` field or evaluation code; no call-stage concept in `voice/state.py`. **Gap:** implement condition sources (answers, lead status, call stage, campaign, service, appointment type). |
| Skip questions whose answers are already confirmed. | ❌ | Only prompt-level: `agent.py _history_context` injects returning-caller history so the model tends not to re-ask; no confirmed-answer state exists to check. **Gap:** track confirmed answers and deterministically skip satisfied questions. |
| Ask for confirmation when existing answers are stale, incomplete or conflicting. | ❌ | No staleness/conflict detection anywhere; no answer records to compare. **Gap:** add stale/conflict detection and re-confirmation flow. |
| Support nested all/any condition groups. | ❌ | No condition-group structure in any model or JSON schema; searched `all/any`, `condition_rules`. **Gap:** implement nested boolean condition groups. |

### P4-11 Question Set and Call Template Management — ❌ MISSING

No QuestionSet or call-template entity exists; the closest reusable/versioned pattern in the codebase is `AgentPrompt` (versioned, weighted A/B), which manages prompts, not questions. The whole set/template layer remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create question sets for buyer, seller, rental, investor, mortgage, support, appointment confirmation, follow-up, re-engagement and custom workflows. | ❌ | Grepped `QuestionSet`, `question_set`, `template` — only `MessageTemplate` (SMS/email) and `AgentPrompt` exist; no question grouping anywhere. **Gap:** build QuestionSet model, API, and management UI. |
| Allow duplication, drag-and-drop ordering, activation, versioning and assignment to campaigns or agents. | ❌ | No set entity to duplicate/order/version; AgentPrompt versions prompts only, not question sets. **Gap:** implement set duplication, ordering, activation, versioning, and assignment. |
| Allow one question to belong to multiple sets. | ❌ | No membership/join model exists; no question model at all. **Gap:** add many-to-many set membership. |
| Show usage count and version history. | ❌ | No usage tracking or version history for questions/sets anywhere in backend or `frontend/src`. **Gap:** add usage counters and version-history views. |

### P4-12 AI Question Execution During Calls — 🟡 PARTIAL

The agent does weave per-lead script questions into calls via prompt injection (max 8 advisory bullets), simplifies delivery on confusion, and stops nudging on hesitation — but there is no question-set engine, no per-question state, and refused/skipped/unknown states are never saved. Biggest remaining work: a real execution engine with per-question tracking and answer states.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Ask one question at a time and weave questions naturally into the conversation. | 🟡 | `backend/voice/agent.py:184-187` injects script questions as "Work these questions in as the conversation allows"; `backend/knowledge/agent_prompt_realestate.md:63` enforces asking ONE question. Prompt-level only, no question-set engine. **Gap:** drive questions from a selected question set with stage-aware sequencing. |
| Skip already confirmed information. | 🟡 | `agent.py system_prompt` injects caller context + returning-caller history (`_history_context`) so the model avoids re-asking; no tracked confirmed-answer state to guarantee skipping. **Gap:** deterministic skip based on stored confirmed answers. |
| Rephrase when the caller does not understand. | 🟡 | `backend/voice/agent.py:576-579` injects `_DELIVERY_SIMPLIFY` once `confusion_count>=2` (bumped via `tools.py:585`); generic delivery simplification, not per-question spoken_variations. **Gap:** per-question rephrase using stored spoken variations. |
| Ask follow-ups for incomplete answers. | ❌ | No incomplete-answer detection or follow-up mechanism; no answer records exist. Searched `follow-up`, `partial` in `voice/`. **Gap:** detect partial answers and prompt targeted follow-ups. |
| Validate structured values and confirm important information. | 🟡 | Booking-path only: `tools.py:600 _parse_money`, `:693 _coerce_spoken_date`, `crm/utils/validate.py normalize_phone/email`; prompt requires confirming the slot before booking (`agent_prompt_realestate.md:151`). **Gap:** type-driven validation and confirmation for question answers. |
| Stop optional questioning when the lead is impatient or ready to book. | 🟡 | `backend/voice/tools.py:901-909 note_hesitation` with `_NUDGE_CAP=2` hard-stop; applies to booking nudges, not optional-question fatigue (no optional questions exist). **Gap:** extend impatience detection to abort optional question flow. |
| Save refused, unknown, skipped and not-provided states accurately. | ❌ | No answer-state storage anywhere; grep `refused`, `skipped`, `not_asked` in `backend/voice` and `crm/models.py` — nothing. **Gap:** persist per-question answer states. |
| Complete required questions before closing when reasonably possible. | ❌ | No required-question concept; `end_call`/finalize paths (`tools.py`) have no completeness check. **Gap:** add required-question completion check before call close. |

### P4-13 Real-Time Answer Collection — ❌ MISSING

There is no `record_question_answer` tool and no `CallQuestionAnswer` model — the terms appear only in the roadmap and this document. The closest analogue is `update_lead_details`, which merges facts onto Lead columns, not immutable per-question records. Everything remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Add record_question_answer with question ID, answer, normalised answer, evidence, confidence, confirmation and status. | ❌ | Grepped `record_question_answer` repo-wide: hits only in the roadmap and this document. `tools.py` handler registry (~1354) has 18 tools, none answer-recording; nearest is `_update_lead_details` (`tools.py:636`). **Gap:** build the record_question_answer tool and CallQuestionAnswer model. |
| Store the question version and exact spoken question. | ❌ | No question versioning or spoken-question snapshot anywhere; no question model exists. **Gap:** snapshot question version and spoken text per answer. |
| Support Answered, Partially answered, Not asked, Skipped, Refused, Unknown, Needs confirmation and Conflicts states. | ❌ | No answer-status enum in `backend/crm/models.py` or `backend/voice`; searched `answer_status`. **Gap:** implement the eight answer statuses. |
| Never allow later question edits to change historical answer records. | ❌ | No answer records exist to protect; `Lead.call_script` edits freely overwrite the draft (`api/views.py:1442`). **Gap:** immutable snapshot fields on answer records. |

### P4-14 Answer Validation and Confirmation — 🟡 PARTIAL

Validation primitives exist but only on the booking/lead path: `normalize_phone`/`normalize_email`, spoken-date/money parsing, and prompt-enforced read-back before booking. Nothing validates question answers by configured type, blocks empty required answers, or records failed attempts. Biggest remaining work: a type-driven validation layer tied to question configuration.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Validate and normalise email, phone, date, time, timezone, currency, number range and choice values. | 🟡 | `backend/crm/utils/validate.py:6 normalize_phone`, `:33 normalize_email`; `backend/voice/tools.py:600 _parse_money`, `:693 _coerce_spoken_date`. Booking/lead-intake only — no question-type driven validation, no choice/number-range validation. **Gap:** wire validators to per-question answer types incl. choice and number ranges. |
| Require read-back confirmation for name corrections, email, phone, appointment date/time, address, budget used for qualification, consent and DNC requests. | 🟡 | Prompt requires confirming appointment time before booking (`knowledge/agent_prompt_realestate.md:151,192`); DNC has a code-level safety net (`tools.py maybe_honor_dnc`). No enforced read-back for email/phone/address/budget/consent. **Gap:** enforce confirmation for all listed important fields, not just booking time and DNC. |
| Prevent required questions from being marked complete with empty values. | ❌ | No required-question or completion concept anywhere; searched `required` in `backend/voice` and crm models. **Gap:** add completeness enforcement for required answers. |
| Record failed validation attempts and the final accepted answer. | ❌ | Validation failures return a ToolResult to the model (`tools.py run_tool` ValidationError path) but nothing persists attempts; no attempt log model. **Gap:** persist failed validation attempts alongside accepted answers. |

### P4-15 Question Answers in the Lead Dashboard — ❌ MISSING

LeadDetail shows qualification fields, script, call history, appointments, and messages — but there is no answers panel, no answer types in `frontend/src/types.ts`, and no answer data to display. The entire lead-level answer view remains to build once answers exist.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Display question, latest answer, status, confidence, source call, date, confirmation, previous answers, evidence, edits, conflicts and related appointment. | ❌ | `frontend/src/pages/LeadDetail.tsx` has Qualification/Script/Calls/Appointments panels only; grep `answer` in `frontend/src` — no answer records rendered; `frontend/src/types.ts` has no answer type. **Gap:** build the lead answers panel backed by CallQuestionAnswer. |
| Filter by call and question set. | ❌ | No filtering UI or API for answers; no question-set entity exists. **Gap:** add answer filters by call and set. |
| Show unanswered required questions and conflicts. | ❌ | No required-question tracking or conflict model anywhere in backend or frontend. **Gap:** surface unanswered required questions and conflicts. |
| Allow authorised manual edits, confirmation, correction, internal notes and export. | ❌ | No answer edit/confirm/export endpoints in `backend/api/urls.py`; searched `export` and `answers`. **Gap:** build answer edit/confirm/export flows with authorization. |
| Let users choose which answers should be included in future call memory. | ❌ | Call memory is automatic (`agent.py _history_context` from past transcripts); no per-answer include/exclude control. **Gap:** add per-answer memory inclusion toggles feeding the prompt. |

### P4-16 Question Answers in Each Call Record — 🟡 PARTIAL

The per-call question plan is snapshotted (`CallLog.script`) and an LLM post-call summary mentions collected details, but the Logs call view renders neither the plan nor any answers, and no answer records exist. Biggest remaining work: per-call plan-vs-actual answer display backed by CallQuestionAnswer.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Display selected required and optional questions. | 🟡 | Plan snapshot stored at dial time: `backend/crm/models.py:376 CallLog.script`; but `frontend/src/pages/Logs.tsx` never renders it (grep `script` — no hits) and there is no required/optional distinction. **Gap:** render the call's question plan in the call record UI with required/optional flags. |
| Show questions skipped because the answer was already known. | ❌ | No skip tracking anywhere; no answer states exist. Searched `skipped` in `backend/voice`. **Gap:** track and display known-answer skips. |
| Display exact spoken question, answer, evidence, confidence, confirmation, timestamp and follow-up status. | ❌ | Only the raw transcript with per-turn timestamps exists (`CallLog.transcript_turns`, `crm/models.py:334`); no per-question records. **Gap:** store and render per-question execution details. |
| Show completion counts and conflicts. | ❌ | No completion metrics or conflict detection in backend or `Logs.tsx`. **Gap:** compute and display completion counts and conflicts. |
| Include answers in call notes and post-call summary. | 🟡 | `backend/voice/postcall.py:247-276 _ai_summary` prompts the LLM to cover "key details/answers collected" in the 3-5 sentence CRM note saved to `CallLog.summary`; prose only, no structured answers. **Gap:** include structured question answers, not just prose mention. |

### P4-17 Automatic Call Notes — 🟡 PARTIAL

Every call gets an LLM-generated 3-5 sentence CRM note (purpose, details, outcome, follow-ups) in `CallLog.summary`, shown in the Logs UI and sent via webhook/SMS, plus a separate `CallAnalysis` quality row. Missing: structured/JSON note variants and the confirmed-vs-unconfirmed/AI-interpretation separation.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Include purpose, outcome, key lead information, questions, answers, corrections, objections, preferences, appointment, commitments, unresolved questions, follow-up and next action. | 🟡 | `backend/voice/postcall.py:247-276 _ai_summary` covers what the caller wanted, key details, outcome, follow-ups; disposition derived separately; corrections/objections/commitments/unresolved questions not guaranteed and unstructured. **Gap:** expand note schema to cover all listed elements explicitly. |
| Produce short dashboard summary, full structured note, human-readable CRM note and JSON output. | 🟡 | Short summary + CRM-style prose note exist (`CallLog.summary`, shown in `frontend/src/pages/Logs.tsx:358`; webhook payload `postcall.py:149-154`); decision trace JSON exists but no structured note or JSON note output. **Gap:** add full structured note and JSON variants. |
| Separate confirmed facts, unconfirmed information, AI interpretation and outstanding questions. | ❌ | Note is a single prose blob; no confirmed/unconfirmed/interpretation sections anywhere. `CallAnalysis` (`crm/models.py:591`) scores quality, not fact provenance. **Gap:** introduce provenance-separated note sections. |

### P4-18 Attach Collected Answers to Appointments — 🟡 PARTIAL

Appointments carry only a one-line `notes` field (the caller's stated summary) which reaches Google Calendar's description; no question answers, budget/objections structure, source-call link, rep notification, or booking webhook. Biggest remaining work: a structured answers payload attached to the appointment and propagated to all channels.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Link the lead, source call, question set, questions and answers, summary, service interest, purpose, requirements, budget, location, timeline, objections, requests and open questions. | 🟡 | Appointment links lead and stores `notes=summary` (`backend/crm/services/booking.py:46-55`); lead carries qualification fields (`crm/models.py:191`); no source-call FK, no question set/answers/objections structure on the appointment. **Gap:** attach structured call answers and source-call linkage to appointments. |
| Include a preparation note for the human representative. | ❌ | No prep-note generation; grep `brief`, `preparation` in backend — only the unrelated human-followup Task (`tools.py:1318-1323`). **Gap:** generate a rep-facing preparation note at booking. |
| Send relevant information to the internal appointment record, Google Calendar description, CRM, representative notification and integration webhooks. | 🟡 | Internal record + GCal description get lead name/phone/notes (`backend/crm/services/google_calendar.py:317-324`); no representative notification at booking and no `appointment.booked` webhook (only `call.completed`, `postcall.py:149`). **Gap:** add rep notification and appointment webhook events carrying answers. |
| Do not include internal AI scores or private staff notes in customer-facing confirmations. | ✅ | Confirmation SMS/email context is only first_name/event_type/when/manage_url/meet_link (`backend/crm/tasks.py:182-193`) — no scores or staff notes are ever rendered to the lead. |

### P4-19 Appointment Preparation Brief — ❌ MISSING

No preparation-brief generator, model, endpoint, or UI exists; the Appointments page renders only a lead link, and nothing regenerates on data change. The only "brief" in the codebase is the mid-call human-followup Task, a different flow. The whole feature remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Include identity, enquiry, first/latest interaction, Q&A, requirements, objections, motivation, budget, timeline, preferences, commitments, open questions and next step. | ❌ | Grepped `brief`, `preparation` across backend and `frontend/src` — only `tools.py create_human_followup` Task notes (`tools.py:1318-1323`) and unrelated prompt text; no brief entity or generator. **Gap:** build the brief generator aggregating lead, calls, and answers. |
| Link the call record, transcript and recording when authorised. | ❌ | `frontend/src/pages/Appointments.tsx:124-125` renders only a lead link; no call/transcript/recording links from appointments. **Gap:** link source call artifacts from the appointment view with authorization. |
| Generate or refresh the brief when appointment-relevant information changes. | ❌ | No signal/task regenerating any brief; `crm/tasks.py` has no brief-related task. **Gap:** add change-triggered brief regeneration. |

### P4-20 Required Question Completion Rules — ❌ MISSING

No completeness gate exists — the agent can book with zero qualification data, `TenantConfig` has no completion-rule settings, and there is no required-question concept. Only the anti-pushiness hesitation cap partially covers the never-trap guardrail. Everything else remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Support allow booking with missing answers, require answers, authorised override, book and notify, schedule follow-up, or assign completion to a human. | ❌ | Grepped `required`, `completion` in `backend/tenants/models.py` (TenantConfig) and `booking.py` — no completion-rule config; `finalize_appointment` (`booking.py:95`) has no answer-completeness check. **Gap:** add tenant-configurable completion policies enforced at booking. |
| Never trap a caller in a long conversation to complete optional information. | 🟡 | `backend/voice/tools.py:901-909 _NUDGE_CAP=2` hesitation hard-stop plus prompt guidance to stop pushing; a guardrail against pushiness, but no optional-question flow exists to bound. **Gap:** apply the guardrail to the future optional-question flow. |
| Show missing required answers clearly in the booking and preparation brief. | ❌ | No required-answer tracking, no brief, nothing rendered in `Appointments.tsx` or booking responses. **Gap:** surface missing required answers in booking output and briefs. |

### P4-21 Question Analytics Dashboard — ❌ MISSING

No question-level analytics exist and there is no answer data to aggregate; existing analytics (funnel, per-brain, prompt A/B in the metrics endpoints and Overview page) contain nothing question-related. The full analytics pipeline and dashboard remain to build after P4-09/P4-13.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Track selected count, asked count, answer rate, refusal rate, partial rate, confirmation rate, conflict rate, answer time, drop-off, booking rate, skips and confusion. | ❌ | Grepped `analytics`, `question` in `frontend/src/pages/Overview.tsx` (no hits) and metrics views in `backend/api/views.py` — call/lead funnel metrics only, no question metrics and no data source. **Gap:** build question metric aggregation once answers are recorded. |
| Compare question versions and ordering. | ❌ | No question versioning exists (P4-09/P4-11 missing); only AgentPrompt A/B comparison exists, which is prompt-level. **Gap:** add version/ordering comparison views. |
| Recommend rewording, optional status, reordering, removal or conditional logic. | ❌ | No recommendation engine; `CallAnalysis.improvement_suggestions` (`crm/models.py:609`) is per-call quality, not per-question. **Gap:** build per-question recommendation logic. |
| Never change production questions automatically without approval. | ❌ | Vacuously true (nothing can change questions automatically) but the approval workflow it implies does not exist. **Gap:** add approval-gated application of recommendations. |

---

## Phase 5 — Dynamic Prompt and Call-Plan System

### P5-01 Versioned Prompt Components — 🟡 PARTIAL

Only the monolithic system prompt is versioned (`AgentPrompt` with A/B weights); the runtime assembles context blocks (direction, facts, lead memory, script, KB) but none are independently versioned components, and no owner/reason/approval metadata exists. Biggest remaining work: a per-component prompt model with governance fields and per-component snapshotting.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create components for safety, compliance, identity, tenant sales policy, approved facts, call type, lead memory, current objective, conversation stage, objection playbook, tools, opening and closing. | 🟡 | `backend/voice/agent.py:283-341 system_prompt` assembles runtime blocks (direction/call type, business facts, caller context/lead memory, script objections+opening, KB facts, language); only the whole prompt is versioned via `AgentPrompt` (`backend/crm/models.py:851`). **Gap:** split the prompt into independently versioned, testable components instead of one versioned monolith plus ad-hoc runtime blocks. |
| Store version, status, owner, created date, reason and approval status. | 🟡 | `backend/crm/models.py:851-860` AgentPrompt has version, is_active (status), created_at — no owner, reason, or approval-status fields. **Gap:** add owner, change reason, and approval-status fields (and per-component records) to the prompt model. |
| Snapshot all component versions on each call. | 🟡 | `backend/crm/models.py:363-376` CallLog snapshots `prompt_version` (sha of full rendered prompt), prompt FK, script JSON, brain_provider/brain_model; stamped in `voice/agent.py:399-411 init_session`. **Gap:** snapshot per-component version ids rather than a single whole-prompt hash plus script blob. |

### P5-02 Provider-Specific Tool Prompting — 🟡 PARTIAL

Retell-era tool names are regression-tested out of the bundled prompt and a test compares prompt tool references against the registered `OPENAI_TOOLS` list, but the tool instruction block is static handwritten markdown with no dynamic generation or availability gating. Biggest remaining work: generate the tool instruction block dynamically from the registered tool set.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Prevent Retell-specific names from appearing in OpenAI mode. | ✅ | `backend/api/tests/test_pipeline.py:1144-1147` asserts stale Retell-era names (book_appointment_cal, appointment_booking, check_availability_cal) never appear in the default prompt. |
| Prevent instructions for transfer, DNC or end-call tools when those tools are unavailable. | 🟡 | `transfer_call`/`mark_dnc`/`end_call` are always registered in the static OPENAI_TOOLS list (`backend/voice/tools.py:83`, passed unconditionally at `voice/agent.py:517,625`), so prompt and tools cannot currently diverge — but no gating exists. **Gap:** add conditional tool registration plus matching suppression of their prompt instructions when unavailable. |
| Generate the tool instruction block dynamically. | ❌ | Tool mentions are handwritten in `backend/knowledge/agent_prompt_realestate.md` (lines 7, 20, 237, 264-272); grepped `voice/` for tool-block generation ("tool instruction", "tools_in_prompt", dynamic assembly) — none exists. **Gap:** build a generator that renders the tool instruction section from the registered tool list per provider/mode. |
| Add tests that compare prompt tool references with the registered tool list. | ✅ | `backend/api/tests/test_pipeline.py:1138-1154 test_prompt_references_only_real_tool_names` checks every referenced name is in the OPENAI_TOOLS declared set. |

### P5-03 Fresh Call Plan for Every Call — 🟡 PARTIAL

A per-lead call plan (opening, goals, questions, objections, talking points) is generated from lead profile + approved KB and snapshotted onto `CallLog.script` at dial time, but `script_for_dial` deliberately **reuses the saved lead draft unchanged on every call** and the plan lacks stage/known-missing-facts/next-action/closing-goal fields. Biggest remaining work: regenerate a fresh plan before each call from latest memory.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Include objective, lead stage, opening, known facts, missing facts, questions not to repeat, questions to ask, likely objections, approved responses, relevant knowledge, next action and closing goal. | 🟡 | `backend/voice/script.py:21 SCRIPT_KEYS` = (opening, goals, questions, objections, talking_points); `generate_call_script` grounds in lead brief + KB (lines 117-151). **Gap:** add lead stage, known/missing facts, questions-not-to-repeat, next action and closing goal to the plan schema. |
| Snapshot memory, prompt, question set and knowledge versions. | 🟡 | `CallLog.script` snapshot at dial time (`backend/crm/models.py:376`, `voice/script.py` docstring lines 4-8) plus `prompt_version` sha and AgentPrompt FK (`models.py:363-367`). **Gap:** no knowledge-base or question-set version identifiers are snapshotted — only the script content and prompt hash. |
| Do not reuse an old lead script unchanged. | ❌ | `backend/voice/script.py:154-159 script_for_dial` returns the existing `lead.call_script` draft unchanged whenever one exists — the opposite of the requirement; no per-call regeneration or staleness check. **Gap:** regenerate (or at least refresh with latest answers/memory) the plan before every dial instead of returning the saved draft. |

### P5-04 Conversation Stage Engine — ❌ MISSING

No stage engine exists in code — greps for `IDENTITY_CONFIRMATION`, `VALUE_MATCH`, `DISCOVERY`, `QUALIFICATION`, `ConversationStage`, `StageEngine` across `backend/` return nothing; only a prose numbered call flow lives in the prompt markdown. The entire engine, per-stage definitions and transition persistence remain to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Implement OPENING, IDENTITY_CONFIRMATION, PERMISSION, DISCOVERY, QUALIFICATION, VALUE_MATCH, OBJECTION, COMMITMENT, SCHEDULING, CLOSING and POST_CALL. | ❌ | Grepped `backend/` for `stage_engine`, `ConversationStage`, `IDENTITY_CONFIRMATION`, `VALUE_MATCH`, `DISCOVERY`, `QUALIFICATION`, `COMMITMENT` — zero hits; expected in `backend/voice/`. Only a prose flow in `knowledge/agent_prompt_realestate.md:109-170`. **Gap:** build the explicit stage state machine in the voice runtime. |
| Define objective, required fields, optional fields, allowed tools, maximum questions, exit conditions, recovery and prohibited actions for every stage. | ❌ | No stage definitions anywhere (same greps); tools are one flat OPENAI_TOOLS list (`voice/tools.py:83`) with no per-stage allowlists. **Gap:** define per-stage config (fields, tools, limits, exit conditions, recovery, prohibitions). |
| Persist stage transitions for QA and debugging. | ❌ | `CallLog.trace` (`backend/crm/models.py:362`) records tool events and llm meta only; grepped for stage-transition persistence — nothing. **Gap:** record stage transitions into the call trace/DB. |

### P5-05 Opening Strategy Engine — 🟡 PARTIAL

Prompt-level opening behavior covers the individual bullets (confirm person, intro, permission ask, short/natural) and inbound/outbound + returning-caller/existing-appointment context exists, but there is no engine generating scenario-specific openings for scheduled callback, missed-call return, re-engagement, nurture or previous no-answer. Biggest remaining work: a scenario-aware opening generator.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Confirm the correct person. | ✅ | `backend/knowledge/agent_prompt_realestate.md:111-116` outgoing flow step 1: "Hi, am I speaking with {{name}}?" with wrong-person and IVR branches. |
| Introduce the agent and business. | ✅ | `backend/voice/tenancy.py:105-130 greeting()` speaks disclosure + agent name + business name as the first line for both directions. |
| Explain the exact relevant reason for the call. | 🟡 | `agent_prompt_realestate.md:118-124` purpose + confirm-interest steps; per-lead script opening from `voice/script.py`; `_direction_context` (`voice/agent.py:261-280`) forces stating the reason. **Gap:** reason is generic outbound-inquiry framing — no scenario-specific reasons for callbacks, missed-call returns, re-engagement, nurture or prior no-answer. |
| Reference real lead information only. | 🟡 | Script generation restricted to lead profile + approved KB facts (`voice/script.py:24-28,128-131`); `system_prompt` injects known caller context and history (`voice/agent.py:296-311`). **Gap:** instruction-level grounding only; no verification that the spoken opening cites only real lead data. |
| Ask permission to continue. | ✅ | `backend/voice/tenancy.py:129-130` default outbound greeting ends "Is now a good time for a quick chat?". |
| Keep the opening short and natural. | ✅ | `voice/agent.py:321-322` "short, clear, natural spoken sentences"; `voice/script.py:132` opening is "one warm, natural sentence". |

### P5-06 Opening Performance Metrics — 🟡 PARTIAL

Conversion (booking rate) and AI QA score are segmented per prompt version in the prompt report (with a frontend table in `Prompts.tsx`), but none of the opening-specific metrics — correct-person rate, permission rate, timed hang-ups, interruption, sentiment-of-opening — are tracked, and there is no model/voice/provider segmentation. Biggest remaining work: capture and aggregate the opening metrics themselves.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Track correct-person rate, permission rate, hang-up within 10/20/30 seconds, lead correction, first interruption, time to first meaningful response, opening sentiment and conversion. | 🟡 | Only conversion exists: booking_rate per prompt version in `backend/tenants/prompt_views.py:93-122`. Grepped `backend/` for `correct_person`, `permission_rate`, `hang_up`, `first_interruption`, `time_to_first` — nothing; `CallLog.sentiment` (`crm/models.py:377`) is whole-call. **Gap:** instrument the opening window (correct-person, permission, timed hang-ups, interruption, time-to-response, opening sentiment). |
| Segment by prompt version, model, voice and provider. | 🟡 | `prompt_report` segments by AgentPrompt version (`tenants/prompt_views.py:93-122`; UI `frontend/src/pages/Prompts.tsx:162-189`); CallLog snapshots brain_model/brain_provider (`crm/models.py:370-373`) but nothing aggregates by them, and no voice dimension. **Gap:** add model/voice/provider segmentation to the report; today only prompt-version segmentation exists. |

### P5-07 Closing Checklist Engine — 🟡 PARTIAL

The prompt enforces a booking-time close (name/email cross-check, full date/time/timezone read-back with explicit yes, "you're all set" confirmation) and QA rules verify read-back and timezone were spoken, but there is no checklist engine, no storage of checklist completion or skip reasons, and no recap requirement on non-booking calls. Biggest remaining work: a persisted closing checklist with skip reasons.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Verify need, collected information, agreed action, appointment date/time/timezone, correct contact details, business commitment, lead commitment, open questions and follow-up permission. | 🟡 | `agent_prompt_realestate.md:154-170` steps 7-9 verify contact details and full date/time/timezone with explicit yes; QA rules `readback_gap` and `timezone_spoken` check it (`crm/services/call_evaluator.py:74-90`). **Gap:** need, open questions, follow-up permission and business/lead commitments are never systematically verified. |
| Store checklist completion and reasons for any skipped item. | ❌ | Grepped `backend/` for `checklist`, `ClosingChecklist` — only a prose mention in `agent_prompt_realestate.md:185` ("never rattle... like a checklist"); no model, trace field or storage; would be expected in `crm/models.py` or `voice/postcall.py`. **Gap:** build checklist persistence (per-item completion + skip reasons) on the call record. |
| Use a concise spoken recap before ending. | 🟡 | Booked calls get the step-8 read-back and step-9 "You're all set for {day and time}" line (`agent_prompt_realestate.md:159-170`); `send_notification` saves a recap but does not speak it (`voice/tools.py:249-252`). **Gap:** no spoken end-of-call recap is required on non-booking outcomes (callback, follow-up, not-interested). |

### P5-08 Closing Performance Metrics — 🟡 PARTIAL

Only incidental coverage exists: the deterministic QA rules `readback_gap`/`timezone_spoken` measure appointment-confirmation behavior per call, and outcomes aggregate per prompt version — but there is no closing-version concept and none of the specified metrics (next-action clarity, contact confirmation, follow-up permission, unresolved questions, premature hang-up, repetition, no-show rate) are tracked. Essentially the whole closing-metrics system remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Track clear next action, appointment confirmation accuracy, contact confirmation, follow-up permission, unresolved questions, premature hang-up, repetition and no-show rate by closing version. | 🟡 | Appointment-confirmation accuracy is approximated by `readback_gap`/`timezone_spoken` rules (`crm/services/call_evaluator.py:74-90`) aggregable per prompt version (`tenants/prompt_views.py:93-122`). Grepped `no_show`, `no-show`, `premature`, `repetition` metrics — nothing; no "closing version" exists anywhere. **Gap:** build closing-version attribution plus tracking for next action, contact confirmation, follow-up permission, unresolved questions, premature hang-up, repetition and no-show rate. |

---

## Phase 6 — Safe Self-Learning and Prompt Improvement

### P6-01 Expanded Call Quality Evaluation — 🟡 PARTIAL

A real evaluation pipeline exists (7 deterministic rules + LLM QA score, per-rule evidence, idempotent Celery task) but the 16-category explainable scorecard is not built; most named categories (opening, discovery, listening, memory, repetition, naturalness, interruption, closing) are unscored.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Score opening, relevance, discovery, listening, memory, repetition, fact accuracy, knowledge grounding, objections, tool use, booking, compliance, naturalness, interruption handling, closing, outcome. | 🟡 | `backend/crm/services/call_evaluator.py:51-142` scores 7 rules (hold_before_finalize, readback_gap, timezone_spoken, excluded_day, dnc, tool_failure_rate, reply_length) + `_llm_qa` ai_score/objection (`196-217`). **Gap:** add per-category scores for opening, discovery, listening, memory, repetition, knowledge grounding, naturalness, interruption handling, closing and outcome. |
| Store per-category evidence and improvement suggestions. | ✅ | `call_evaluator.py:62-63` stores {passed, evidence, weight} per rule into `CallAnalysis.rules`; `improvement_suggestions` persisted at `call_evaluator.py:179-181` (CallAnalysis field in `crm/models.py`). |
| Make evaluation jobs idempotent and retry-safe. | ✅ | `backend/crm/tasks.py:250-258 analyze_call_task` with autoretry_for/backoff/max_retries=3; `call_evaluator.py:156` `CallAnalysis.objects.update_or_create` makes re-runs duplicate-safe. |

### P6-02 Grounded Hallucination Detection — 🟡 PARTIAL

Only a transcript-only boolean `hallucination_detected` exists (LLM QA layer); the grounded evaluation against the full call package, exact-statement localization, and error-type taxonomy are all unbuilt, though the package pieces (script, trace, prompt_version) are already snapshotted on CallLog.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Provide prompt snapshot, pre-call memory, approved knowledge, tool results, call plan, availability results, transcript and post-call memory updates to the evaluator. | 🟡 | `call_evaluator.py:196-217 _llm_qa` sends ONLY transcript[:8000]. Inputs exist on CallLog (script, trace.tool_events, prompt_version — `crm/models.py`; `voice/postcall.py:51-86`) but are never fed to the judge. **Gap:** assemble the full call package (script, trace, KB, prompt snapshot) into the hallucination evaluator prompt. |
| Identify the exact unsupported statement and its transcript location. | ❌ | Grepped `hallucination` across backend: `_QA_SYS` (`call_evaluator.py:188-193`) outputs only a bool `hallucination_detected` — no statement text or transcript offset anywhere. **Gap:** extend the QA schema/model to return and store the unsupported statement plus its transcript turn/offset. |
| Separate factual hallucination from policy violation, misunderstanding and low-confidence transcription. | ❌ | Grepped `policy`, `misunderstand`, `low confidence`, `transcription` in `call_evaluator.py` and CallAnalysis fields — no error-type classification exists; only the single bool. **Gap:** add an error-type taxonomy field and classification logic to the evaluator. |

### P6-03 Lead-Specific Learning After Every Call — ❌ MISSING

No post-call next-interaction strategy exists. The per-lead artifacts that do exist (`Lead.call_script` pre-call plan from profile+KB in `voice/script.py`, generic `next_action` from `score_lead` in `voice/postcall.py:118-127`) are not derived from call outcomes and carry none of the required fields; nothing is versioned or cites supporting calls.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Record what worked, friction causes, lead values, questions not to repeat, likely next objection, best next opening, best offer, contact time and recommended next action. | ❌ | Grepped `strategy`, `learning`, `what_worked`, `next_interaction` across backend — only hits are unrelated (retry strategy comment in `voice/agent.py:75`). `postcall.save_call` sets only generic score_lead next_action + AI summary. **Gap:** build a post-call LeadStrategy generator persisting all nine fields per lead. |
| Keep this strategy tenant- and lead-specific. | ❌ | No strategy model exists in `backend/crm/models.py` (searched model list; nearest is `Lead.call_script`, a PRE-call plan from lead profile + KB, `voice/script.py:117-151`, not from call outcomes). **Gap:** store the strategy on a tenant+lead scoped model. |
| Version it and cite supporting calls. | ❌ | No versioned strategy artifact or supporting-call citation anywhere; `Lead.call_script` is a single overwritten JSON draft (`voice/script.py:154-170`). **Gap:** add versioning and supporting CallLog references to the strategy records. |

### P6-04 Prompt Proposal System — ❌ MISSING

There is no PromptProposal model or workflow anywhere in the backend; prompt changes go straight to live via AgentPrompt create/activate (`tenants/prompt_views.py`) with no proposal, review, or skill-area concept.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create PromptProposal with tenant, skill area, base version, proposed patch, reason, supporting calls, expected improvement, offline score, canary score, status, reviewer and promotion time. | ❌ | Grep `PromptProposal`, `proposal` (case-insensitive) across backend returned zero files. Expected in `crm/models.py` or `tenants/`; only AgentPrompt (name/content/version/is_active/weight) exists. **Gap:** build the PromptProposal model, API and review workflow. |
| Support opening, discovery, objection, booking, closing, knowledge, compliance and interruption skill areas. | ❌ | No skill-area enum or field exists; AgentPrompt is a monolithic content blob (`tenants/prompt_views.py:20-27`). **Gap:** add skill-area taxonomy to proposals/prompts. |
| Prevent customer-specific content from entering global proposals. | ❌ | No PII/customer-data screening exists for prompt content (searched `leak`, `pii`, `customer specific` in `tenants/` and `crm/`). **Gap:** add a customer-data leak check gating proposal creation/promotion. |

### P6-05 Learning Signal Clustering — ❌ MISSING

No learning-signal extraction or clustering exists at all; the only aggregation over call quality is per-prompt averages in `prompt_report` and per-brain metrics in `dashboard_views.py`.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Cluster signals such as long introductions, early budget questions, repeated questions, weak objections, confusing confirmations and excessive slot lists. | ❌ | Grep `cluster` across backend matched no clustering code (hits are unrelated words). No signal-extraction module under `crm/services/` or `voice/`. **Gap:** build signal extraction from CallAnalysis and a clustering job. |
| Require minimum evidence thresholds. | ❌ | No thresholding logic exists (nothing to threshold; no cluster model). **Gap:** add min-evidence gates before clusters can seed proposals. |
| Show supporting call examples and distribution across tenants, campaigns and lead types. | ❌ | No UI or API for signal clusters; `frontend/src` has no related page (searched `cluster`, `signal`). **Gap:** build the cluster browsing API and frontend view. |

### P6-06 Offline Prompt Evaluation — 🟡 PARTIAL

A serious offline eval harness exists (`manage.py eval_agent`: scripted scenario battery vs the live brain, pinned prompt/model/clock, deterministic + LLM-judge scoring, baseline diff with regression flagging, EvalRun persistence). Missing: historical-transcript replay, explicit opening/closing/length/cost comparison axes, and any proposal-gating/data-leak rejection since proposals don't exist.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Replay representative transcripts and simulations. | 🟡 | `backend/voice/eval/scenarios.py`: ~17 scripted-caller scenarios run against the real agent (`harness.py run_harness`); no historical-transcript replay — `--replay` appears only in a stale docstring (`report.py:6`), not in `eval_agent.py` args. **Gap:** add replay of real historical transcripts alongside the scripted simulations. |
| Compare old and new quality scores, tool calls, facts, compliance, opening, closing, length and cost. | 🟡 | `report.py:128-159 diff_baseline` compares per-check pass rates + judge medians + regressed scenarios; tool_calls captured (harness ScenarioReport), cost only pre-estimated (`eval_agent.py:87-95`). **Gap:** add explicit opening/closing/length/cost comparison dimensions to the baseline diff. |
| Run regression checks across all supported call types. | ✅ | `scenarios.py` battery spans objections, price bait, hard-stop, booking, returning callers etc.; `diff_baseline` flags pass→FAIL regressions (`report.py:140-155`); `eval_agent.py:122-123` exits nonzero on overall FAIL. |
| Reject proposals that leak customer data or reduce critical metrics. | ❌ | No proposal object exists to reject (P6-04 missing); the CommandError on FAIL (`eval_agent.py:122-123`) gates a manual run, not a proposal, and no customer-data-leak check exists in `voice/eval/checkers.py`. **Gap:** wire eval results into an automated proposal accept/reject gate including a data-leak check. |

### P6-07 Canary Testing and Automatic Rollback — 🟡 PARTIAL

Only a weighted-random A/B pool with per-version live attribution exists (`voice/tenancy.py active_prompt`, `CallLog.prompt`, `prompt_report`). Sticky per-lead assignment, sample-size/statistical thresholds, DNC/error/duration comparison, and automatic stop/rollback are all absent — the core canary machinery remains to be built.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Use sticky assignment per lead. | ❌ | `voice/tenancy.py:203-222 active_prompt` does `random.choices` per call with no lead key — the same lead can get a different variant each call. Grep `sticky` across backend: zero hits. **Gap:** key variant selection on a stable lead hash. |
| Maintain control and treatment groups. | 🟡 | Weighted multi-active AgentPrompt pool (`tenants/prompt_views.py:59-81`) with per-call attribution via `CallLog.prompt_id` (`voice/postcall.py:78`) approximates groups; no explicit control/treatment designation. **Gap:** model explicit control vs canary variants rather than a generic weighted pool. |
| Enforce minimum sample sizes and statistical/operational thresholds. | ❌ | No live-traffic threshold logic exists; Wilson bounds are offline-eval only (`voice/eval/harness.py:62-69`). Grep `sample_size`, `min_sample`, `threshold` in prompt/canary context: none. **Gap:** add min-N and significance gates before canary conclusions. |
| Compare conversion, errors, hallucination, DNC, duration and booking accuracy. | 🟡 | `tenants/prompt_views.py:86-125 prompt_report` compares per-version calls, booking_rate, avg_ai_score, objection, hallucination_rate; no per-version error, DNC or duration comparison. **Gap:** add error/DNC/duration metrics per variant. |
| Automatically stop or roll back unsafe variants. | ❌ | Grep `rollback`, `roll back` across backend: only a `pg_locks.py` comment and harness transaction rollback. `_maybe_quality_alert` (`call_evaluator.py:220-243`) warns per-call but never deactivates a prompt. **Gap:** build a guardrail monitor that auto-deactivates a failing variant and reverts to control. |

### P6-08 Prompt Management Dashboard — 🟡 PARTIAL

A real Prompts page exists (`frontend/src/pages/Prompts.tsx`) with version CRUD, activate/deactivate, weights, and a live A/B results table (calls, booking, QA, objection, hallucination). Missing: opening/closing metrics, approve/reject/rollback actions (no proposals), version diff view, and any audit trail of prompt changes.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Show active versions, weights, call count, conversion, quality, hallucination, objection, opening and closing metrics. | 🟡 | `frontend/src/pages/Prompts.tsx:124-155` shows active state/weight/version; PromptResults (`163-200`) renders calls, booking %, QA, objection, hallucination from `/api/prompts/report`. No opening/closing metrics (backend doesn't compute them). **Gap:** add opening/closing quality metrics end-to-end. |
| Allow approve, reject, activate, pause and rollback actions. | 🟡 | Activate/deactivate (pause) wired in `Prompts.tsx:36-40` + `tenants/prompt_views.py:59-81,128-139`; delete exists. No approve/reject (no proposals) and no one-click rollback to a prior version. **Gap:** add proposal approve/reject and version rollback actions. |
| Display version diff and supporting evidence. | ❌ | `Prompts.tsx` renders each version's raw content in a `<pre>` (`151-153`); grepped `diff` in `frontend/src` — no diff component; no supporting-call evidence view. **Gap:** build a side-by-side version diff with linked supporting calls. |
| Audit every production prompt change. | ❌ | `tenants/prompt_views.py` imports nothing from `tenants/audit.py`; activate/deactivate/create/delete write no AuditLog rows (verified by grep `audit` in `prompt_views.py` and `AgentPrompt` in `tenants/`). **Gap:** log every prompt create/activate/deactivate/delete to the existing AuditLog. |

---

## Phase 7 — Natural, Accurate Sales Conversations

**Critical context:** the realtime audio bridge is removed on this tree (`api/tests/test_realtime.py` pins the route removal). Today's runtime is carrier **ConversationRelay text**: Twilio/Telnyx do STT+TTS, our LLM works in text over WebSocket (`voice/relay_server.py`), with token streaming off by default.

### P7-01 Realtime Voice Configuration — 🟡 PARTIAL

Per-tenant model/voice/language config exists (`brain_provider`/`brain_model`, `tts_voice`, `telnyx_tts_voice`, `enabled_languages`), but none of the runtime voice-behavior knobs (speed, VAD, silence, interruption sensitivity, max lengths, noise, fallback) are configurable, and the realtime runtime itself was removed. Biggest work: build the full per-tenant voice-behavior settings surface and snapshot it per call.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Configure model, voice, language, speech speed, interruption sensitivity, silence duration, VAD mode, max response length, max call duration, background-noise handling and fallback mode. | 🟡 | Per-tenant model/voice/language: `tenants/config_views.py AgentConfigSerializer` (brain_provider), `voice/tenancy.py:91-95,180-185` (tts_voice/telnyx_voice); interrupt sensitivity is global env only (`config/settings.py:412-414`). **Gap:** no config (tenant or global) for speech speed (`state.py:87` notes Telnyx TTS speed is fixed), silence duration, VAD mode, max response length, max call duration, or background-noise handling; fallback only as global `MIDCALL_BRAIN_FALLBACK` env (`settings.py:145`). |
| Remove hardcoded preview model and voice defaults from production behaviour. | 🟡 | Realtime preview model gone with the removed realtime bridge (`api/tests/test_realtime.py` docstring), but hardcoded defaults remain: "marin" (`voice/tenancy.py:198`), "gpt-4o-mini" (`settings.py:400`), "en-US-Journey-O" (`settings.py:408`). **Gap:** hardcoded voice/model fallback defaults still ship as production behaviour; TenantConfig has no `realtime_voice` field (read via getattr, `tenancy.py:193-197`). |
| Snapshot the configuration on every call. | 🟡 | CallLog snapshots brain_provider/brain_model/brain_selection_source/voice_runtime (`crm/migrations/0021`) and the call script (`crm/services/telephony.py`). **Gap:** voice id, language, interruption/VAD/speed settings are not snapshotted per call — only brain fields and script are. |

### P7-02 Full Realtime Interruption Handling — 🟡 PARTIAL

Text-relay barge-in exists: the carrier stops TTS and `agent.apply_interrupt` truncates the unheard assistant content and rebuilds the transcript (tested). But there is no realtime audio pipeline, no model-response cancellation (streaming is off by default and barge-in explicitly "not hardened"), no played-audio tracking, and no tests across sensitivity levels. Biggest work: harden streaming-mode cancellation/duplicate-audio handling and test sensitivity settings.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Clear carrier playback, cancel the active model response, track played audio, truncate unheard assistant content and rebuild the transcript accurately. | 🟡 | `voice/agent.py:683-711 apply_interrupt` truncates last assistant msg + transcript from `utteranceUntilInterrupt`; relay wires it at `voice/relay_server.py:596-603`; carrier clears playback natively (TwiML interruptible attrs, `relay_server.py:141-171`). **Gap:** no active-model-response cancellation (whole-reply mode; streaming off by default, `settings.py:150`) and no played-audio tracking — the runtime is carrier-text, not realtime audio. |
| Prevent duplicate audio after cancellation. | 🟡 | Whole-reply mode sidesteps duplication (`settings.py:146-150`); streaming path sends interruptible/preemptible tokens (`relay_server.py:527-548`). **Gap:** no explicit duplicate-audio prevention; `settings.py` comment admits streaming barge-in is unhardened ("Re-enable + harden barge-in later"). |
| Test low, normal and aggressive interruption settings. | ❌ | Grepped `interruptSensitivity`, `INTERRUPT_SENSITIVITY`, `utteranceUntilInterrupt` in `backend/api/tests` — no matches; ApplyInterruptTests (`test_pipeline.py:2300`) only cover truncation semantics. **Gap:** no tests exercising low/medium/high INTERRUPT_SENSITIVITY behaviour; would be expected alongside ApplyInterruptTests in `api/tests`. |

### P7-03 Carrier Adapter Layer — 🟡 PARTIAL

No carrier adapter classes exist anywhere — provider logic is inline if/elif branches in `relay_server._twiml`, `retell.py` dial dispatch, and separate `telephony`/`telephony_telnyx` services; the only "adapters" are LLM brain adapters. Biggest work: the entire adapter abstraction (base/Twilio/Telnyx/Retell classes, normalized media events, protocol replay tests).

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Create base, Twilio, Telnyx and Retell adapters. | ❌ | Grepped `adapter`, `class .*Adapter` across backend — only `voice/brains/openai_brain.py` (an LLM brain adapter, not carrier); no `voice/adapters` module; dial dispatch is if/elif on `settings.VOICE['PROVIDER']` in `crm/services/retell.py`. **Gap:** build the base + per-carrier adapter classes; nothing exists. |
| Normalise audio, start, media, mark, interruption, stop and error events. | 🟡 | One WS handler serves both Twilio and Telnyx relay protocols with unified setup/prompt/interrupt message handling (`voice/relay_server.py:63-74, 596-603`). **Gap:** normalization is incidental (both carriers speak ConversationRelay-style text protocol); no audio/media/mark event handling at all — the realtime media routes were removed (`test_realtime.py`). |
| Keep provider TwiML/TeXML and codec rules inside adapters. | 🟡 | TwiML/TeXML rendering centralized in `relay_server._twiml` with per-provider branches (`voice/relay_server.py:125-171`); Telnyx TeXML dial in `crm/services/telephony_telnyx.py`. **Gap:** provider rules live in inline `if provider=='telnyx'` branches, not adapter classes; codec rules absent (no audio path). |
| Add protocol replay tests for each provider. | ❌ | Searched `api/tests` for adapter/replay/protocol tests — `test_pipeline.py` has TwiML injection and route tests, `test_realtime.py` pins route removal; no per-provider protocol replay suites. **Gap:** write replay tests of each carrier's event stream; expected under `backend/api/tests` once adapters exist. |

### P7-04 Smart Question Selection — 🟡 PARTIAL

Question behaviour is entirely prompt-driven (one-question rules, don't re-ask, hesitation nudge cap, frustration de-escalation) plus per-lead script questions injected "as the conversation allows"; there is no selection engine using stage/facts/gaps/sentiment/duration/readiness. Biggest work: a deterministic question-selection component and NBA-linked prioritisation.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Ask one question at a time. | ✅ | `knowledge/agent_prompt_realestate.md:43-48` ("ONE idea per sentence", "ask ONE concrete question"); `voice/agent.py:461 _DELIVERY_SIMPLIFY` "Never bundle several points into one reply"; `agent.py:277` "ask ONE concrete scheduling question". |
| Never repeat confirmed answers unnecessarily. | 🟡 | `agent_prompt_realestate.md:210` "do NOT re-ask questions you already have answers to"; returning-caller history block "don't re-qualify from scratch" (`voice/agent.py:257`); known-caller context injected (`agent.py:296-303`). **Gap:** prompt guidance only — no structured tracking of confirmed facts that gates which questions are still askable. |
| Stop qualification when the lead is ready to book. | 🟡 | Booking-first prompt flow ("Every reply should move the call one step closer to a booked consultation", `agent_prompt_realestate.md:93`); next-slots injected up front (`agent.py:120-127`). **Gap:** no readiness signal/detection that explicitly halts remaining qualification questions; relies on model judgment. |
| Prioritise questions that change the next best action. | ❌ | Grepped `next_best_action`, `recommend` across backend — only rule-based `lead_score.py` post-call scoring; no question-prioritisation logic anywhere in `voice/`. **Gap:** requires an NBA engine (P7-06) plus question-impact ranking; neither exists. |
| Reduce or skip optional questions when the lead shows impatience. | 🟡 | Frustration de-escalation rules (`agent_prompt_realestate.md:60-67`), `note_hesitation` nudge cap (`voice/tools.py`), confusion-driven `_DELIVERY_SIMPLIFY` (`agent.py:456-462`). **Gap:** handles frustration/hesitation/confusion, but no impatience detection that shortens or skips the optional question set. |

### P7-05 Objection Intelligence — 🟡 PARTIAL

Only per-lead script objections ({trigger,response} pairs on `Lead.call_script`, editable in `LeadDetail.tsx`) and an LLM-derived `objection_handling_score` per call exist; there is no objection library model, no per-objection evidence capture, and no approval workflow. Biggest work: the library model with the full field set plus the approval/promotion pipeline.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Store objection type, example phrases, acknowledgement, clarifying question, approved response, prohibited claims, next action, success rate, tenant, industry and stage. | 🟡 | `crm/models.py:215-216` call_script objections [{trigger,response}] per lead, rendered into the prompt (`voice/agent.py:188-195`), editable in `frontend/src/pages/LeadDetail.tsx:687`. **Gap:** no library model: missing type, acknowledgement, clarifying question, prohibited claims, next action, success rate, tenant/industry/stage scoping — only free-form trigger→response pairs per lead. |
| Capture objection evidence during calls. | 🟡 | `CallAnalysis.objection_handling_score` set by LLM QA (`crm/services/call_evaluator.py:178`, `crm/models.py:608`); aggregated as avg_objection_score per prompt version (`frontend/src/pages/Prompts.tsx:191`). **Gap:** only a 1-100 score is captured — no per-objection evidence records (which objection, phrase, response used, outcome). |
| Require approval before promoting new global responses. | ❌ | Grepped `objection` across backend (14 files) — no approval/promotion model or workflow; objections are per-lead script fields with direct edit only. **Gap:** build the approval workflow and a global/shared objection-response store; expected in crm or tenants models + admin/API. |

### P7-06 Next Best Action Engine — 🟡 PARTIAL

A primitive rule-based `score_lead` maps disposition + timeline + appointment_interest to a free-text `Lead.next_action` string, but it uses none of the richer signals, has no typed outcome set (no send-information/ask-missing-question/pause), and stores no reason or confidence. Biggest work: a real NBA engine with the full signal set and reason/confidence persistence.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Use lead stage, intent, engagement, urgency, past outcomes, objection, appointment, channel preference, time since contact and tenant rules. | 🟡 | `crm/services/lead_score.py:24-55 score_lead` uses only disposition + timeline + appointment_interest; applied post-call in `voice/postcall.py:118-126` and `api/views.py:419-422`. **Gap:** engagement, past outcomes, objections, channel preference, time-since-contact and per-tenant rules are not inputs; scheduler/tools set next_action ad hoc (`scheduler.py:67-70`, `tools.py:1257`). |
| Support call now, callback, send information, ask one missing question, book, transfer, nurture, pause and stop-contact outcomes. | 🟡 | `lead_score.py:33-55` emits transfer/booking, callback, retry, nurture, suppress/stop, manual review as free-text next_action strings on Lead (`crm/models.py:209`). **Gap:** no typed outcome enum; "send information", "ask one missing question" and "pause" outcomes do not exist; actions are unstructured CharField text. |
| Store the reason and confidence for every recommendation. | ❌ | `Lead.next_action` is a bare CharField(120) (`crm/models.py:209`); grep `confidence` in `backend/crm` hits only `datetime_resolver.py` — no reason/confidence fields on Lead or any recommendation model. **Gap:** add a recommendation record (or fields) persisting reason + confidence per NBA output. |

---

## Phase 8 — Knowledge Accuracy and RAG Upgrade

Note: `backend/knowledge/` is not a Django app — it holds bundled markdown files. The real KB is `tenants.KnowledgeSource` + `crm.KnowledgeChunk` + `voice/{ingest,rag,extract}.py`.

### P8-01 Knowledge Approval Workflow — 🟡 PARTIAL

Only baseline KB source storage and a rebuild audit event exist; there is no approval lifecycle at all. Biggest remaining work: add Draft/Approved/Rejected/Expired states plus approver/region/service/category/version metadata, gate retrieval on approval, and audit approval actions.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Support Draft, Approved, Rejected and Expired states. | ❌ | Searched `Draft`, `Approved`, `Rejected`, `Expired` repo-wide; `KnowledgeSource.status` is only pending/ingested/error (`backend/tenants/models.py:184`) and `KnowledgeChunk` (`backend/crm/models.py:727-740`) has no status field. **Gap:** add an approval-state field/lifecycle to knowledge sources/chunks and enforce it in ingestion and retrieval. |
| Store source URL, title, approver, dates, tenant, region, service, fact category and version. | 🟡 | KnowledgeSource stores tenant, url, title, created_at, kind, file sha256/size (`backend/tenants/models.py:175-189`). **Gap:** add approver, approval/expiry dates, region, service, fact category and version fields. |
| Treat newly crawled website content as draft until approved. | ❌ | `rebuild_knowledge` (`backend/voice/ingest.py`) writes chunks directly; `rag.search` (`backend/voice/rag.py:141-162`) retrieves all tenant chunks with no approval filter. No draft gating found (grep `draft`). **Gap:** quarantine newly crawled content in a draft state excluded from live retrieval until approved. |
| Audit approvals and changes. | 🟡 | Only `audit.log('kb.rebuilt', ...)` at `backend/tenants/kb_views.py:131`; no approval events exist because there is no approval flow. **Gap:** emit audit events for approve/reject/expire and per-fact changes once the workflow exists. |

### P8-02 Hybrid Knowledge Retrieval — 🟡 PARTIAL

Retrieval is pure in-Python cosine similarity over JSON embeddings with a `[source]` prefix injected into the prompt. Biggest remaining work: keyword/metadata/priority/freshness/approval signals, a reranking stage, structured per-answer citations, and retrieval-quality metrics (plus a real vector index).

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Use keyword search, vector similarity, metadata filters, source priority, freshness and approval state. | 🟡 | Vector similarity only: cosine over `KnowledgeChunk.embedding`, tenant filter (`backend/voice/rag.py:141-162`); embeddings are JSONField, no pgvector (`backend/crm/migrations/0004_knowledgechunk.py`). Grep `bm25`, `keyword`, `lexical` found no retrieval code. **Gap:** add lexical search, metadata/priority/freshness/approval signals and fuse them with the vector score. |
| Rerank retrieved results before prompt injection. | ❌ | Grep `rerank`, `hybrid` hit no backend code; `rag.search` sorts by raw cosine and slices top-k (`backend/voice/rag.py:160-162`), `context_for` joins hits directly (`rag.py:165-170`). **Gap:** add a reranking stage (cross-encoder or LLM rerank) between retrieval and prompt injection. |
| Return internal citations for every factual answer. | 🟡 | `context_for` prefixes each chunk with `[source]` in the injected context (`backend/voice/rag.py:170`); `_lookup_info` passes it to the model (`backend/voice/tools.py:1093-1103`). No structured citations stored per answer. **Gap:** track which chunks backed each spoken factual answer and persist/return them as citations. |
| Measure retrieval quality and latency. | 🟡 | Generic per-tool `latency_ms` logged and persisted to `CallLog.trace` for lookup_info calls (`backend/voice/tools.py:1412-1420`); grep `retrieval` found no quality metric or eval. **Gap:** add retrieval-specific quality metrics (hit rate/relevance evals) and dedicated retrieval latency measurement. |

### P8-03 Knowledge Conflict Detection — ❌ MISSING

No knowledge-conflict code exists anywhere; all "conflict" hits are booking-slot conflicts. Everything must be built: fact extraction/comparison, publication blocking, and a review queue with authoritative-value resolution.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Identify conflicting hours, contact details, service areas, offers, pricing and policies. | ❌ | Grep `conflict`, `contradict` across backend hits only booking/idempotency conflicts (e.g. `crm/services/scheduling.py`, `booking.py`); no fact-comparison module under `voice/` or `crm/`. **Gap:** build fact extraction and cross-source contradiction detection for hours, contacts, areas, offers, pricing, policies. |
| Block automatic publication of unresolved conflicts. | ❌ | `rebuild_knowledge` (`backend/voice/ingest.py`) atomically replaces all tenant chunks unconditionally; no gating logic found (grep `block`, `publish` in ingest/kb paths). **Gap:** gate chunk publication on conflict resolution status. |
| Create a review queue and record the selected authoritative value. | ❌ | Grep `review queue`, `authoritative` matches only roadmap text and unrelated ADR/scheduler comments; no model, endpoint or frontend page for a knowledge review queue. **Gap:** add a conflict review-queue model, API and UI recording the chosen authoritative value. |

### P8-04 Knowledge Freshness Monitoring — ❌ MISSING

Only a `kb_last_ingested` timestamp (shown as "last built" in Settings) exists; there are no scheduled checks, notifications, or diffs. Everything from the requirements — periodic change/broken-URL detection, tenant notification, and approved-vs-crawled diffing — remains to build.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Schedule checks for website changes, broken URLs, source removal and review age. | ❌ | Celery beat schedule (`backend/config/celery.py:68-92`) has scheduler/sheets/recordings/idempotency/reconcile tasks only — no KB task; grep `kb`, `knowledge` in `crm/tasks.py` returned nothing. Rebuild is manual via POST (`tenants/kb_views.py`). **Gap:** add a scheduled task that re-crawls sources, detects changes/broken URLs/removals and flags stale reviews. |
| Notify the tenant before replacing approved facts. | ❌ | `rebuild_knowledge` (`backend/voice/ingest.py`) deletes and replaces tenant chunks with no notification hook; grep `notify` shows only booking/callback notifications (`crm/tasks.py notify_booking`). **Gap:** add a pre-replacement notification (email/webhook/in-app) when a rebuild would change approved facts. |
| Show diffs between approved and newly crawled content. | ❌ | No diff code (grep `diff` hits unrelated files); frontend KnowledgeCard (`frontend/src/pages/Settings.tsx:39-147`) shows only source list and "last built" timestamp from `kb_last_ingested`. **Gap:** build diff computation between approved and freshly crawled content plus a frontend view to display it. |

---

## Phase 9 — Testing, Measurement and Production Certification

Test layout: single directory `backend/api/tests/` (38 files); CI runs on SQLite with the four true-concurrency race tests gated to CI Postgres; the frontend job is build-only. Note: the prior audit's ~494-test count could not be re-verified during reconciliation.

**Frontend testing: there is no test runner at all.** Verified directly against the tree during the gap-fill pass:

| Check | Result |
|---|---|
| Test framework in `frontend/package.json` devDependencies | **None.** Dev deps are `@types/react`, `@types/react-dom`, `@vitejs/plugin-react`, `autoprefixer`, `postcss`, `tailwindcss`, `typescript`, `vite` — no vitest, jest, @testing-library, playwright or cypress. |
| npm `test` script | **Absent.** Scripts are only `dev`, `build`, `preview`, `typecheck`, `lint`. |
| Test/spec files anywhere under `frontend/` | **Zero.** Recursive search for `*.test.*`, `*.spec.*`, `vitest.config*`, `jest.config*`, `playwright.config*`, `cypress.config*` (excluding `node_modules`) returns no matches across all 43 `src` files. |
| Lint | `"lint": "npm run typecheck"` — **lint is an alias for `tsc -b`**; ESLint is not installed. `ARCHITECTURE_CURRENT` §18's "no lint script yet" is stale in letter but right in spirit: the script exists and runs no linter. |
| CI frontend job (`.github/workflows/ci.yml:131-146`) | `npm ci` then `npm run build` (`tsc -b && vite build`). Type-check + production build only. Nothing asserts runtime behaviour of any component. |

Consequence for the whole Phase-3/Phase-4 dashboard backlog: **every operator page this document says must be built would ship with zero automated frontend verification.** Adding a runner (vitest + @testing-library/react is the lowest-friction fit for the existing Vite/TS setup) is a prerequisite for the flags/suppression/health/DLQ pages, not a follow-up to them.

**CI trigger drift (affects every Phase 9 claim of "covered by CI").** `ci.yml:20` fires on push to `[main, "swapnil/**", "merge/**"]`. The audited branch is `fix/phase1b-merge-audit-fixes`, and the branch every completion report certifies (`integrate/**`) is likewise absent — **no push to the branch this work actually lands on runs CI**; only a PR targeting `main` does. `release.yml` triggers only on push to `main`, which every repository doc describes as frozen at Phase 0 (`874e637`), so **the certified release pipeline has never run on real content.**

### P9-01 Tenant Isolation Test Suite — 🟡 PARTIAL

A substantial isolation suite exists (`backend/api/tests/test_isolation.py`, `test_tenant_safety.py`) covering leads, appointments, prompts, knowledge/RAG, calls, webhooks and voice tools with fail-closed behavior. Biggest remaining work: security-event logging for denied cross-tenant attempts, and isolation coverage for memory, custom questions/answers and recordings (those features/tests do not exist).

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Cover leads, memory, questions, answers, appointments, prompts, knowledge, recordings, calls, webhooks and tools. | 🟡 | `backend/api/tests/test_isolation.py:90-543` (leads, appointments, RAG/knowledge, CallLog, voice.tools get_lead/save_call, Retell webhook); `test_prompts.py:33` tenant-scoped prompts; `api/views.py:630` recording endpoint tenant-filtered. **Gap:** no isolation tests for memory, questions/answers (no Memory/CustomQuestion models exist) or cross-tenant recording access. |
| Test missing tenant context, forged IDs and cross-tenant phone matches. | ✅ | `backend/api/tests/test_tenant_safety.py:32` (`for_tenant(None)` fails closed), `:49` (same phone in two tenants resolves in-tenant); `test_isolation.py:505,517,529` (forged cross-tenant lead_id in tools, save_call, webhook metadata all rejected). |
| Fail closed and log security events. | 🟡 | Fail-closed proven: `test_tenant_safety.py:32`, `test_isolation.py:505-543` (empty qs, 404s, no writes). Only security audit is staff scope=all view: `backend/api/log_views.py:38` AuditLog `platform.cross_tenant_view`. **Gap:** no security-event logging when forged-ID / cross-tenant attempts are denied (grep `security_event`, "security event" across `api/`, `voice/`, `crm/` returns nothing). |

### P9-02 Sales Conversation Evaluation Dataset — 🟡 PARTIAL

A real scripted eval battery exists (`backend/voice/eval/scenarios.py`, 18 scenarios with deterministic checkers and an LLM judge via `manage.py eval_agent`), but it covers roughly a third of the mandated scenario types and has no custom-question scenarios. Biggest remaining work: add wrong-person, busy, angry, interruption, accent/noise, email-spelling, corrections, appointment-change, transfer, provider-failure and tool-failure scenarios plus stage-progression expectations.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Include caller types: new buyer/seller, returning, wrong person, busy, angry, interruptions, accent, noise, email spelling, corrections, appt changes, DNC, transfer, legal, objections, failures. | 🟡 | `backend/voice/eval/scenarios.py:47-235` — 18 scenarios: objections, DNC hard-stop, legal question, returning caller, unavailable time, buyer/seller personas, AI disclosure, fair-housing bait. **Gap:** missing wrong person, busy, angry, interruptions, accent, noise, email spelling, corrections, appointment changes, transfer, provider failure, tool failure — grep of those terms in `scenarios.py` returns nothing. |
| Define expected facts, tool calls, prohibited statements, stage progression and outcome for each scenario. | 🟡 | `scenarios.py:21-43` — `Turn.expect_any` (approved facts), checks (prohibited: no_price_number, no_market_promise), `Scenario.scenario_checks` (outcomes: s_dnc_honored, availability-before-book tool ordering) in `voice/eval/checkers.py`. **Gap:** no stage-progression model and no general expected-tool-call spec per scenario (only two scenario-level outcome/ordering checkers). |
| Include custom-question execution and answer validation scenarios. | ❌ | Grep `custom_question`, `question_set` across `backend/` (excluding venv) returns zero hits; no CustomQuestion model in `crm/models.py` — the feature does not exist. Would be expected in `voice/eval/scenarios.py`. **Gap:** build the custom-question feature first, then add execution/answer-validation eval scenarios. |

### P9-03 End-to-End Automated Call Tests — 🟡 PARTIAL

Broad in-process automated tests cover both providers' text-mode TwiML/TeXML contracts, transfer, booking/reschedule races, DNC, interruption, recording ingestion and post-call extraction, plus a named stakeholder regression battery. Biggest remaining work: voicemail tests, custom-question/answer-capture flows, and scheduled canary calls with failure alerting (none exist).

**Gap-fill addition — the "end-to-end" in this task stops at the Django boundary.** Every test cited below is an in-process Django/pytest-style unit or contract test. There is **no frontend test runner of any kind** (`frontend/package.json` has no test framework in devDependencies, no `test` script, and zero `*.test.*`/`*.spec.*` files exist under `frontend/`; the CI frontend job runs `tsc -b && vite build` only — see the Phase 9 preamble table). So no "end-to-end" path in this repository ever traverses the browser: a call can be verified from webhook to `CallLog` row, but never from operator click to rendered result. Any future E2E harness (Playwright against a seeded staging stack) has to be built from nothing.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Test Twilio and Telnyx text and Realtime modes. | 🟡 | `backend/api/tests/test_twiml_parity.py:61-138` (both providers render identically, injection-safe); `test_realtime.py:62` (Twilio redirect), `:74` (Telnyx TeXML), `:91` (ConversationRelay routes); `test_twiml_contract.py`. **Gap:** coverage is webhook/contract-level unit tests; no true synthetic end-to-end call run per provider x mode combination. |
| Test inbound, outbound, booking, rescheduling, DNC, transfer, voicemail, interruption, recording and post-call extraction. | 🟡 | `test_regression_scenarios.py` (booking races, mid-readback interrupt, DNC lifecycle, failed transfer); `test_dnc.py:42`; `test_concurrency.py:149` (reschedule); `test_pipeline.py:309` (save_call), `:1538` (recordings); `test_fn_hardening.py:191` (inbound). **Gap:** voicemail is only a Disposition enum (`crm/models.py:106`) — grep `voicemail` in `api/tests` returns nothing; no voicemail-flow tests. |
| Test custom questions, answer capture, call notes and appointment brief generation. | 🟡 | Brief generation tested: `test_pipeline.py:1339` (`test_create_human_followup_files_the_brief`) and `test_regression_scenarios.py:300-320`; post-call summary via `voice.postcall save_call` (`test_pipeline.py:309-337`). **Gap:** custom questions and structured answer capture do not exist (grep `custom_question` empty); no dedicated call-notes generation tests. |
| Run scheduled canary calls and alert on failures. | ❌ | Grep `canary`, `synthetic` across backend (excluding venv) hits only venv/test docstrings; `config/celery.py` beat_schedule has no canary task; grep `alert` finds only a docstring in `api/views.py:214`. Expected in `config/celery.py` + a `voice/` canary module. **Gap:** build a scheduled canary-call task and a failure alerting channel. |

### P9-04 Sales Performance Dashboard — 🟡 PARTIAL

A working dashboard exists end-to-end (funnel + KPI cards + OpenAI-vs-Gemini brain comparison in `frontend/src/pages/Overview.tsx` over `backend/api/dashboard_views.py`, plus a per-prompt performance report on `Prompts.tsx`). Biggest remaining work: transfer/callback/DNC/no-answer rates, cost-per-qualified-lead and cost-per-appointment metrics, and any filtering (date/campaign/question set/prompt/model/provider) — none are implemented.

| Requirement | Verdict | Evidence / gap |
|---|---|---|
| Show contact, meaningful conversation, appointment, transfer, callback, DNC and no-answer rates. | 🟡 | `backend/api/dashboard_views.py:44-86` (funnel: contact/answer/qualify/book rates) rendered at `frontend/src/pages/Overview.tsx:277-318`; KPI cards `Overview.tsx:120`; `api/views.py:1736 /api/metrics`. **Gap:** no transfer, callback, DNC or no-answer rates surfaced, though Disposition choices exist (`crm/models.py:106`) — add disposition-rate aggregation and UI. |
| Show duration, opening success, closing success, information completeness, memory corrections, objection success, prompt performance, provider performance and model performance. | 🟡 | `dashboard_views.py:87-135 metrics_by_brain` (avg duration, ai_score, objection score, hallucination rate, LLM latency per brain) shown in `Overview.tsx:210-242`; prompt performance via `tenants/prompt_views.py:86` shown in `Prompts.tsx:164`. **Gap:** no opening/closing success, information completeness, or memory-corrections metrics; provider/model performance limited to the two-brain comparison. |
| Show cost per qualified lead and cost per appointment. | ❌ | Grep `cost_per`, "cost per" across backend (excluding venv) and grep `cost` across `frontend/src` return zero hits; would be expected in `api/dashboard_views.py` and `Overview.tsx`. **Gap:** build call/LLM cost accounting and cost-per-qualified-lead / cost-per-appointment aggregates plus UI. |
| Allow filtering by tenant, campaign, question set, prompt, model, provider and date. | ❌ | No `request.GET` filter params in `dashboard_views.py` metrics endpoints (only the exports entity param); `Overview.tsx` has no date/campaign/prompt/model/provider filter controls (grep `date_from`, `campaign` empty). Tenant scoping is implicit auth only. **Gap:** add filter query params (date, prompt, model, provider) to metrics endpoints and filter controls in the UI; campaign and question-set concepts do not exist yet. |

---

## Corrections vs previous audit

Adversarial reconciliation compared this audit against the previous version of this document. Cases where the **previous document was wrong** and this audit corrects it (no `both_wrong` cases occurred):

1. **P3-02 flags endpoint URL.** The prior doc cited `GET/POST /api/tenants/admin/flags`; that route does not exist. `tenants.urls` is included at prefix `api/` (`backend/config/urls.py:8`), so the actual route is **`/api/admin/flags`** (`backend/tenants/urls.py:73`).
2. **P3-02 "backend complete" overstated.** The resolver honors user-scoped rows (`backend/tenants/flags.py:15`), but the staff POST endpoint accepts only key/enabled/tenant_slug/environment/rollout_percent/note — no user parameter (`backend/tenants/admin_views.py:110-127`) — so **user-scope flags cannot be created through the API**.
3. **P3-10 status downgraded from PARTIAL to MISSING.** Every P3-10 requirement is execute-and-record-evidence; zero checkboxes ticked, every evidence cell empty, sign-off blank (`docs/operations/STAGING_CERTIFICATION.md:20-65, 83-90`). A plan document satisfies none of the requirements; only the automated-suite bullet retains PARTIAL credit.
4. **P4-07 tool undercount.** The prior doc claimed only `mark_dnc` existed of the 11 requested tools. `create_human_followup` (direct equivalent of `request_human_followup`) and `schedule_callback` (close analogue of `record_followup_commitment`) both exist as schema-declared, registered handlers (`backend/voice/tools.py:1125, 1232, 1301`; registry `:1349-1355`; schemas `:288,324,352`).
5. **Status-label thresholds: P3-08, P4-09, P4-14, P4-16 upgraded from MISSING to PARTIAL.** The prior doc's own bullets already listed real partial artifacts, verified in code: conditional private-ACL S3 `STORAGES` config with prod boot validation and `RECORDING_RETENTION_DAYS` (`backend/config/settings.py:171,176-199`); `lead_script` GET/PATCH/generate endpoints editing `Lead.call_script` (`backend/api/views.py:1442-1476`); `normalize_phone`/`normalize_email` + money/date parsers (`backend/crm/utils/validate.py:6,33`); per-call script snapshot (`backend/crm/models.py:216,376`). The underlying facts in both documents agree — only the labels changed.

Conversely, the reconciler found **three places where the previous document was right and the new audit overstated**; these are preserved as inline "⚠ Reconciler caveat" notes above rather than verdict changes: (a) P3-01 — SMS/email usage callers pass no `external_ref` and are not duplicate-safe *(resolved 2026-07-27: all three now pass real refs — see the P3-01 section)*; (b) P3-02 — SMS and email share a single `messaging` kill-switch key and cannot be stopped independently; (c) P3-10 — the certification plan contains no telephony/booking scenario rows at all.

**Reconciliation coverage limit:** the new-audit verdict stream was truncated mid-P4-17 during reconciliation, so prior-doc claims for P4-18 through P9-04 (including the ~494-test count and the no-Realtime-path claim) were not adversarially re-verified. The reconciler did independently confirm two prior defects (campaign_views broken imports; `inbound_calls` flag unenforced), retained below.

**Partially closed by the gap-fill pass.** The ~494-test count is now confirmed (**38 test modules / 494 `def test_` methods**), and the no-Realtime-path claim is confirmed at the strongest possible level: `voice/realtime.py` was **deleted** at `160aa42`, not merely unrouted — six `docs/` files still describe it as parked in-tree. Every claimed defect (old and new) was additionally put through two-reviewer adversarial refutation; results in [Verified defects](#verified-defects-adversarially-confirmed) and [Claims that did not survive verification](#claims-that-did-not-survive-verification).

---

## Verified defects (adversarially confirmed)

Every defect in this section survived an independent refutation attempt by **two reviewers each**, who were tasked with disproving the finding rather than confirming it. Where the two reviewers disagreed on blast radius, the narrower (more conservative) reading is recorded. Severity here is *exploitability-weighted*, not worst-case: a defect reachable only with an operator secret is not rated the same as one reachable by a caller.

Two items were additionally hand-verified by the lead auditor and are marked **[lead-verified]**.

Ordered critical-first.

---

### V1 — Cross-tenant write hole in `fn_log_callback` — **HIGH** · 2/2 reviewers confirmed · **[lead-verified]**

**What is wrong.** `fn_log_callback` resolves the target lead by **raw global integer id with no tenant filter**, then writes four fields to it:

```python
# backend/api/views.py:927
lead = Lead.objects.filter(id=int(args.get("lead_id"))).first()
# :932-936
lead.callback_datetime = ...
lead.next_action = ...            # attacker-supplied free text
lead.status = "callback"
lead.disposition = Disposition.CALLBACK
lead.save()
```

Every sibling `fn_*` handler — `fn_mark_dnc` (`:948`), `fn_appointment_booking` (`:967`), `fn_book_appointment` (`:855`) — routes the identical lookup through the tenant-scoped `_resolve_lead` (`:1035-1073`), whose lookup is `_scoped(Lead.objects.filter(id=int(args["lead_id"])))` with `_scoped = qs.filter(tenant_id=tenant_id)`. `_function_args` (`:1262`) already builds `args["_tenant_id"]` from the call's metadata **for exactly this purpose**; `fn_log_callback` is the one handler that never reads it. **This is the lead auditor's hand-verified finding: a raw unscoped id write in one handler, sitting beside a tenant-scoped `_resolve_lead` in its sibling.**

**Why no mitigation catches it.** `Lead.objects` is a `TenantScopedManager`, but `.filter()` on it is *unscoped* — only the explicit `for_tenant()` helper scopes, and it is not used here. `Lead.save()` (`crm/models.py:241`) only computes `phone_hash`; it enforces nothing. The view is `@authentication_classes([])` + `AllowAny` with no tenant middleware, and `api/urls.py:29` applies no throttle.

**Exploit / impact path.** Two distinct actors:

1. **No secret required.** `_function_args:1245` lets an **LLM-supplied `lead_id` override the call's metadata id**. A caller on tenant A's live agent can prompt-steer it into emitting `log_callback(lead_id=<any integer>)`; Retell attaches the valid token automatically. Tenant A's agent then mutates tenant B's lead.
2. **Token holder.** The only gate is the single **global** `RETELL_FUNCTION_TOKEN` (`api/auth.py:153-176`, `settings.py:327`), which carries no tenant identity — no HMAC, no IP allowlist, no throttle. Any holder can loop `lead_id` over `1..N` (ids are sequential).

Blast radius is **cross-tenant write/integrity, not disclosure**: four fields overwritten plus a hit/miss **lead-existence oracle** in the reply ("Got it" vs. not found). Forged `status`/`disposition` also skews downstream post-call disposition logic (`voice/postcall.py:170`) and any reporting built on it.

**Evidence.** `backend/api/views.py:927, 932-936` (the write) vs. `:1035-1073` (`_resolve_lead`) and `:948` (`fn_mark_dnc` using it); `:1245`, `:1262` (`_function_args`); `crm/models.py:241`; `api/auth.py:153-176`; `api/urls.py:29`.

**Fix.** One line of intent: route `fn_log_callback` through `_resolve_lead(args)` like every sibling. Then add a regression test — the passing isolation suite does **not** currently cover this endpoint, which is why it survived.

> ⚠ Reviewer refinement worth carrying: `_resolve_lead` itself is only *conditionally* scoped — it falls back to unscoped when the call metadata carries no `tenant_id`. Fixing V1 by adopting `_resolve_lead` closes the hole for metadata-bearing calls but inherits that fallback. Make `_resolve_lead` fail closed on missing tenant while you are in there.

---

### V2 — `POST /api/messages/send` is tenant-unscoped, with an unauthenticated cross-tenant consent wipe in DEBUG deployments — **MEDIUM** · 1 of 2 reviewers partially refuted the framing; the core defect stands

**What is wrong.** Three unconditional defects, plus one that is environment-gated:

1. **Unconditional — no tenant scoping.** `views.py:1275` does `Lead.objects.filter(id=data.get("lead_id"))` with no tenant filter; `appointment_id` is resolved the same way. The Phase 2 report's `for_tenant()` remediation (workstream 2H) never reached this view.
2. **Unconditional — attacker-controlled template context.** `ctx` is merged over the template defaults (`templates_sms/messages.py:85-95`), so `booking_url`, `reschedule_url`, `next_step` and `summary` land **verbatim in the branded outbound SMS body** sent from the tenant's own number.
3. **Unconditional — one global carrier secret.** The sole gate is `verify_twilio_webhook` on an `AllowAny` view (`views.py:1268-1289`, `urls.py:31`).
4. **Environment-gated — fail-open auth.** `auth.py:60-65` returns `True` when no `TWILIO_AUTH_TOKEN` is configured **if `settings.DEBUG`**, else `False`.

**Exploit / impact path.** The severe path runs through `inbound_body`: `"STOP"` calls `revoke_all` (`consent.py:139-146`), which sets `is_dnc`, clears voice/SMS/email consent, and sets `status=dnc`. With a tenant-unscoped `lead_id`, that is an **arbitrary cross-tenant consent/DNC wipe over enumerable integer pks, requiring no carrier credentials at all**.

**Scope correction from the refutation pass** (recorded because it materially narrows the original claim):

- **A correct production deploy is not anonymously reachable.** With `DEBUG=False` the verifier fails closed (401). `DEBUG` defaults to `False` (`settings.py:27`) and `config/validation.py:36-40` **rejects `DEBUG=True` at boot** for `DJANGO_ENV=staging|production`. Real Twilio inbound webhooks carry `Body`/`From`/`To` and never `lead_id`, so the endpoint 404s on genuine traffic. The signature covers URL + POST params and is unforgeable.
- **`kind` is not arbitrary.** `render()` (`templates_sms/messages.py:96-98`) raises `ValueError` for anything outside the 8 `Message.Kind` values. The original "arbitrary template kind" wording was too strong.
- **Actual SMS dispatch has more gates.** With no `TWILIO_AUTH_TOKEN`, `_twilio_configured()` is `False` (`twilio_sms.py:31-33`), so without Telnyx configured `send_sms` raises "No SMS provider configured" and writes `status=failed`. `tasks.py:49-76` additionally gates on `can_sms` (DNC/consent/suppression/quiet hours), a 10-minute dedup window, and the SMS quota. `AnonRateThrottle` 60/min applies.

**Residual risk.** `.env.example` ships `DJANGO_DEBUG=True`, and the boot validator only rejects it when `DJANGO_ENV` is explicitly `staging`/`production`. **Any reachable dev/demo host that never set `DJANGO_ENV` is exposed to the anonymous cross-tenant DNC/consent wipe.** The tenant-scoping and `ctx`-validation defects are present in every environment, production included.

**Evidence.** `views.py:1268-1289`, `:1275`; `consent.py:139-146`; `templates_sms/messages.py:85-98`; `auth.py:60-65`; `settings.py:27`; `config/validation.py:36-40`; `twilio_sms.py:31-33`; `tasks.py:49-76`; `urls.py:31`. **No test covers this view.**

**Fix.** Scope the lead/appointment lookups to the tenant resolved from the carrier number; validate/allowlist `ctx` keys and reject URL-shaped values not on a known host; make the DEBUG fail-open branch unconditional-fail-closed.

---

### V3 — Mid-call leads self-grant `voice_consent`, and a tenant disclosure override can silently drop the AI self-identification — **MEDIUM** · 2/2 reviewers confirmed (both halves)

**What is wrong — half one (consent self-grant).** `api/views.py:1106`, inside `_resolve_lead(create=True)`, creates a brand-new lead with:

```python
voice_consent=True,  # they are live on a call
```

No `Consent` audit row is written and no suppression check runs. Reached from `fn_book_appointment` (`:855`) and `fn_send_notification` (`:1000`). `voice_consent` is precisely the gate `can_call()` reads (`crm/utils/consent.py:68`) and the retry sweep dials on (`scheduler.py:160`) — so a lead the agent invented mid-call is authorized for **future outbound dialing**. `api/tests/test_fn_hardening.py:188` pins this behaviour (`assertTrue(lead.voice_consent)`).

This **directly contradicts the same project's own fix** on the sibling path: `voice/tools.py:521-530 get_lead()` was deliberately changed to `voice_consent=is_test` with the comment that *calling us is NOT consent*. Two creation paths for the same situation now disagree.

**What is wrong — half two (disclosure replacement).** `voice/tenancy.py:115` resolves the spoken disclosure as:

```python
(cfg.recording_disclosure or "").strip() or DEFAULT_DISCLOSURE
```

A tenant value **fully replaces** the default — it is not appended, and nothing validates it. `DEFAULT_DISCLOSURE` is the only place the caller is told *"you're speaking with an AI assistant"*, and it is editable by any tenant owner via `PATCH /api/settings/agent` (`config_views.py:31`) with no validator. `api/tests/test_go_live_hardening.py:80` **asserts the drop is acceptable**: `assertNotIn("AI assistant", g)`.

**Exploit / impact path.** This is **regulatory/compliance exposure, not platform compromise** — both reviewers converged on that.

- The consent half is **not anonymously reachable**: the `fn_*` endpoints require the global `RETELL_FUNCTION_TOKEN`, and tenant resolution fails closed. The realistic actor is *anyone on a call*, because the `phone` argument is LLM-emitted from call content. Dialing still passes DNC, suppression, archived, calling-window and feature-flag gates, and nothing auto-dials at creation time — the exposure is a **fabricated consent record** that later authorizes a dial.
- The disclosure half needs tenant-owner credentials, but requires no exploit at all: it is the documented settings surface working as built. Impact is TCPA / state AI-disclosure and call-recording law.
- Compounding: the live prompt tells the agent the welcome line **already** disclosed recording and AI status (see [The live system prompt vs the code](#the-live-system-prompt-vs-the-code)) — so with a custom disclosure that drops it, the agent believes a disclosure was made that the caller never heard.

**Evidence.** `api/views.py:1106`, callers `:855`, `:1000`; `crm/utils/consent.py:68`; `scheduler.py:160`; `voice/tools.py:529`; `voice/tenancy.py:115`; `config_views.py:31`; `api/tests/test_fn_hardening.py:188`; `api/tests/test_go_live_hardening.py:80-81`.

**Fix.** Set `voice_consent=False` on mid-call creation (matching `voice/tools.py:529`) and write a `Consent` row when consent is genuinely obtained. Make `recording_disclosure` an *addition* to a non-overridable AI/recording sentence, or validate that any override still contains both required elements — and change the test that currently asserts the drop.

---

### V4 — Feature flags fail open by design — **MEDIUM** · **[lead-verified]**

**What is wrong.** `is_enabled` defaults to `True` when **no `FeatureFlag` row exists for the key**. Every kill switch — `emergency_stop`, `outbound_calls`, `messaging`, `calendar_writes`, `recording_ingestion`, `kb_ingestion`, `provider:*` — is therefore *on* until an operator has explicitly created a row for it.

**Exploit / impact path.** No attacker required; this is a **safety-posture defect**. The operator-facing failure mode: during an incident, an operator flips `emergency_stop` for the first time on a system where the row was never pre-created and reasonably assumes the *absence* of a flag row means "not enabled". Combined with cross-cutting defect 4 (`inbound_calls` exists only in the `flags.py` docstring and is enforced nowhere), **the emergency control surface is materially weaker than both the code comments and `STAGING_CERTIFICATION.md`'s "CALLING-SAFETY" precondition imply** — that precondition tells the certifier to rely on flags they may never have created.

Note the interaction with certification: `STAGING_CERTIFICATION.md` precondition 3 offers "*OR* flags `outbound_calls` and `provider:*` are disabled via `POST /api/admin/flags`" as an alternative to blanking carrier credentials. Under fail-open semantics that alternative is only safe **after** the rows exist, which the checklist never instructs the certifier to verify.

**Fix (a decision, not a patch).** Choose deliberately and document it: either (a) seed all known kill-switch keys as rows at migration time so absence is impossible, or (b) invert the default to fail-closed for the `emergency_stop`/kill-switch key class while keeping fail-open for feature-rollout keys. Then make `inbound_calls` either enforced or deleted.

---

### V5 — `send_sms_task` / `send_email_task` run synchronously inside request paths — **LOW** · 2/2 reviewers confirmed

**What is wrong.** Both are `@shared_task(autoretry_for=(Exception,), max_retries=3)` routed to the `messaging` queue (`crm/tasks.py:33,79`; `settings.py:484-485`), but are called **directly rather than via `.delay()`** at exactly three sites, all of them Django request paths:

| Site | View | Gate |
|---|---|---|
| `api/views.py:759` (`send_sms_task` in `_post_call_messaging`) | `retell_webhook` (`:428`, def `:350`) | Retell HMAC (`auth.py:18`) |
| `api/views.py:1288` (`send_sms_task`) | `messages_send` (def `:1270`) | Twilio signature (`auth.py:47`) |
| `api/views.py:1684` (`send_email_task`) | `manage_cancel` (def `:1674`) | 122-bit UUID4 reschedule token + identity check, ScopedRateThrottle 15/min |

Every other caller uses `.delay()` (`tasks.py:192-193,296,315`; `scheduler.py:138-139,219-220,257-258`; `postcall.py:236`), which is what makes the three exceptions clearly unintended.

**Why it matters.** `settings.py:450-457` **refuses to boot in production unless `CELERY_ENABLED`**, with the explicit justification that this work *"must run on a durable worker queue, not synchronously on the request/call thread."* These three call sites violate that stated guarantee **even when `CELERY_ENABLED=True`**, bypassing the queue, `acks_late`, autoretry backoff, task time limits and dead-lettering.

**Exploit / impact path.** **Not attacker-controlled** — both reviewers agreed. All three paths are gated (provider signature or a 122-bit token plus an identity check), so there is no auth bypass and no unauthenticated reach. The realistic impact is **reliability**: a slow Twilio or SMTP round-trip pins a gunicorn worker for the duration. `manage_cancel` calls `EmailMessage.send()` inline with **no `EMAIL_TIMEOUT` configured**, so a hung SMTP peer holds a worker indefinitely — reachable by any holder of a legitimate manage link. On webhook paths, holding the worker risks provider webhook timeouts and redelivery storms. Blunted somewhat by senders swallowing errors and the 10-minute dedup window.

**Evidence.** `crm/tasks.py:33,79`; `api/views.py:759,1288,1684`; `api/urls.py:18,31,84`; `config/settings.py:450-457,484-485`; `auth.py:18,47`; `views.py:1571,1585`.

**Fix.** Change the three call sites to `.delay()`, and set `EMAIL_TIMEOUT` regardless.

---

### Claims that did not survive verification

Four findings from the first-pass audit were **refuted** during the adversarial round and are withdrawn. They are listed here rather than deleted, because a report that only ever adds findings gives no signal about its own precision. Each was examined by two reviewers (one for `telnyx_dup_replay`); the withdrawal reason is the reviewers', not a softening.

| # | Withdrawn claim | Why it was dropped | Residual (if any) |
|---|---|---|---|
| **R1** | **`lead_purge` DNC regression** — hard-deletes a DNC lead without writing a `SuppressedNumber` tombstone when `phone_hash` is empty, making the number re-dialable. *(2/2 refuted)* | The empty-`phone_hash` branch is **unreachable harmfully**: `Lead.save()` (`crm/models.py:241-243`) sets `phone_hash = sha256(phone)` whenever `phone` is non-empty, and **every** creation path goes through `save()` (`api/views.py:284,1095`; `sheets_sync.py:105`; `sandbox_views.py:33`; `voice/tools.py:526`; `harness.py:166`; `test_call.py:46`; `seed_demo_tenants`). There is no `bulk_create`, no `queryset.update(phone=...)`, no CSV/loaddata lead import, and migration `0001` shipped `phone_hash` from day one. So **blank `phone_hash` implies blank `phone`** — no dialable number exists to regress. The guard at `views.py:1398` (`if lead.is_dnc and lead.phone_hash:`) is correct. | **A different, real bug in the same guard: a STALE hash.** `save()` re-hashes only when `phone_hash` is falsy, never when `phone` changes — and `phone` is PATCH-writable (`crm/serializers.py:129-152`, `LeadDetailSerializer:141`). Create with number A → PATCH to B → mark DNC → purge, and `views.py:1398-1401` suppresses `sha256(A)`, leaving the live DNC number **B** unsuppressed and re-dialable. The same stale hash silently breaks `crm/utils/dedupe.py:36`. `api/tests/test_isolation.py:385` blanks `phone_hash` by hand to work around exactly this. Not attacker-facing (`IsAuthenticated` + `require_tenant` + typed-phone confirm; in-tenant only, most plausibly triggered by accident). **Carried forward as cross-cutting defect 13, re-scoped.** |
| **R2** | **`verify_telnyx_signature` merge artifact** — two near-duplicate replay-window checks with divergent parsing, a security defect. *(1/1 refuted as a security defect)* | The duplication is **real but located in `backend/api/auth.py:100-128`, not `views.py`** as originally reported. It is **not a vulnerability**: the two checks are **ANDed** (each returns `False` independently), so the effective window is `min(300, env)` and the stricter `int()` parse wins. A stale or malformed timestamp is rejected by check A before check B runs. The timestamp is inside the Ed25519-signed payload `f"{ts}|" + body`, so an unauthenticated caller cannot mutate it to exploit the int/float gap. **No replay bypass exists.** | A genuine **config-correctness** bug remains: `config/settings.py:359-381` defines `TELNYX` with **no `WEBHOOK_TOLERANCE_SEC` key**, so check A always falls back to a hardcoded `300` and thereby **silently caps the documented `TELNYX_REPLAY_WINDOW_SECONDS` knob** — an operator raising that env var above 300 gets no effect. Only tests inject the key (`test_go_live_hardening.py:212,219`). Low-severity cleanup. **Carried forward as cross-cutting defect 10, downgraded from security to config hygiene.** |
| **R3** | **Stripe billing failure modes** — silent 200 no-op with no webhook secret; unknown price id silently downgrades to free; nondeterministic `memberships.first()`. *(2/2 refuted as stated; one sub-claim factually wrong)* | **Sub-claim 3 is simply false:** `tenants/models.py:57-62` declares `class Meta: ordering = ["created_at", "id"]` (migration `0013` `AlterModelOptions` on `tenantmembership`), so `memberships.first()` **is deterministic** — and the webhook never calls it anyway (tenant comes from `client_reference_id` / `stripe_subscription_id`). **Sub-claim 1 is fail-CLOSED, not fail-open:** with the secret unset, `billing.py:90-91` returns 200 and performs **zero DB writes** — no forged event is ever processed, so there is no signature bypass. **Sub-claim 2 is narrower than stated:** `plan_name` starts at `"free"` and the loop only *assigns* on a match, never resets, so `apply_plan("free")` fires only when **none** of the subscription's items match `STRIPE_STARTER/PRO_PRICE_ID` — a starter + unknown-addon subscription keeps starter. **No unauthenticated exploit exists at all:** with the secret set, `construct_event` gates every mutation (400 on bad signature); an unmapped price can only *downgrade* the caller, never escalate. | Two **billing-correctness / availability** bugs remain, both operator-triggered: (a) a rotated or unset `STRIPE_WEBHOOK_SECRET` means the endpoint 200s, so **Stripe stops retrying** — cancellations never sync and a cancelled tenant keeps paid quota; `config/validation.py` has no Stripe check. (b) stale/unset `STRIPE_*_PRICE_ID` (both default `""`, `settings.py:236-237`) resets an **active** subscription to free limits (60 min / 50 SMS, `models.py:205-209`), enforced at `tenants/usage.py:71-104` via `crm/services/telephony.py:38` — blocking calls and SMS for a paying tenant. **Carried forward as cross-cutting defect 12, re-scoped to billing correctness.** |
| **R4** | **`sample-twiml` speaks arbitrary attacker text; `log_views.call_recording` is a latent credentialed SSRF proxy.** *(2/2 refuted)* | **Not injectable.** `voice/twiml_safe.py:25-42` renders `f'<Say voice={quoteattr(voice)}>{escape(text)}</Say>'` — `voice` is allowlisted via `is_known_voice` (falling back to `SAFE_HANGUP`) and `quoteattr()`'d; `text` is XML-`escape()`d. Tests assert `ET.fromstring(body).find(".//Redirect") is None` (`test_pipeline.py:1395-1470`, `test_twiml_contract.py`, `test_twiml_parity.py`). **Not reachable as a carrier-spoken path:** an anonymous GET reflects the requester's own escaped XML back to the requester; the URL is built **only** by `generate_voice_samples._twiml_url()` with a hardcoded `SAMPLE_TEXT`, and the recording side effect is gated on `verify_telnyx_webhook` (Ed25519, fail-closed when `DEBUG=False`) plus a feature flag (`views.py:698,706,713`). Making a carrier speak attacker text requires controlling the call's TeXML URL — i.e. operator CLI or the tenant's own carrier account. **`log_views.call_recording` is genuinely dead:** `api/urls.py:43` routes `calls/<int:pk>/recording` to `views.call_recording` (a local `FileField`); the `log_views` function has **no route, no importer, no test**. Even if wired it is `IsAuthenticated` + `filter(id, tenant=tenant)`, and its sink `CallLog.recording_url` (`crm/models.py:336`) is a legacy field **written only** at `api/views.py:408` behind `verify_retell_webhook`. | A latent hardening nit only, in dead code: `log_views.py:168` host-checks with a **substring** test (`"api.twilio.com" in url`), which `evil.com/?x=api.twilio.com` satisfies, and there is no private-IP guard. Harmless while unrouted; **delete the function rather than fix it.** **Cross-cutting defect 16 withdrawn.** |

**Calibration note.** 5 of 9 investigated defects survived (V1–V5); 4 were withdrawn (R1–R4). Of the four withdrawals, three left a *different, real* defect behind at lower severity — the original claims were mis-scoped rather than imaginary. One (`memberships.first()` nondeterminism) was flatly wrong. Readers should weight the surviving five accordingly: they are what remains after a deliberate attempt to destroy them.

---

## Cross-cutting defects (code-verified; fix regardless of roadmap)

Carried forward from the previous audit (all re-confirmed or reconciler-confirmed):

1. **Global suppression rows are inert** — `SuppressedNumber(tenant=None)` never matches: all enforcement sites filter by concrete tenant (`crm/utils/consent.py:74,107`; `is_suppressed` at `crm/models.py:312-314`). Security-relevant; contradicts P3-03's core requirement.
2. **Original intake data destroyed** — `crm/services/booking.py:46-48` overwrites `lead.message` with the agent's booking summary; `voice/tools.py:659-681` overwrites `service_interest`/`budget`/`timeline` in place. Directly contradicts P4-02/P4-03 immutability.
3. **Broken dead code** — `tenants/campaign_views.py` imports `Campaign`/`CampaignStep`/`LeadEnrollment`, which do not exist (unrouted; importing raises). Independently re-confirmed by the reconciler. Blocks any campaign-scoped question work until landed or removed.
4. **`inbound_calls` feature flag never enforced** — exists only in the `flags.py` docstring, checked nowhere (reconciler-confirmed).
5. **Doc drift** — `docs/operations/STORAGE_OUTAGE.md` claims storage degradation shows in `/api/health/dependencies`; that endpoint has no storage probe (`api/views.py:136-242`).
6. **Duplicate-unsafe usage writes** — SMS/email usage recorded with no `external_ref` (`crm/tasks.py:76,118`; `api/views.py:1509`), taking the additive-insert branch of `tenants/usage.py:26-32` and bypassing the dedupe constraint.
7. **Sentiment gap** — `CallLog.sentiment` populated only by the Retell webhook (`api/views.py:410`); empty for all self-hosted (Twilio/Telnyx) calls.

New findings surfaced by the full-coverage readers, **now reconciled against the adversarial verification pass**. Numbering is preserved for continuity with the previous revision; each item states its post-verification status.

8. ✅ **CONFIRMED (HIGH) — Cross-tenant write hole in `fn_log_callback`.** It mutates a lead by raw global id, bypassing the tenant-scoped `_resolve_lead` used by every other `fn_*` endpoint. A live isolation gap the passing isolation suite does not cover. **Full analysis: [V1](#v1--cross-tenant-write-hole-in-fn_log_callback--high--22-reviewers-confirmed--lead-verified).**
9. ✅ **CONFIRMED, RE-SCOPED (MEDIUM) — `POST /api/messages/send` under-scoped.** Tenant-unscoped `lead_id` (unconditional) plus attacker-controlled template `ctx` (unconditional). The "effectively open SMS-dispatch endpoint" framing was narrowed: it requires `DEBUG=True`, which `config/validation.py` rejects at boot for staging/production — but `.env.example` ships `DJANGO_DEBUG=True` and the validator only fires when `DJANGO_ENV` is set, so unlabelled dev hosts remain exposed to an anonymous cross-tenant DNC/consent wipe. `kind` is **not** arbitrary (allowlisted to 8 `Message.Kind` values). **Full analysis: [V2](#v2--post-apimessagessend-is-tenant-unscoped-with-an-unauthenticated-cross-tenant-consent-wipe-in-debug-deployments--medium--1-of-2-reviewers-partially-refuted-the-framing-the-core-defect-stands).**
10. ⚠️ **REFUTED as a security defect; DOWNGRADED to config hygiene (LOW) — Telnyx replay-window duplication.** The duplicated checks are in `api/auth.py:100-128` (not `views.py`) and are **ANDed**, so the stricter window and parse win; no replay bypass exists and the timestamp is inside the Ed25519-signed payload. What remains: `settings.TELNYX` has no `WEBHOOK_TOLERANCE_SEC` key, so one check hardcodes 300 s and **silently caps the documented `TELNYX_REPLAY_WINDOW_SECONDS` knob.** See [R2](#claims-that-did-not-survive-verification).
11. ✅ **CONFIRMED (LOW) — Background tasks called synchronously.** `send_sms_task`/`send_email_task` invoked directly (not `.delay()`) at `api/views.py:759, 1288, 1684`, contradicting the boot-enforced workers-only guarantee at `settings.py:450-457`. Reliability, not authz — all three paths are signature- or token-gated. Note `manage_cancel` runs `EmailMessage.send()` inline with **no `EMAIL_TIMEOUT` set**. **Full analysis: [V5](#v5--send_sms_task--send_email_task-run-synchronously-inside-request-paths--low--22-reviewers-confirmed).**
12. ⚠️ **PARTLY REFUTED; RE-SCOPED to billing correctness (LOW/MEDIUM) — Stripe.** The `memberships.first()` nondeterminism claim is **false** (`Meta.ordering` exists; the webhook never calls it). The unset-secret path is **fail-closed** (zero writes), not a bypass. The downgrade fires only when **no** subscription item matches the configured price ids. Real residual: a rotated/unset secret makes Stripe stop retrying so cancellations never sync; stale `STRIPE_*_PRICE_ID` resets **paying** tenants to free quota. See [R3](#claims-that-did-not-survive-verification).
13. ⚠️ **REFUTED as stated; REPLACED by a stale-hash variant (MEDIUM) — `lead_purge` / DNC.** The empty-`phone_hash` path is unreachable harmfully (blank hash ⇒ blank phone). The real bug: `Lead.save()` re-hashes **only when `phone_hash` is empty**, so after a `PATCH` edits `phone`, purge writes a `SuppressedNumber` for the **old** number and leaves the lead's current DNC number unsuppressed and re-dialable; the same stale hash breaks `crm/utils/dedupe.py:36`. See [R1](#claims-that-did-not-survive-verification).
14. ✅ **CONFIRMED, both halves (MEDIUM) — Consent/disclosure subvertible.** Mid-call lead creation self-grants `voice_consent=True` (`api/views.py:1106`) — contradicting the deliberate `voice_consent=is_test` fix on the sibling path (`voice/tools.py:529`) — and a tenant's custom `recording_disclosure` **fully replaces** the default, unvalidated, so the "AI assistant" self-identification can be dropped; `test_go_live_hardening.py:80` asserts the drop. **Full analysis: [V3](#v3--mid-call-leads-self-grant-voice_consent-and-a-tenant-disclosure-override-can-silently-drop-the-ai-self-identification--medium--22-reviewers-confirmed-both-halves).**
15. ✅ **CONFIRMED, by design (MEDIUM) — Feature flags fail open.** `is_enabled` defaults to `True` when no `FeatureFlag` row exists, so kill switches require operators to **pre-create rows**. Combined with defect 4, emergency controls are weaker than the code comments and the certification runbook's CALLING-SAFETY precondition imply. **Full analysis: [V4](#v4--feature-flags-fail-open-by-design--medium--lead-verified).**
16. ❌ **WITHDRAWN — "unowned attack surface".** `sample-twiml` XML-escapes `?text=` and allowlists+`quoteattr`s `?voice=`; nothing causes a carrier to fetch an attacker-authored URL, and the side effect requires a valid Telnyx signature. `log_views.call_recording` is unrouted, unimported and untested — genuinely dead. Only residual: a substring host check at `log_views.py:168` in that dead code — **delete the function.** See [R4](#claims-that-did-not-survive-verification).
17. ✅ **CONFIRMED — Test-evidence quality gaps.** `test_rag_search_no_tenant_returns_nothing_or_all` is permanently green (try/except pass, zero assertions), and all four true-concurrency race tests skip on SQLite (CI Postgres only) — "covered by tests" claims overstate local verification strength.

Added by the gap-fill pass over non-Python artifacts:

18. **Secrets and a dev database are baked into the production image.** `backend/Dockerfile` ends with `COPY . /app/` and **no `.dockerignore` exists anywhere in the repo** (checked to depth 3), so `backend/.env` (9.7 KB of real secrets, git-ignored but present on disk), `db.sqlite3` (733 KB) and the local `venv/` are copied into a distributable image layer. The image also declares **no `USER`** — build and runtime both run as root. `curl` is installed in the runtime stage with **no `HEALTHCHECK`** to use it; `EXPOSE 8000 8001` advertises the FastAPI relay port but `CMD` starts gunicorn only, so the relay must come from a compose override. `PARKED_MODULE_INVENTORY.md` predicted exactly this and the Phase 2 report lists it as an unmet precondition — yet the image is now promoted through a GHCR release + deploy pipeline. **Fix before any further image promotion.**
19. **`.coveragerc` omits routed live code, violating its own stated policy.** The header says omissions are for *"not-yet-integrated code, not untested live code"* and explicitly claims five modules were **removed** from the list. All five are still present in **both** `[run]` and `[report]` omit blocks, and four of them are routed: `api/billing.py` (routed at `api/urls.py:3`), `tenants/onboarding_views.py` (routed at `tenants/urls.py:92`), `tenants/permissions.py` (imported by billing), `tenants/webhooks.py` (invoked live from `crm/services/call_evaluator.py:233` and `voice/postcall.py:147`), plus `purge_system_logs`. A sixth entry, `voice/realtime.py`, **names a file that no longer exists**. Consequence: the CI `--fail-under=68` gate is measured with Stripe checkout/portal, the tenant-admin permission gate and the outbound-webhook sender excluded — **the reported coverage number overstates coverage of live code**, and the Phase 1 report's "honest 70%" claim is not supportable as written.
20. **Dependency posture.** `backend/requirements.txt` is fully pinned except deliberately-ranged SDKs, but `Django==5.0.6` is an April-2024 release from a series past security support. `stripe==11.4.1` sits below the `# Dev` header alongside gunicorn/coverage although `api/billing.py` is production code. **No test framework is pinned at all** (no pytest, no factory-boy) — CI runs the bare Django test runner under `coverage`. `django-storages[s3]`/`boto3` are intentionally absent (P3-08), so the S3 path cannot be exercised as shipped.
21. **Dead and undocumented configuration.** `VOICE_WELCOME` is dead config — `settings.VOICE['WELCOME']` (`settings.py:409`) is never read, because `tenancy.greeting()` builds the first line itself; its documented default also omits the recording disclosure the live prompt claims was spoken. Missing entirely from `.env.example`: `GEMINI_API_KEY`/`GOOGLE_API_KEY` (read by `voice/tenancy.gemini_key`), `WEB_SEARCH_PROVIDER` (read by `web_search.is_configured`), and `MIDCALL_BRAIN_FALLBACK`. `ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=True` ships as a "TEMPORARY" default that tolerates plaintext in encrypted columns. Two real personal phone numbers (`+12672410849`, `+17182061340`) are hardcoded as defaults across `.env.example`, `settings.py:330-331`, `faq.md` and the live prompt.

---

## Documentation drift and first-party claims

All **45 files under `docs/`** were read end to end in the gap-fill pass. This section records only cases where **the team's own documentation asserts something the code contradicts** — not stylistic staleness. It matters for two reasons: several of these documents declare themselves authoritative tie-breakers, and two of them are *completion certifications* whose claims are cited as evidence that work is done.

### The root cause: every document is pinned to an ancestor commit

All 17 substantive documents describe branch `integrate/phase1b-merge` @ `cdd134b` as "current" or "authoritative". HEAD is `2a19de3` on `fix/phase1b-merge-audit-fixes`, several merges later — including `20d0118` ("Merge Swapnil's production-foundation (phase1b-final) into the multi-brain runtime"). `git merge-base --is-ancestor cdd134b HEAD` returns **true**, so these documents are **stale, not describing a different branch**. That is the better failure mode, but it means every "as of" status table, migration leaf, parked-module list and test count in `docs/` is behind reality by at least three generations of work.

### Claims the code contradicts

| # | Document | Claim | Reality at HEAD |
|---|---|---|---|
| D1 | `PARKED_MODULE_INVENTORY.yaml` / `.md`, `PARKED_MODULES.md`, `ARCHITECTURE_CURRENT.md` §5/§21, `REPOSITORY_STATUS.md`, `BRANCH_TOPOLOGY.md`, `MERGE_RECONCILIATION_STATUS.md`, `FEATURE_MATRIX.md` | `voice/realtime.py` is "parked in-tree, unrouted, adopt in Phase 3" — with a full machine-readable YAML entry | **The file was deleted** (`160aa42`). Nothing remains to adopt or drop in Phase 3. `.coveragerc` still carries an omit entry for it. |
| D2 | `PARKED_MODULES.md`, `PARKED_MODULE_INVENTORY.md`/`.yaml`, `CALL_ANALYSIS_RECONCILIATION.md` §4 | `crm/tasks_analysis.py` "remains physically present but parked", "still listed in `test_import_smoke.py` and excluded in `.coveragerc`" | **Deleted** (`9b48d1a`). `.coveragerc` has no `tasks_analysis` entry; `test_import_smoke.py` mentions it only in a prose comment. The documented 24-OK/1-FAIL import probe **cannot be reproduced**. |
| D3 | `PARKED_MODULE_INVENTORY.md`/`.yaml` ("frontend recovery map", `ABSENT_FROM_TREE`), `ARCHITECTURE_CURRENT.md` §18 (12 routed pages), `MERGE_RECONCILIATION_STATUS.md` | Four frontend pages were removed and are recoverable from the fork | **`LiveCalls.tsx`, `Logs.tsx`, `Prompts.tsx`, `Bin.tsx` all exist in `frontend/src/pages` and are routed in `App.tsx`.** 16 page components exist, not 12. |
| D4 | `PARKED_MODULES.md` (ground rule 1), `PARKED_MODULE_INVENTORY.md`/`.yaml` (`currently_routed: false`, "NO SSRF egress guard") | `tenants/webhooks.py` is unrouted and posts to tenant URLs with no egress guard | **False twice.** `webhooks.py:29-31` calls `voice.url_guard.is_safe_public_url` before every POST, and `fire_webhook` runs from two routed paths (`voice/postcall.py:147`, `crm/services/call_evaluator.py:233`). **`SECURITY_REGRESSION_NOTES.md` states this correctly — two first-party documents directly contradict each other on a security control.** |
| D5 | `REPOSITORY_STATUS.md`, `ARCHITECTURE_CURRENT.md` §9, `MIGRATION_GRAPH.md`, `BRANCH_TOPOLOGY.md` | Migration leaves are `crm/0019` + `tenants/0009` | Leaves are **`crm/0024_deadletter_idempotencyrecord_and_more`** and **`tenants/0013_featureflag_...`**. `MIGRATION_GRAPH` stops five/four migrations short and its §2 apply order no longer holds — it misses that `crm/0024` depends on `tenants/0012` while `tenants/0013` depends on `crm/0024`. (`makemigrations --check --dry-run` is still clean, so the *tree* is drift-free even though the *graph document* is not.) |
| D6 | `ARCHITECTURE_CURRENT.md` §7 | The fork's calendar-reconciliation sweep "was not ported" | **It is wired.** `_reconcile_calendar` at `crm/services/scheduler.py:275`, called from the tick at `:356`. `CHANGELOG.md` describes it as shipped — the self-declared tie-breaker document is the one that is wrong. |
| D7 | `ARCHITECTURE_CURRENT.md` §4 (titled "OpenAI reasoning"; topology calls the relay an "OpenAI text bridge") | Single-brain OpenAI runtime | The tree ships `voice/brains/*` (Gemini **and** OpenAI), `crm/0021` brain fields, and `/api/metrics/by-brain`. **The entire multilingual subsystem is undocumented anywhere** (`voice/languages.py`, `tenants/0010_tenantconfig_enabled_languages`, mid-call ConversationRelay language switching). |
| D8 | `ROUTE_INVENTORY.md` (claims to record "every HTTP/WebSocket entry point") | Complete route inventory | **Missing at least 10 routes:** `/api/health/live`, `/ready`, `/dependencies`, `/api/meta`, `/api/metrics/by-brain`, `/api/admin/flags`, `/api/admin/suppress-number`, `/voice/meta` (`relay_server.py:265`), plus duplicate legacy aliases `/api/prompts*`, `/api/templates*`, `/api/team/invite*` registered in `tenants/urls.py` alongside the `settings/*` set **with colliding `name=` values**. 5 newer throttle scopes are undocumented. |
| D9 | `ROUTE_INVENTORY.md` §7 "known gaps" | Three gaps listed | Two are **genuinely fixed** (`_resolve_lead(create=True)` now scopes and fails closed at `views.py:1035-1080`; `fn_appointment_booking` retry now guards on `_confirmation_already_sent`, `:972-979`). The third — **"`/api/messages/send` lead lookup is tenant-unscoped" — is still true** at `views.py:1275`. The team documented this hole and shipped past it (see [V2](#verified-defects-adversarially-confirmed)). |
| D10 | `FEATURE_MATRIX.md` | "171 tests all passing"; P2.7 "feature flags, canary tenants, deploy runbooks not built"; Realtime both "now exists here as the parked file" (L12-14) **and** "was reviewed and removed" (L31/L52) | Test count is ~3× stale (**38 test modules / 494 `def test_` methods**). P2.7's row is false — `tenants/flags.py`, `FeatureFlag` (`tenants/0013`), `deploy.yml` and `docs/operations/*` all exist. The document **contradicts itself** on Realtime within one file. |
| D11 | `qa_checklist.md` prerequisites | Point the carrier webhook at `[VOICE_PUBLIC_BASE]/api/webhooks/twilio` | **That route does not exist.** `api/urls.py` has `/api/webhooks/retell`, `/telnyx`, `/sms-status/{twilio,telnyx}`, `/recording/{twilio,telnyx}`; inbound Twilio SMS lands on `/api/messages/send`. Anyone following the checklist configures a 404. Step 4 also contradicts the CHANGELOG booking-honesty change (agent must say **RESERVED**, not "confirmed"). |
| D12 | `CHANGELOG.md` | Cites `crm/0011`, `crm/0012`, `tenants/0014`, `tenants/0015` for lead soft-delete, EvalRun/EvalResult, `KnowledgeSource.content`, `enable_ai_scoring` | All 15 fork migrations were **deleted at `f9e95bd`**; those features live at `crm/0017-0018` and `tenants/0007-0009`. It also describes soft-delete as `is_deleted/deleted_at/deleted_by` when the kept design is `is_archived/archived_at` + `SuppressedNumber` — its file guidance misroutes readers. |
| D13 | `VOICE_QUALITY_IMPROVEMENTS.md` | "Deferred — reply streaming held back deliberately" | Superseded: streaming shipped in `160aa42` and was tuned in `aee36fc` ("streaming off by default + de-escalation"). Its "ConversationRelay has no speech-rate control" claim predates `voice/languages.py`. |
| D14 | `CALL_ANALYSIS_RECONCILIATION.md`, `ROUTE_INVENTORY.md` | — | **Undocumented outbound webhook:** `voice/postcall.py:147-149` fires a second tenant webhook `call.completed` alongside the documented `call.quality_alert`. Neither document mentions it. |

### The completion certifications

Two documents are cited internally as evidence that phases are done. Both contain claims the tree does not support.

**`docs/reports/PHASE_1_STABILIZATION_COMPLETION_REPORT.md`** — certifies `PASS_WITH_DOCUMENTED_DEFERRED_RISKS` at `cdd134b`, "261 tests — 259 pass, 2 skip, 0 fail", coverage "honest 70% after correcting `.coveragerc`".

- The **coverage-honesty claim is the load-bearing one and it is only partly true.** It states `.coveragerc` "no longer omits the now-routed live modules (billing, dashboard, log_views, onboarding/prompt/team/template views, log_handler/logctx, permissions, webhooks…)". `backend/.coveragerc` **still omits `api/billing.py`, `tenants/onboarding_views.py`, `tenants/permissions.py` and `tenants/webhooks.py`** — all routed or imported by routed code — plus `voice/realtime.py`, a file that no longer exists (cross-cutting defect 19).
- Its claim that "every doc matches the tree" does not survive: the same pass certified the realtime.py and tasks_analysis.py statements that are false at HEAD (D1, D2).
- **Both named promotion preconditions are still unmet:** the venv is Python 3.14.5 (not pinned to 3.12/3.13) and `ci.yml` still lacks an `integrate/**` push trigger.
- Verified true at HEAD: `manage.py check` clean, `makemigrations --check` clean. Test count 261 is superseded by 494.

**`docs/reports/PHASE_2_PRODUCTION_FOUNDATION_COMPLETION_REPORT.md`** — certifies all 14 workstreams 2A–2N with 9 pre-existing critical defects fixed, "400+ tests", 75 % coverage.

- **Much of it verifies.** Confirmed on the tree: `nginx.conf:41-43` `location /media/ { internal; }` (finding #1); tenant-scoped fail-closed `_resolve_lead` at `views.py:1035-1080` (finding #2); `sentry-sdk==2.14.0` + `stripe==11.4.1` pinned (finding #7); and the presence of `config/validation.py`, `crm/utils/pg_locks.py`, `api/errors.py`, `tenants/flags.py`, `utils/locks.py`, `crm/services/{idempotency,reconciliation}.py`, `scripts/{backup_db,rollback}.sh`, `docker-compose.prod.yml`, `release.yml`, `deploy.yml`.
- **The migration inventory is wrong.** It claims "crm 0020–0023, tenants 0009–0013" carry `IdempotencyRecord`/`DeadLetter`/`UsageRecord.external_ref`/the conditional-unique `CallLog.retell_call_id`. Those all live in **`crm/0024`** (the current leaf), and `tenants/0009` is a pre-Phase-2 Wave-3 migration wrongly annexed into the range.
- **Its workstream 2H `for_tenant()` claim does not reach `/api/messages/send`** — still `Lead.objects.filter(id=...)` unscoped at `views.py:1275` ([V2](#verified-defects-adversarially-confirmed)).
- **A HIGH-risk precondition it acknowledges is still unmet:** no `.dockerignore` at repo root or `backend/`, and `backend/Dockerfile` still does `COPY . /app/` with no `USER` (cross-cutting defect 18) — and the image is now promoted through a GHCR release + deploy pipeline.
- **`release.yml` triggers only on push to `main`**, which every other document says is frozen at Phase 0 (`874e637`), so **the certified release pipeline has never run on real content**. `ci.yml` also lacks a trigger matching this report's own branch.
- "400+ tests" vs 494 `def test_` methods; the 75 % coverage figure is measured against a `.coveragerc` that still omits live billing/onboarding/permissions/webhooks code.

### `STAGING_CERTIFICATION.md` — exact counts

The task P3-10 depends on this document, so the numbers are recorded precisely:

| Metric | Count |
|---|---|
| Checkbox rows total | **28** (§1 Infrastructure 7 · §2 Duplicate safety 5 · §3 Security 7 · §4 Recovery drills 5 · §5 Observability 4) |
| Checked `[x]` | **0** |
| Unchecked `[ ]` | **28** (a 29th `[ ]` occurrence is the prose instruction "Mark each `[ ]`, record evidence") |
| Evidence cells populated | **0 of 28** |
| Sign-off fields populated | **0 of 5** — Candidate SHA (TAG), Certified by, Date, Decision (APPROVE/REJECT), Notes/waived items |
| File length | 90 lines |

The plan is well-constructed — its CALLING-SAFETY precondition, its "partial rollbacks forbidden" rule and its P0 escalation for a real lead dialed during a drill are all sound. Two structural problems remain beyond non-execution: it contains **no live-call telephony or booking/reschedule/DNC scenario rows at all** (§1–§5 cover infra restarts, duplicate safety, security, recovery drills and observability only), which P3-10's first two requirement bullets demand; and its precondition 3 relies on feature-flag kill switches that **fail open when no row exists** ([V4](#v4--feature-flags-fail-open-by-design--medium--lead-verified)).

### The one document that verified clean

`docs/SECURITY_REGRESSION_NOTES.md` is the most accurate file in `docs/`. Every pinned invariant checks out: all six `fn_*` views carry the documented decorator shape with `verify_function_token` first (`api/views.py:776-783, 842-849, 917-921, 941-945, 956-963, 989-996`); `voice.twiml_safe` is imported by exactly the two named consumers (`api/views.py:694`, `voice/relay_server.py:363`); `test_twiml_parity.py` and `test_twiml_contract.py` exist. Two gaps rather than errors: §1 covers only the six `fn_*` views, though the same decorator now appears on 6 carrier-webhook views (`views.py:348-583`) and 5 public `manage_*` views (`:1598-1671`); and **no Phase 2 security surface is pinned** (feature-flag kill switches, idempotency ledger, Telnyx replay window, trusted-proxy client IP). Extending this file is the cheapest durable security win available.

---

## The live system prompt vs the code

`backend/knowledge/agent_prompt_realestate.md` — **274 lines / 19.4 KB, 17 sections, 18 named tools, 4 placeholders** — is the production system prompt. It is loaded verbatim by `voice/agent.py _default_prompt()`, but **only as the last fallback**: resolution order is `AgentPrompt` A/B selection → `TenantConfig.agent_prompt` → this file. It is also read by `tenants/serializers.py:46` as the editable default a tenant is shown. Its content is therefore what every tenant starts from and what any tenant without a custom prompt runs on today.

This is material to **P5-01** (versioned prompt components), **P5-02** (provider-specific tool prompting), **P5-04** (stage engine), **P5-05** (opening strategy), **P5-07** (closing checklist), **P7-04** (question selection) and **P7-05** (objection intelligence) — because in every one of those tasks, *the prompt is the current implementation*.

### What the prompt gets right (verified against code)

Recording these matters as much as the conflicts — several assumptions the roadmap makes about missing safety turn out to be met at the prompt level.

- **Tool names are exact.** The prompt names **exactly the 18 tools in `voice/tools.py OPENAI_TOOLS` (lines 87-352)** — zero hallucinated names. Header lines 6-10 assert the list is authoritative and warn that "a call to anything else will fail". `test_phase1_regressions.py NoHallucinatedToolNamesTests` asserts every snake_case token in the rendered prompt exists in `OPENAI_TOOLS`, so **P5-02's test requirement is genuinely met** (the block is still hand-written, not generated — that half of P5-02 remains open).
- **The hold → read-back → finalize contract matches the code.** `_hold_appointment_slot` returns "HELD (not booked yet) … only call `finalize_appointment` after they explicitly say yes"; `booking.finalize_appointment` is the only writer of `Appointment`.
- **The mid-call repair procedure is accurate.** Repair rule 3 ("the new hold automatically replaces the old") is true — `booking.hold_appointment_slot` cancels all ACTIVE `SlotHold`s for the lead before creating the new one.
- **The nudge cap is backed by code, not just prose.** "One gentle nudge, then grace" is enforced: `_NUDGE_CAP = 2`, and the second `note_hesitation` call returns a "STOP proposing times" directive.
- **The disclosure claim is true by default.** The prompt tells the agent the welcome line already said the call is recorded — `tenancy.DEFAULT_DISCLOSURE` ("this call is recorded, and you're speaking with an AI assistant") is prefixed to every greeting. *(But see [V3](#v3--mid-call-leads-self-grant-voice_consent-and-a-tenant-disclosure-override-can-silently-drop-the-ai-self-identification--medium--22-reviewers-confirmed-both-halves) — a tenant override can silently remove it while the prompt still assumes it was spoken.)*
- **Scheduling constants match.** "Appointments start no earlier than the day after tomorrow" ↔ `SCHEDULING MIN_LEAD_DAYS=2`; "Monday–Friday" ↔ `SCHEDULING WORKDAYS [0,1,2,3,4]`; the 7 consultation types in `faq.md` match `crm.models.EventType` exactly.
- **Transfer numbers match config.** Cell `(267) 241-0849` and office `(718) 206-1340` equal `settings.py:330-331` `TRANSFER_NUMBER_DEFAULT` / `FALLBACK` — the agent hands out the same numbers it transfers to.
- **Compliance language is present and specific:** state you are an AI if asked; no legal/tax/mortgage/insurance/valuation/price advice; never ask about or act on protected characteristics; never steer on neighbourhoods; scripted deflection at l.233.

### Instructions that conflict with the code or with the prompt itself

| # | Prompt says | Code does | Effect |
|---|---|---|---|
| **K1** | "Available times: **10:00 AM – 6:00 PM** (Eastern)" (l.99) and "weekdays **10 AM–6 PM** Eastern" (l.30) | `settings.SCHEDULING OPEN_HOUR` defaults to **9**, so `get_slots`/`_day_slots` return **9:00 and 9:30 AM** slots | The agent states hours that are wrong, then offers slots it just said do not exist. Direct caller-visible contradiction on **every** booking call for any tenant on defaults. Highest-impact prompt defect. |
| **K2** | "the call context **above** says THIS IS AN INBOUND CALL" (l.205); "use the dated calendar **above**" (l.146); "The call context **above** may name the caller's likely language" (l.251) | `system_prompt()` returns `base + "\n" + ctx` — direction, dated calendar, caller context, history, script and the Approved-facts block are all **appended BELOW** the file | Every positional reference in the prompt is **inverted**. The model usually recovers, but the instruction is systematically false and any prompt-component split (P5-01) must fix orientation before it can be reasoned about. |
| **K3** | Personality (l.36-40) **forbids** greeting or asking "am I speaking with…" because the welcome line was already spoken — while OUTGOING step 1 (l.112) opens with literally **"Hi, am I speaking with {{name}}?"** | `tenancy.greeting()` already emits disclosure + "Hi {name}, this is Hailey calling on behalf of {biz}. Is now a good time for a quick chat?" | **The prompt contradicts itself and the runtime**, in the highest-stakes 10 seconds of the call. The caller can hear the greeting twice. Directly undermines P5-05, whose "confirm the correct person" and "ask permission" bullets this audit marked ✅ *on the strength of these two mutually exclusive instructions*. |
| **K4** | l.230 orders the agent to call `lookup_current_info` for live mortgage rates | `web_search.is_configured()` is **hardwired `False`** — `_IMPLEMENTED_PROVIDERS` is empty and `_search_impl` raises `NotImplementedError` | The agent is instructed to use a tool that can never return a result. `.env.example` honestly marks `WEB_SEARCH_API_KEY` as "not yet functional"; the prompt does not. |
| **K5** | l.20: "**After the call ends**, you MUST call `send_notification`, then `end_call`" | Impossible ordering — nothing runs after the call ends. The Ending section (l.270-273) states it **correctly** as pre-hangup, and `_end_call` only arms a hangup after the next reply | A second internal self-contradiction; the correct version is 250 lines away from the wrong one. |
| **K6** | Step 7 says "confirm your name is **{{name}}**"; step 9 passes `name` into `finalize_appointment` | `{{name}}` renders **`lead.first_name` only**, and the `finalize_appointment` handler `_split_name()`s the value back into first/last | Read-back confirms a partial name, and the round-trip can silently reshape it. Relevant to P4-14's read-back requirement. |
| **K7** | Language section hardcodes **en/es/fr/zh** as supported | `languages.py` marks exactly those `supported=True` (hi/bn → human callback) — **but the prompt ignores `TenantConfig.enabled_languages`** | A tenant that disables Spanish still has its agent promise Spanish. The multilingual subsystem is per-tenant configurable; the prompt is not. |
| **K8** | The file is written for one business: agent "Hailey", Jahid Khan, Coldwell Banker American Homes, two real phone numbers, `America/New_York` | Only 4 placeholders exist (`{{name}}`, `{{phone}}`, `{{email}}`, `{{service_interest}}`); `agent._substitutions` **also supplies `first_name`, `business_name`, `agent_name`, `transfer_number_default`, `transfer_number_fallback` — none of which the file uses** | **The default prompt for every new tenant is hardcoded to a different company.** The substitution machinery to fix this already exists and is simply not used. This is the single most consequential gap for P5-01, and the cheapest to close. |

### The two knowledge files

**`faq.md` (54 lines)** *is* the exact source `_kb_facts()` inlines — it selects `KnowledgeChunk` rows with `source='faq.md'` and concatenates them verbatim under *"Approved facts about the business — state these DIRECTLY and warmly when asked"*, capped at 3200 chars (the file is 2413 bytes, so all of it fits).

> **K9 — the Approved-facts block is silently empty for app-onboarded tenants.** Those chunks exist only if `rebuild_knowledge(tenant, include_default_files=True)` ran, which **only** `manage.py ingest_knowledge --defaults` passes. `tenants/kb_views.py:118` calls `rebuild_knowledge(tenant)` and `tenants/onboarding_views.py:94` passes `include_default_files=False`. **Every tenant onboarded through the app therefore gets an empty Approved-facts block with no error and no warning** — the agent loses its grounded business facts and falls back to whatever the prompt hardcodes. Material to **P8-01**.

Two smaller `faq.md` issues: its header ("Upload this file to the Retell Knowledge Base") is stale — ingestion is `voice/ingest.py _gather_default_files()` reading `settings.KB['FILES']`; and its "Service categories (public form options)" list omits **Investor** and **General**, which do exist in `crm.models.ServiceInterest` (9 choices).

**`compliance.md` (41 lines)** is **never loaded as a prompt.** `settings.KB['FILES'] = ['faq.md', 'compliance.md']`, so ingestion chunks it with `source='compliance.md'` — but `_kb_facts()` **deliberately excludes it** ("NOT compliance guardrails"), so it reaches the model **only if `lookup_info` RAG happens to retrieve it**. Consequences:

> **K10 — compliance guardrails are duplicated, divergent, and one copy is retrieval-dependent.** `agent_prompt_realestate.md` l.71-74 carries its own copy of the guardrails; the two wordings are **not identical**. There are now two sources of truth for compliance language (three, if `TenantConfig.business_facts` is set, which injects a further "Business facts (authoritative)" block).

> **K11 — the two documents disagree on when to transfer.** `compliance.md` lists "**High-intent / ready-to-act-soon prospects**" as an escalation trigger, while `agent_prompt_realestate.md` l.237 restricts transfer to "**Only if they ask for a human or sound urgent**" and `tools.py transfer_call` says "Only when they explicitly ask for a person or the situation clearly needs one". A high-intent buyer is exactly the caller both documents care most about, and they prescribe opposite behaviour.

`compliance.md` also ships stale Retell deployment instructions ("Paste the System instruction into the Retell agent's global prompt, and upload this file to the Knowledge Base") for what is now a Twilio ConversationRelay + OpenAI path, names only one tool (`mark_dnc`) while instructing "transfer to a human" without naming `transfer_call`/`create_human_followup`, and cites the NY DOS Fair Housing Notice and the brokerage SOP as documents the agent may offer to share — **neither is stored in the repo, so there is nothing to share**.

### What this means for the Phase 5 / Phase 7 verdicts

The prompt findings **confirm rather than change** the existing verdicts, and they sharpen what "PARTIAL" means in each case:

- **P5-04 (stage engine, ❌)** — the prompt is the *only* conversation control that exists: a 10-step OUTGOING flow, a 6-branch INCOMING flow, and a 4-step repair procedure, all as prose. There are **no stage names, no exit conditions, no per-stage allowed-tool sets and no max-question limits** anywhere in the file or the code. The flow is coherent prose; it is not a state machine, and nothing persists a transition.
- **P5-07 (closing checklist, 🟡)** — closing is a two-line script, then `send_notification`, then `end_call`. **There is no verification checklist** — no timezone/contact/next-step/open-question recap. The 🟡 rests entirely on the booking read-back, which does not run on non-booking outcomes.
- **P7-04 / P7-05 (question selection, objection handling, 🟡)** — both are inline prose rules with **no question bank, no stored objection library, no success metrics, and no persistence of which objection fired**. Step 10 lists 7 qualification targets and orders `update_lead_details` "the moment you learn each one"; three of those targets (beds/baths, motivation, current situation) **have no `Lead` column** and are routed into free-text `notes` → `qualification_notes`. The objection playbook is genuinely useful prose (soft-objection diagnosis, a scripted "just looking" rebuttal, `note_hesitation` + one benefit nudge) — but it is unversioned, unmeasured, and per-file rather than per-tenant.
- **P5-01 / P5-02** — K8 is the actionable one: the substitution machinery for multi-tenant prompt rendering **already exists** (`agent._substitutions` supplies `business_name`, `agent_name`, `transfer_number_*`) and the file simply does not use it. Fixing K1–K8 is a day of work that removes the largest single source of caller-visible incorrectness in the product, and should precede any component-split effort.

---

## What remains to build — priority order

Aligned to the roadmap's Sprint 1–2 recommendation (finish Phase 3, then lay the Phase 4 data foundation).

**Sprint 1 — Phase 3 completion (mostly UI + wiring; backend is close):**

**Sprint 0 — hours, not days. Do these first; they are one-liners with outsized blast radius.**

0a. **Close [V1](#verified-defects-adversarially-confirmed):** route `fn_log_callback` through `_resolve_lead(args)` like every sibling handler, and make `_resolve_lead` fail closed when call metadata carries no `tenant_id`. Add the isolation test that would have caught it. **One line + one test; closes the only confirmed cross-tenant write hole.**
0b. **Close [V2](#verified-defects-adversarially-confirmed):** tenant-scope the `lead_id`/`appointment_id` lookups in `messages_send`, allowlist `ctx` keys, and remove the `DEBUG` fail-open branch in `auth.py:60-65`. The team documented this hole in `ROUTE_INVENTORY.md` §7 and shipped past it.
0c. **Fix the prompt contradictions (K1, K3, K5, K8):** correct the stated business hours to match `SCHED_OPEN_HOUR`, delete the duplicate greeting in OUTGOING step 1, fix the impossible `send_notification` ordering at l.20, and render `business_name`/`agent_name`/`transfer_number_*` through the substitution machinery **that already exists**. Removes the largest source of caller-visible incorrectness in the product.
0d. **Add `.dockerignore` and a non-root `USER`** to `backend/Dockerfile` (cross-cutting defect 18) — `backend/.env`, `db.sqlite3` and `venv/` are currently baked into a GHCR-promoted image.
0e. **Fix [V5](#verified-defects-adversarially-confirmed):** three `.delay()` calls, plus set `EMAIL_TIMEOUT`.

**Sprint 1 — Phase 3 completion (mostly UI + wiring; backend is close):**

1. ~~**P3-01:** migrate Calendar creation and usage recording onto the idempotency ledger with deterministic keys; while there, give the SMS/email usage callers real `external_ref`s (defect 6).~~ **Done** — re-verified 2026-07-27. Successor item: put the Stripe webhook (`api/billing.py:89-141`) on the ledger; it is the last unprotected money path.
2. **P3-09:** flip pip-audit/npm-audit/trivy to blocking, add an expiring exception file, upload reports. Config-only, Critical. **Also fix the CI/release triggers** — `ci.yml` does not run on the branches work lands on, and `release.yml` runs only on a `main` frozen at Phase 0, so the certified pipeline has never executed on real content.
3. **Security and safety fixes bundled with P3-02/P3-03:** make `is_suppressed` match tenant-NULL rows (defect 1); enforce or delete the `inbound_calls` flag (defect 4); **decide fail-open vs fail-closed flag semantics and seed the kill-switch rows** ([V4](#v4--feature-flags-fail-open-by-design--medium--lead-verified) / defect 15) — note `STAGING_CERTIFICATION.md` precondition 3 already depends on flags that may not exist; split `messaging` into SMS and email keys; fix the **stale-`phone_hash`** DNC leak (defect 13, re-scoped — re-hash on `phone` change rather than only when empty); fix consent self-grant and make the AI-disclosure sentence non-overridable ([V3](#verified-defects-adversarially-confirmed), including the test that currently asserts the drop).
3b. **Install a frontend test runner (vitest + @testing-library/react) before building the five operator pages**, not after. There is currently **no runner and zero test files**; every page below would otherwise ship verified only by `tsc`.
3c. **Reconcile `.coveragerc` with the routed module set** (defect 19) and re-measure the gate — the certified 70 %/75 % figures exclude routed billing, onboarding, permissions and webhook code, and one omit entry names a deleted file.
4. **The five missing operator pages** — flags (with required reason, typed confirm, red emergency states), suppression (list/search + confirmed removal), health (4-state model + storage/telephony/OpenAI/GCal/beat/relay probes), DLQ (REST layer + audited, confirmed replay/discard), and richer logs/recordings (correlation trace, lifecycle timeline, log CSV export, recording retry/delete). The single largest chunk of Phase 3.
5. **P3-08:** install `django-storages[s3]`/boto3, deploy against a real bucket per environment, signed URLs (or document the authed proxy), storage health probe.
6. **P3-10:** extend the certification plan with live telephony/booking scenario rows (it currently has none), then execute it on staging and record evidence + sign-off.

**Sprint 2 — Phase 4 data foundation (greenfield modeling):**

7. **LeadFact + memory timeline + first/latest interaction snapshots + conflict resolution (P4-01…P4-06):** new append-only tables (reuse the `Consent` pattern), a retrieval module feeding prompt assembly, and — first of all — stop the destructive overwrites in `booking.py:46-48` and `tools.py:659-681` (defect 2).
8. **Question stack (P4-09…P4-16):** AIQuestion model with typed answers, QuestionSet, conditional logic, `record_question_answer` tool + CallQuestionAnswer, validation layer (extend `crm/utils/validate.py`), lead/call answer panels.
9. **Structured post-call extraction + review queue (P4-08, P4-17, P4-18):** extend `analyze_call_task`, move `_ai_summary` onto the worker, provenance-separated notes, answers attached to appointments + rep prep note (P4-19).

**After Sprint 2, in dependency order:** P5-04 stage engine → P5-03 fresh call plans → P5-05/07 opening/closing engines with metrics (P5-06/08); P6-04 proposals → P6-07 canary/rollback → P6-05 clustering; P7-03 carrier adapters and P7-01 voice config; P8-01 approval workflow → P8-02 hybrid retrieval → P8-03/04 conflict + freshness; P9 breadth (scenario matrix, voicemail, canary calls, cost metrics, dashboard filters, browser-level E2E) throughout.

**Documentation debt — schedule it, do not let it accumulate further.** Fourteen distinct contradictions between `docs/` and the tree are catalogued above, including two documents that describe deleted files, a self-declared tie-breaker that is wrong on five sections, a machine-readable YAML inventory that cannot be reproduced, and two security documents that disagree about whether an SSRF guard exists. The cheapest durable fixes, in order: (1) regenerate `ROUTE_INVENTORY.md` from the live URLconfs and delete the duplicate `/api/prompts`, `/api/templates`, `/api/team/invite` registrations with colliding `name=` values; (2) re-run the parked-module import probe at HEAD and delete entries for removed files; (3) extend `SECURITY_REGRESSION_NOTES.md` — the one document that verified clean — to cover the Phase 2 surfaces (flags, idempotency, replay window, trusted-proxy IP); (4) re-point or expire the two completion reports, which are currently cited as evidence for claims the tree does not support; (5) fix the nonexistent `/api/webhooks/twilio` URL in `qa_checklist.md`, which currently instructs testers to configure a 404.
