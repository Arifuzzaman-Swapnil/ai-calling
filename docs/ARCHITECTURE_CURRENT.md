# Architecture — Current State (Phase 1H)

- **As of:** 2026-07-18, branch `integrate/phase1b-merge` @ `fc72893` (the authoritative
  branch per [ADR-001](adr/ADR-001-authoritative-branch.md)).
- **What this is:** the single up-to-date description of every subsystem and its real
  status on this tree. Where an older document disagrees with this one, this one wins
  (and the older one should be fixed or banner-marked historical).
- **Status legend:**
  - **WORKING** — routed/wired on this tree, exercised by the automated suite or by code
    paths the suite covers.
  - **PARTIALLY IMPLEMENTED** — a real, deliberate slice works; the remainder is scoped
    and deferred (not broken, not pretending).
  - **PARKED** — present in-tree but unrouted/not integrated (mostly fork code kept by
    the reconciliation merge). Inventory: [PARKED_MODULES.md](PARKED_MODULES.md).
  - **PLANNED** — decided and scheduled for a later phase; little or no code on this tree.
  - **DEPRECATED** — kept only for backward compatibility; do not build on it.

For exact routes, auth and side effects see [ROUTE_INVENTORY.md](ROUTE_INVENTORY.md).
For the migration DAG see [MIGRATION_GRAPH.md](MIGRATION_GRAPH.md). For the
regression-blocking security guarantees see
[SECURITY_REGRESSION_NOTES.md](SECURITY_REGRESSION_NOTES.md).

## The defining design decision

**The carrier owns the audio; the backend owns only text.** Twilio/Telnyx perform
speech-to-text and text-to-speech at the network edge (ConversationRelay / TeXML); the
FastAPI relay receives *text* frames over a WebSocket, runs one OpenAI tool-calling turn,
and returns *text*. There is no in-process audio buffer and no self-hosted STT/TTS on any
routed path. (A direct speech-to-speech bridge exists in-tree as `voice/realtime.py` but
is **PARKED** — see below.)

## Runtime topology

| Process | Port | Role | Status |
|---|---|---|---|
| Django (DRF + admin) — `backend/manage.py runserver` / gunicorn | 8000 | REST API, dashboard backend, carrier webhooks, mid-call `fn_*` function endpoints, admin CRM | WORKING |
| FastAPI relay — `uvicorn voice.relay_server:app` | 8001 | Carrier ⇄ OpenAI text bridge; also hosts the DB-driven scheduler thread on startup (`SCHEDULER_ENABLED`) | WORKING |
| Celery worker + beat — `celery -A config worker/beat` | — | Durable background work; **eager/inline when `CELERY_ENABLED=False` (dev default); production boot refuses to start without it** (`config/settings.py`) | WORKING |
| React dev server (Vite) / static build | 5173 | Tenant dashboard SPA | WORKING |

Django and the relay share **one database and one ORM**: the relay calls
`django.setup()` at import (`backend/voice/relay_server.py`) — no HTTP self-calls.

## Subsystems

### 1. Django API (`backend/api/`, `backend/crm/`, `backend/tenants/`) — WORKING

- DRF + SimpleJWT auth; every dashboard endpoint resolves the tenant via
  `require_tenant(request)` and filters by it (cross-tenant access → 403/404).
- Three route families (full inventory with auth/idempotency/side effects per route in
  [ROUTE_INVENTORY.md](ROUTE_INVENTORY.md)):
  - public endpoints (lead intake, `/apply` form, token-gated self-serve
    reschedule/cancel `manage_*` views);
  - signature-verified carrier webhooks (`backend/api/auth.py`: Twilio HMAC, Telnyx
    Ed25519, Retell SDK verification — each fail-open only in `DEBUG`, fail-closed in
    production);
  - the six mid-call `fn_*` function endpoints (bearer function-token, constant-time
    compare; the preserved `fe015b3` security fix —
    [SECURITY_REGRESSION_NOTES.md](SECURITY_REGRESSION_NOTES.md)).
- Django admin remains a full back-office CRM (color-coded statuses, inline call
  logs/appointments/messages).

### 2. FastAPI voice relay (`backend/voice/relay_server.py`) — WORKING

- Carrier-owned audio + **text relay**: renders `<Connect><ConversationRelay>` markup at
  `/voice/twiml` for both Twilio (TwiML) and Telnyx (TeXML) — same WebSocket text
  protocol, different voice-id catalogs/attributes.
- Direction-aware: an explicit `lead_id` means we dialed (outbound); inbound resolves the
  tenant from the dialed number (`TenantPhoneNumber.e164`) and the lead from the caller's
  number, so returning callers are recognized.
- The live call runs over the `/voice/relay` WebSocket: buffered interim transcripts,
  final-utterance turns, barge-in/interrupt repair (text mode), tool side effects, per-turn
  state persistence, and a single guarded `_finalize` → `voice/postcall.save_call`
  (CallLog + transcript, protected re-score, post-call SMS, analysis dispatch).
- Safe rendering is centralized: provider allowlist before interpolation, voice-id
  allowlist, `quoteattr()` on every interpolated attribute, and the shared
  `voice/twiml_safe.py` renderer for sample TwiML (see
  [SECURITY_REGRESSION_NOTES.md](SECURITY_REGRESSION_NOTES.md)).
- Session state (`backend/voice/state.py`): Redis-backed when `REDIS_URL` is set (relay is
  then stateless and horizontally scalable), in-memory dict fallback for dev.

### 3. Telephony providers — WORKING (three interchangeable paths)

| Path | How it runs | Selected via | Status |
|---|---|---|---|
| Twilio + OpenAI (self-hosted) | Twilio phone + speech; our relay runs the text/LLM loop | `VOICE_PROVIDER=twilio` | WORKING |
| Telnyx + OpenAI (self-hosted) | Same relay/brain; TeXML dialing, Ed25519 webhooks, Telnyx SMS + delivery webhooks | `VOICE_PROVIDER=telnyx` | WORKING |
| Retell AI (managed) | Conversation runs in Retell's cloud; our backend exposes the `fn_*` REST functions + post-call webhook | `VOICE_PROVIDER=retell` | WORKING (legacy path, retained) |

AMD (answering-machine detection) drops voicemail pickups on the self-hosted paths.

### 4. OpenAI reasoning (`backend/voice/agent.py`, `backend/voice/tools.py`) — WORKING

- Chat-completions **tool-calling loop** (sync, driven from the async relay via a
  threadpool), max 5 tool hops per turn.
- Prompt: per-tenant `TenantConfig.agent_prompt`, else the bundled
  `backend/knowledge/agent_prompt_realestate.md`.
- Structured tool contract: `ToolResult {status, code, user_message, data}`, pydantic arg
  schemas, per-`tool_call_id` replay cache, latency logged into the per-call decision
  trace (`CallLog.trace` + `prompt_version` hash).
- The prompt/tool contract is regression-tested against the real `OPENAI_TOOLS` list (a
  prompt once referenced three nonexistent tool names — that class of bug is now tested).

### 5. Realtime speech-to-speech (`backend/voice/realtime.py`) — PARKED

- A direct carrier-audio ⇄ OpenAI Realtime API bridge from the fbnayem fork. **It exists
  in this repository** — earlier documents claiming "no Realtime code exists in this
  repo / it lives in a separate repo" described swapnil's pre-merge repo and are
  corrected: the fork *was* that separate repo, and the reconciliation merge (`f9e95bd`)
  parked its code here.
- Not routed: `relay_server.py` never imports `voice.realtime`, and the Settings-page
  "Voice Engine" (speech-to-speech) option was removed in `4c8d2c5`.
- Adoption is **Phase 3** — revisit intent first, then port onto v1.2's
  `voice.agent/state/tools` (notes and preconditions in
  [repository/PARKED_MODULE_INVENTORY.md](repository/PARKED_MODULE_INVENTORY.md)).

### 6. Scheduling engine (`backend/crm/services/scheduling.py`, `booking.py`, `datetime_resolver.py`) — WORKING

- Native slot engine (no Cal.com): working hours, per-event-type durations, lead-time
  buffer, per-tenant policy (workdays/notice/window/step/buffers/holidays on
  `TenantConfig`), bounded booking window.
- **Hold → read-back → finalize** confirmation gate (`SlotHold`, one active hold per
  lead, expiry) before any booking is final.
- **Double-book prevention** lives in `create_booking`: transactional
  `select_for_update` conflict re-check (why CI runs Postgres — the lock is a no-op on
  SQLite). Reschedule is atomic and self-conflict-safe.
- `_google_intervals` folds the owner's **synced Google Calendar busy times** into every
  slot computation (ported at `7440035`; tests in
  `backend/api/tests/test_scheduling_google.py`).
- Business/caller/UTC datetime resolution with spoken zone names, DST-stable.

### 7. Google integrations — WORKING

- **Calendar** (`backend/crm/services/google_calendar.py`; `GoogleAccount`,
  `GoogleCalendarEvent`, plus `Task`/`TimeOff`): pushes booked appointments to the
  owner's calendar (Meet links), stores synced busy events, and those busy times +
  time-off block native slots (see §6).
- **Sheets** (`backend/crm/services/sheets_sync.py`; `SheetSource`): polls enabled
  sheets (~every 5 minutes via scheduler tick / Celery beat), imports new rows as leads,
  optional `auto_call`. Malformed sheet-config input is rejected with a 400 at write time
  (part of the input-validation regression set).
- The fork's calendar **reconciliation sweep** (durability for failed Google pushes) was
  *not* ported — it remains a fork differentiator for a later phase.

### 8. Background work: Celery + scheduler thread (`backend/config/celery.py`, `backend/crm/tasks.py`, `backend/crm/services/scheduler.py`) — WORKING

- Dual dispatch: with `CELERY_ENABLED=False` (dev default) every `@shared_task` runs
  eagerly inline; with `DEBUG=False` production **refuses to boot** unless Celery is
  enabled.
- Beat schedule: `run-scheduler-tick` (60 s), `sync-sheets` (300 s),
  `purge-expired-recordings` (daily).
- The same tick logic also runs as a lightweight daemon thread inside the relay
  (startup hook, `SCHEDULER_ENABLED` toggle) and/or standalone via
  `manage.py run_scheduler` — four idempotent jobs per pass: stale-call sweep (never
  answered → `no_answer` + auto-retry), due retries (max 2 after the first dial, 2 h
  apart, consent/DNC re-checked at dial time), 30-minute reminders (a
  `Message(kind=REMINDER_30M)` row is the idempotency guard), sheet auto-sync.

### 9. Database & caching — WORKING

- SQLite by default in dev; `DATABASE_URL` switches to **Postgres** (what production and
  CI use — `postgres:16` service in `.github/workflows/ci.yml`).
- Migration state: leaves `crm/0016` + `tenants/0006`, `makemigrations --check` clean —
  full DAG and the fork-migration removals in [MIGRATION_GRAPH.md](MIGRATION_GRAPH.md).
- Redis (`REDIS_URL`, `rediss://` supported): voice-session store + Celery broker;
  in-memory fallbacks keep dev credential-free.
- Secrets at rest: Fernet `EncryptedTextField` (Twilio token, OpenAI key, Google
  service-account JSON); production boot guards refuse default keys.

### 10. Messaging: SMS + email (`backend/crm/tasks.py`, `crm/services/twilio_sms.py`, `telephony_telnyx.py`, `crm/emails.py`, `email_send.py`) — WORKING

- Consent-gated at a single chokepoint (see §11); disposition-routed messaging (booked /
  no-answer / callback / DNC each route differently), quiet hours, send dedupe.
- Delivery-status webhooks for both Twilio and Telnyx via one shared handler.
- Email confirmations/reminders with token-gated self-serve reschedule/cancel links.

### 11. Compliance (TCPA) — WORKING

- One chokepoint: `crm/utils/consent.py` — `can_call` (not DNC + voice consent + local
  calling window), `can_sms`/`can_email`, `revoke_all` (STOP/DNC → flip all flags +
  audit row per channel).
- DNC is enforced **in code**, not prompt-only: mid-call `mark_dnc` tool +
  `fn_mark_dnc`; `SuppressedNumber` written *before* purge so a re-imported purged
  number is born DNC; the mid-call-DNC-stomped-by-post-call-scoring bug is fixed and
  regression-tested.
- Inbound callers do **not** gain outbound-marketing consent by merely calling in
  (fixed + regression-tested).

### 12. Knowledge base / RAG (`backend/voice/rag.py`, `ingest.py`, `tenants/kb_views.py`) — WORKING

- Self-service ingestion: website / PDF / DOCX / MD / TXT → ~600-char chunks →
  `text-embedding-3-small` embeddings → `KnowledgeChunk`; SSRF guard
  (`voice/url_guard.py`) blocks private/metadata URLs on fetches.
- At call time `lookup_info` ranks by cosine similarity (top-K, min-score) so factual
  answers come only from approved content.
- `backend/voice/vision.py` (screenshot/image KB ingestion from the fork) — **PARKED**
  (orphaned, unrouted).

### 13. Call recording (`backend/voice/recording.py`) — WORKING

- Dedup guard, size/MIME caps, sha256 integrity, daily retention purge (beat task),
  HTTP Range playback, per-tenant recording disclosure (`tenants/0006`).
- S3 storage backend: config exists env-gated (`RECORDINGS_S3_*`) but is
  **live-unverified** against a real bucket — treat as PARTIALLY IMPLEMENTED until a
  bucket test passes.

### 14. Call-quality evaluation (`backend/crm/services/call_evaluator.py` + `CallAnalysis`) — WORKING

- Post-call scoring per call: 7 deterministic rules (each failure cites evidence),
  weighted score, optional LLM layer that skips cleanly without a key; persisted on
  `CallAnalysis` (one-to-one with `CallLog`, from `crm/0016`); idempotent
  `update_or_create`.
- **Two designs exist historically.** The fork's alternative
  (`ai_score`/`hallucination_detected`/… written by `crm/tasks_analysis.py`) is
  **PARKED (REFERENCE_ONLY)** on this tree; earlier claims that "`CallAnalysis` never
  existed" were true only of swapnil's pre-merge repo. The reconciliation plan — one
  model, one table, merge the fork's fields deliberately in Phase 2 — is
  [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md).

### 15. Offline eval harness (`backend/voice/eval/*`, `manage.py eval_agent`) — PARTIALLY IMPLEMENTED (runnable now; DB persistence deferred)

- A non-routed **developer CLI**: runs scripted caller scenarios against the *real*
  agent brain (`voice.agent.respond`) with no telephony, inside one rolled-back
  transaction; scores with a deterministic layer + a skeptical LLM judge; writes JSON
  scorecards to `backend/eval_results/` (a baseline is committed).
- Deferred to Phase 2 (Agent Governance): `--prompt-id/--prompt-name` pinning raises a
  controlled `CommandError` (needs the `AgentPrompt` model), and `EvalRun`/`EvalResult`
  DB persistence degrades gracefully to JSON-only.

### 16. Prompt versioning / A/B management — PLANNED (Phase 2)

- The models (`AgentPrompt`, `EvalRun`, `EvalResult`) do **not** exist on this tree.
- Fork artifacts are parked awaiting them: `tenants/prompt_views.py` and
  `crm/management/commands/migrate_prompts.py` (QUARANTINE — import-fail on the missing
  model), plus the removed `Prompts.tsx` frontend page (recoverable at `ac73cd0`).

### 17. Web-search router (`backend/crm/services/web_search.py`) — PARTIALLY IMPLEMENTED

- KB-first question routing with a `lookup_current_info` seam that **answers honestly
  when unconfigured**; no real search provider is chosen or wired (`_search_impl`
  raises `NotImplementedError` once a key is set — deliberately loud).

### 18. Frontend (`frontend/`, React 18 + Vite + TypeScript) — WORKING

- 12 routed pages on this tree: Overview, Leads, LeadDetail, Appointments, Calendar,
  Settings, TestAgent (in-browser agent sandbox), Admin (platform admin), Login, Signup,
  PublicLeadForm (`/apply`), ManageAppointment (self-serve).
- CI runs `typecheck` + production `build`; there are **no frontend tests and no lint
  script yet** (lint is a Phase 1F item).
- Four fork pages are PARKED-out-of-tree but recoverable from `ac73cd0`: LeadsBin,
  LiveCalls, Logs, Prompts (see
  [repository/PARKED_MODULE_INVENTORY.md](repository/PARKED_MODULE_INVENTORY.md)).

### 19. Parked multi-tenant business views — PARKED

- In-tree, unrouted, some import-broken on missing models (`Campaign*`, `TenantInvite`,
  `MessageTemplate`, `SystemLog`, `TenantWebhook`): `tenants/{campaign,team,template,
  onboarding}_views.py`, `api/{log_views,dashboard_views,billing}.py`,
  `tenants/webhooks.py`, plus support modules.
- None of it affects runtime (`manage.py check` is clean; nothing routed imports them).
  Human summary: [PARKED_MODULES.md](PARKED_MODULES.md); authoritative per-file record:
  [repository/PARKED_MODULE_INVENTORY.yaml](repository/PARKED_MODULE_INVENTORY.yaml).

### 20. Deployment artifacts (`backend/Dockerfile`, `docker-compose.yml`, `nginx/nginx.conf`) — PARKED

- Present but not exercised by CI and not production-ready (no `.dockerignore`, no TLS
  server block, root-level `.env` expectation). Security preconditions are recorded in
  the parked-module inventory; adoption belongs to a deployment phase.

### 21. Deprecated / vestigial

- `Appointment.calcom_booking_id` — DEPRECATED nullable vestige of the original Cal.com
  plan; the native calendar never uses it.
- The Settings-page "Voice Engine (Latency)" speech-to-speech dropdown — REMOVED
  (`4c8d2c5`); its backend counterpart is the PARKED `voice/realtime.py` (§5).

## Corrected legacy claims (why some older docs disagree)

| Stale claim (where) | Truth on this tree |
|---|---|
| "No Realtime code exists in this repository / it lives in a separate repo" (`docs/FEATURE_MATRIX.md`, `PROJECT_PROGRESS_REPORT_FULL.md`) | `voice/realtime.py` is in-tree and PARKED. The "separate repo" was the fbnayem fork, merged at `f9e95bd`. |
| "`CallAnalysis`/`tasks_analysis.py` never existed (built fresh in Phase 5)" | True only of swapnil's pre-merge repo. The fork's design existed and is parked here as REFERENCE_ONLY; the shipped model is `crm/0016`'s. See [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md). |
| Hardcoded counts ("19 backend tests", "171 tests", "13 pages", "21 models") | Snapshots of their dates. For current numbers **see the latest CI run** and `git`/`manage.py` output, not a document. |

## Document map

| Question | Document |
|---|---|
| Which branch is the truth? | [adr/ADR-001-authoritative-branch.md](adr/ADR-001-authoritative-branch.md), [repository/BRANCH_TOPOLOGY.md](repository/BRANCH_TOPOLOGY.md) |
| What did the merge adopt/park/remove? | [repository/MERGE_RECONCILIATION_STATUS.md](repository/MERGE_RECONCILIATION_STATUS.md) |
| Repo status right now | [REPOSITORY_STATUS.md](REPOSITORY_STATUS.md) |
| Every route, its auth + side effects | [ROUTE_INVENTORY.md](ROUTE_INVENTORY.md) |
| Migration DAG + why `--merge` was insufficient | [MIGRATION_GRAPH.md](MIGRATION_GRAPH.md) |
| Security guarantees that must never regress | [SECURITY_REGRESSION_NOTES.md](SECURITY_REGRESSION_NOTES.md) |
| What's parked and what it needs | [PARKED_MODULES.md](PARKED_MODULES.md), [repository/PARKED_MODULE_INVENTORY.md](repository/PARKED_MODULE_INVENTORY.md) |
| The two CallAnalysis designs | [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md) |
| Historical feature-by-feature verification (pre-merge) | [FEATURE_MATRIX.md](FEATURE_MATRIX.md) |
| Manual QA scripts | [MANUAL_TEST_GUIDE.md](MANUAL_TEST_GUIDE.md) |
