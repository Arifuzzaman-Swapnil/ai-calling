# AI Calling System — Project Progress Report

**Project:** AI Calling System — Real-estate lead calling, qualification, booking & CRM
**Original client:** Jahid Khan / Coldwell Banker American Homes (NY area)
**Product direction:** evolved into **"Part P"** — a multi-tenant SaaS platform any business can sign up for
**Report date:** 2026-07-08
**Prepared from:** a full read of the codebase, change logs, and architecture docs
**Spec source:** `jahid_khan_ai_calling_system_dev_requirements.docx`

---

## 1. Executive Summary

The AI Calling System is a production-grade platform in which an **AI voice agent phones real-estate
leads, qualifies them, books consultations on a native calendar, and follows up by SMS/email** — all
behind a hard **TCPA compliance gate** enforced in code.

The project has progressed through three major build phases:

1. **MVP / single-client** (mid-June 2026) — the full lead → call → book → follow-up pipeline for one realtor.
2. **Multi-tenant SaaS conversion** (2026-06-24) — accounts, per-tenant config, billing limits, encrypted secrets, audit logging, self-service KB, in-browser agent tester, platform-admin console.
3. **Multi-provider voice + pre-call intelligence** (2026-06-28) — a second telephony provider (Telnyx), an AI-generated per-lead call script, manual messaging, and relay/agent hardening.

**Current status:** the system is **feature-complete for its core scope and internally verified**. We are currently executing **Phase 0 (Baseline Cleanup)** and **Phase 1 (Critical Bug Fixes)** to ensure call reliability and production readiness.

| Dimension | Status |
|---|---|
| Core calling pipeline (intake → call → book → follow-up) | ✅ Complete & tested |
| Multi-tenant SaaS platform | ✅ Complete |
| Voice providers | ✅ Twilio · ✅ Telnyx · ✅ Retell (3 paths) |
| Compliance (TCPA) | ✅ Enforced in code |
| Frontend dashboard | ✅ Complete (13 pages) |
| Knowledge base / RAG | ✅ Complete |
| Call Reliability (AMD, Async Google Cal, Retries) | 🔄 In Progress (Phase 1) |
| Live end-to-end call in production env | 🟡 Pending |

---

## 2. What the System Is

It is the **system of record + integration brain** sitting between an AI voice agent and the real world.
There are **three interchangeable "voice brains,"** and the rest of the system (CRM, scheduling, booking,
scoring, messaging, dashboard, compliance) is shared by all of them:

| Voice path | How the conversation runs | Selected via |
|---|---|---|
| **Self-hosted — Twilio + OpenAI** | Twilio handles phone + speech; our FastAPI relay runs an OpenAI tool-calling loop in-process | `VOICE_PROVIDER=twilio` |
| **Self-hosted — Telnyx + OpenAI** | Same relay + brain; Telnyx TeXML dialing and speech | `VOICE_PROVIDER=telnyx` |
| **Managed — Retell AI** | Conversation runs in Retell's cloud; our backend exposes REST function + webhook endpoints Retell calls | `VOICE_PROVIDER=retell` |

```
Website / manual / Google Sheet
        │
        ▼
POST /api/leads/intake ──► compliance gate (can_call) ──► trigger_outbound_call()
        │                                                        │
        │                                    ┌───────────────────┴───────────────────┐
        │                              twilio/telnyx                              retell
        │                                    │                                       │
        │                        FastAPI relay (:8001)                     Retell cloud agent
        │                        OpenAI brain + tools                       /api/functions/*
        │                        (RAG, booking, calendar)                          │
        │                                    │                                       │
        └──────────────►  native calendar booking · SMS · email · lead scoring  ◄───┘
                                             │
                                        React dashboard (:5173) + Django admin CRM
```

---

## 3. Development Timeline & Phase Detail

### Phase 1 — MVP / Single-client core (built ~2026-06-17)

Delivered the entire operational pipeline as **real Django code** (replacing the spec's assumed
no-code n8n + Cal.com + Google Sheets stack):

- **Lead intake** with E.164 phone normalization, 24h dedupe by phone hash, timezone inference from area code.
- **Outbound calling** through a single compliance-gated entry point.
- **Native calendar** — a pure-Python slot engine (working hours, per-event-type durations, lead-time buffer, double-book guard) replacing Cal.com.
- **Post-call scoring** — rule-based (tunable, no ML): hot/warm/nurture + recommended next action.
- **Messaging** — consent-gated SMS (Twilio) + no-answer retry sequence.
- **CRM** — Django admin with color-coded status, consent icons, inline call logs/appointments/messages, one-click "Call now."
- **React dashboard** — Overview (KPIs), Leads, Lead detail, Appointments + a public `/apply` lead form.
- **Compliance** — every call/SMS passes a single chokepoint; STOP/DNC writes an append-only audit trail.

### Phase 2 — Multi-tenant SaaS conversion (2026-06-24)

Converted the single-client tool into a platform ("Part P") any business can sign up for and run their
own agent on:

- **New `tenants/` app** — `Tenant`, `TenantMembership`, `TenantConfig`, `KnowledgeSource`, `TenantPhoneNumber`, `Subscription` (free/starter/pro plan limits), `UsageRecord`, `AuditLog`, `PlatformSetting`.
- **JWT auth** (SimpleJWT) — signup/login/me; every dashboard endpoint now filters strictly by tenant (~19 tenant checks added); cross-tenant access returns 403.
- **Secret encryption at rest** — Fernet `EncryptedTextField` for Twilio token, OpenAI key, Google service-account JSON.
- **Self-service knowledge base** — upload website / PDF / DOCX / MD / TXT (with an **SSRF guard** blocking private/metadata URLs), rebuild, delete.
- **In-browser "Test your agent"** — chat with the agent without a phone.
- **Platform-admin console** — list/detail/suspend tenants, audit feed, set the global OpenAI key.
- **Usage metering + quota gates** so a tenant can't exceed plan call-minute/SMS limits.
- **Barge-in / talk-over handling** — the agent stops and listens when the caller speaks, and the transcript is trimmed to what the caller actually heard.
- **Prod boot guards** — refuses to start with the default secret key or encryption key.

### Phase 3 — Multi-provider voice + pre-call intelligence (2026-06-28)

- **Telnyx voice provider** — a real second self-hosted provider beside Twilio, sharing the same relay + OpenAI brain (Telnyx Conversation Relay speaks the same text-WebSocket protocol); Ed25519 webhook verification; provider-aware CallLog keying to avoid duplicate rows.
- **Pre-call AI call-script** — a per-lead structured Q&A plan (`{opening, goals, questions, objections, talking_points}`) generated from the lead profile + tenant KB, editable in the dashboard, snapshotted onto the CallLog at dial time and injected into the live agent. A fallback script guarantees a call is never blocked by a generation failure.
- **Manual SMS / email to a lead** — consent-gated, one-off sends from the dashboard.
- **Schema + migration 0008** — `CallLog.provider`, `CallLog.script`, `Lead.call_script`, `Appointment.is_test`.
- **Research & decision docs** — Grasshopper feasibility, calling-provider comparison, best-calling-app ranking (Telnyx #1, Retell #2, Vapi #3).
- **Relay hardening** — buffers interim (partial) transcripts, responds only on the final utterance, ignores prompts before setup.

## ✅ Phase 0: Baseline Cleanup, Documentation, and QA Foundation
- **Status:** **Completed**
- **Highlights:** Recovered progress report, standardized environment setup, added test seeding script, defined manual QA smoke tests.

## ✅ Phase 1: Critical Bug Fixes
- **Status:** **Completed**
- **Highlights:** Fixed scheduler dropping leads due to timezone constraints, added 24-hour appointment reminders, moved Google Calendar sync to Celery background task, implemented Telnyx tenant fields in UI/models, configured Twilio AMD webhook, and enhanced call failure logging for skipped calls.

## 🚀 Phase 2: Production Infrastructure, Security, and Observability
- **Status:** **Completed**
- **Highlights:** Containerized the application with Docker and docker-compose. Migrated the thread-based scheduler to Celery Beat for multi-worker support. Implemented JSON structured logging, Sentry integration, Token refresh views, and runbooks for backup and restoration.

## ⏳ Phase 3: Billing, SaaS Onboarding, and Tenant Maturity
- **Status:** **Completed**
- **Highlights:** Integrated Stripe Checkout and Customer Portal APIs. Added webhooks to manage Stripe subscription lifecycle (`checkout.session.completed`, `customer.subscription.updated`). Enforced `monthly_call_minutes`, `monthly_sms`, `email`, and token quotas via `tenants/usage.py`. Added RBAC with `TenantInvite` model and role-based permissions (`IsTenantAdmin`, `IsTenantOwner`). Created self-service onboarding wizard and test validation endpoints (Twilio/Calendar/KB).

## 📊 Phase 4: Customer-Facing Product Polish and Revenue Features
- **Status:** **Completed**
- **Highlights:** Built out the dashboard API for Live Calls (`GET /api/calls/live`), Funnel Analytics (`GET /api/metrics/funnel`), and streaming CSV Exports (`GET /api/exports`). Implemented a production-grade Campaign engine (`Campaign`, `CampaignStep`, `LeadEnrollment`) for workflow automation, and added dynamic `MessageTemplate` CRUD and rendering to replace hardcoded strings. Enhanced `LeadListView` with advanced filtering (`disposition`, `needs_review`, `campaign_id`).

## 📈 Phase 5: Scale, Analytics, AI Quality, and White-Label (Next Up)
- **Status:** **Not Started**

### Additional integration present in code

- **Google Calendar two-way availability** — models `GoogleAccount`, `GoogleCalendarEvent`, plus `Task` and `TimeOff` (migration 0006, `crm/services/google_calendar.py`) so external calendar busy-times and time-off block booking slots.

---

## 4. Architecture Overview

### Runtime topology (three processes; only Django is mandatory)

| Process | Port | Role |
|---|---|---|
| **Django (DRF + admin CRM)** | 8000 | REST API, dashboard backend, Retell/Telnyx/Twilio webhooks & functions |
| **FastAPI relay** (`voice.relay_server:app`) | 8001 | Carrier ⇄ OpenAI bridge for self-hosted voice; shares the Django ORM |
| **Celery worker + beat** | — | Retries/reminders/sheet-sync; optional — runs **eagerly inline** when `CELERY_ENABLED=False` (default dev) |
| **React dev server (Vite)** | 5173 | Dashboard SPA |

Both server processes operate on **one database** (SQLite dev / Postgres prod). The relay calls
`django.setup()` on boot so it reuses the same models and services with **no HTTP self-calls**.

### Data model — 21 models

- **CRM (12):** `Lead`, `Consent`, `CallLog`, `Appointment`, `Message`, `SheetSource`, `SiteSetting`, `KnowledgeChunk`, `Task`, `TimeOff`, `GoogleAccount`, `GoogleCalendarEvent`.
- **Tenancy (9):** `Tenant`, `TenantMembership`, `TenantConfig`, `KnowledgeSource`, `TenantPhoneNumber`, `Subscription`, `UsageRecord`, `AuditLog`, `PlatformSetting`.
- Times stored **UTC** (`USE_TZ=True`), default project tz `America/New_York`. Every business model carries a nullable `tenant` FK for isolation with graceful single-tenant fallback.

### Compliance architecture (a single chokepoint)

`crm/utils/consent.py` — `can_call` (not DNC + voice consent + inside local calling window),
`can_sms` / `can_email`, and `revoke_all` (STOP / DNC → flip all flags + status `dnc` + audit row per
channel). Inbound `STOP/UNSUBSCRIBE/CANCEL` → instant DNC. The agent is barred (via `compliance.md`)
from legal/financial/valuation advice and protected-characteristic questions.

### Knowledge base / RAG

`ingest_knowledge` extracts (website/PDF/DOCX/MD/TXT) → chunks (~600 chars, 80 overlap) → embeds
(`text-embedding-3-small`) → stores `KnowledgeChunk`. At call time `lookup_info` ranks chunks by
cosine similarity (top-K=4, min-score 0.25) so **the agent answers only from approved facts**.

---

## 5. Feature Completion Matrix

| # | Feature | Status | Notes |
|---|---|---|---|
| 1 | Lead intake (form / manual / Google Sheet) | ✅ Complete | E.164 normalize, dedupe, tz inference |
| 2 | Outbound calling — Twilio | ✅ Complete | Self-hosted relay + OpenAI |
| 3 | Outbound calling — Telnyx | ✅ Code complete | 🟡 1 live call pending to confirm field names |
| 4 | Outbound calling — Retell (managed) | ✅ Complete | REST functions + webhook |
| 5 | Native calendar booking engine | ✅ Complete | Conflict-safe, double-book guard, tz-aware |
| 6 | Google Calendar availability import | ✅ Present | Busy-times + time-off block slots |
| 7 | Pre-call AI call-script | ✅ Complete | Generate/edit/inject, fallback-safe |
| 8 | Post-call lead scoring | ✅ Complete | Rule-based, tunable |
| 9 | SMS (confirmations/reminders/follow-ups/retry) | ✅ Complete | Consent-gated, TCPA copy |
| 10 | Email + self-serve reschedule/cancel links | ✅ Complete | Token-gated public flow |
| 11 | Manual SMS/email to a lead | ✅ Complete | Consent-gated |
| 12 | RAG knowledge base | ✅ Complete | Per-tenant, SSRF-guarded ingestion |
| 13 | TCPA compliance gate + audit trail | ✅ Complete | Single chokepoint, enforced in code |
| 14 | Multi-tenant isolation | ✅ Complete | JWT + per-request tenant filter |
| 15 | Per-tenant configuration (agent/voice/hours/telephony) | ✅ Complete | Settings UI |
| 16 | Secret encryption at rest | ✅ Complete | Fernet |
| 17 | Usage metering + plan quotas | ✅ Complete | free/starter/pro |
| 18 | Platform-admin console | ✅ Complete | Suspend, audit feed, global key |
| 19 | In-browser agent tester | ✅ Complete | No phone needed |
| 20 | React dashboard (13 pages) | ✅ Complete | Clean production build |
| 21 | Django admin CRM | ✅ Complete | Replaces Google Sheets |
| 22 | Async retry/reminder engine | ✅ Complete | Celery (eager in dev) |
| 23 | Barge-in / talk-over handling | ✅ Complete | Transcript trimmed to heard words |

---

## 6. Technology Stack

**Backend**
- Django 5.0.6 + Django REST Framework 3.15.1 · `django-environ` · `django-cors-headers`
- FastAPI 0.115 + Uvicorn + `websockets` (self-hosted voice relay)
- OpenAI SDK 1.51 (brain, embeddings, script generation) · `retell-sdk` 4.16 · `twilio` 9.2 · `requests` (Telnyx TeXML)
- SimpleJWT (auth) · `cryptography` / Fernet (secret encryption) · `pypdf` + `python-docx` (KB parsing) · `beautifulsoup4` (HTML→text) · `pgvector` (prod vector store)
- `phonenumbers` · Google API client + `google-auth` (Sheets + Calendar) · Celery 5.4 + Redis
- SQLite (dev) / PostgreSQL (prod, `psycopg2-binary`) · Gunicorn

**Frontend**
- React 18.3 + TypeScript 5.6 + Vite 5.4 + Tailwind 3.4
- `@tanstack/react-query` 5.59 (data) · `axios` · `react-router-dom` 6.26 · `lucide-react` (icons)

---

## 7. Codebase Metrics

| Metric | Value |
|---|---|
| Backend application Python files | 83 |
| Backend application LOC (excl. venv/migrations) | ~8,500 |
| Frontend `src` TS/TSX files | 35 |
| Frontend LOC | ~5,100 |
| Data models | 21 (12 CRM + 9 tenancy) |
| Applied app migrations | 10 (8 CRM + 2 tenancy) |
| Frontend pages | 13 |
| Automated backend tests | 19 passing |
| Voice providers supported | 3 (Twilio, Telnyx, Retell) |
| Documentation files | 8 (architecture, runbook, 3 changelogs, 3 research/decision docs) |

---

## 8. Testing & Verification Status

**Verified without a live call:**
- ✅ `python manage.py test` → **19 tests pass** (test-mode bookings excluded from availability, double-book guard, script shaping/injection, tenant isolation, pipeline).
- ✅ **Relay protocol simulation** (mocked brain, no API key) — confirmed `setup` carries the provider; partial (`last:false`) prompts are buffered not dropped; final prompt processed; interrupt handled; `postcall.save_call` runs on close.
- ✅ `npm run build` → clean `tsc` + production bundle; repo-wide sweep confirms zero emojis and zero stray light-theme classes.
- ✅ Telnyx TeXML renders as well-formed XML (omits Twilio-only `interruptSensitivity`).
- ✅ Ed25519 webhook round-trip: valid accepted, tampered/wrong-timestamp rejected.
- ✅ `py_compile` on all changed Python files.

**Not yet run:**
- 🟡 One **real live Telnyx call** to confirm the (publicly undocumented) `setup`/`interrupt` field names.
- 🟡 Full `manage.py check` / live call in the target environment (workspace lacked the project venv/deps at doc time).

---

## 9. What Works Today vs. What Needs Credentials

**Works with zero external accounts** (fully local):
intake → dedupe → CRM → scoring → native-calendar booking → dashboard. You can curl the webhook to
simulate a post-call and watch a lead get scored and messaged (console email backend in dev).

**Needs credentials:**

| Capability | Requires |
|---|---|
| Real outbound **voice** | Retell account **or** Twilio/Telnyx number + OpenAI key + public HTTPS tunnel (ngrok) |
| **SMS** | Twilio + A2P registration |
| **Email** | SMTP (console backend in dev) |
| **RAG** | OpenAI embeddings key |
| **Google Sheets / Calendar** | Google service-account credentials |

---

## 10. Open Items & Next Steps

### Immediate (to declare production-live)
- [ ] Place **one live Telnyx test call** to confirm `setup.callSid` + `interrupt.utteranceUntilInterrupt` field names.
- [ ] Run `pip install -r backend/requirements.txt`, `manage.py migrate` (applies 0008), `manage.py check` in the target environment.
- [ ] Per-tenant Telnyx fields on `TenantConfig` + a Settings-UI toggle (currently global, with `getattr`-based per-tenant overrides already wired).

### Production hardening
- [ ] `DJANGO_DEBUG=False`, real `DJANGO_SECRET_KEY` + `FIELD_ENCRYPTION_KEY`, Postgres `DATABASE_URL`.
- [ ] Run **Celery worker + beat** (real reminder/retry timing) behind Redis.
- [ ] Serve via **gunicorn behind HTTPS**; keep webhook secrets/function tokens set.
- [ ] Multi-worker note: self-hosted voice session state is in-memory per uvicorn worker — use the shared **Redis** session store before scaling the relay horizontally.

### Business / compliance sign-off
- [ ] Confirm final **transfer number** + office hours; align the agent prompt's stated hours with the `SCHEDULING` config.
- [ ] **A2P registration** for the SMS number; TCPA consent copy + call-recording approval.
- [ ] **Do not** wire live MLS/IDX answers until an approved API exists.

### Roadmap ideas
- [ ] Postgres + `pgvector` vector store (Phase 3) to replace the in-Python cosine search for larger KBs.
- [ ] Per-tenant billing/invoicing on top of the existing usage metering.

---

## 11. Risks & Mitigations

| Risk | Mitigation in place |
|---|---|
| TCPA / compliance liability | Single code chokepoint, append-only consent audit, calling-window guard, STOP handling, agent guardrails |
| Double-booking | Conflict re-check inside `create_booking` (atomic + locked) |
| Agent hallucination | RAG-only factual answers; "call `lookup_info` before any factual claim"; no legal/price advice |
| Secret leakage | Fernet encryption at rest; prod boot guards refuse insecure defaults |
| SSRF via user KB URLs | `url_guard` blocks private/loopback/link-local/metadata addresses |
| Cross-tenant data exposure | Strict per-request tenant filtering; 403 on mismatch |
| Vendor lock-in / carrier outage | Three interchangeable voice providers behind one interface |
| Undocumented Telnyx protocol fields | Shared handler with Twilio (same protocol); pending one live-call confirmation |

---

## 12. Conclusion

The AI Calling System has moved well beyond its original single-client spec. It is now a
**multi-tenant, multi-provider, compliance-first AI calling platform** with a complete operational
pipeline, a self-service dashboard, encrypted secrets, usage-based quotas, and a curated RAG knowledge
base. The core is **feature-complete and internally verified**; the outstanding work is concentrated in
**live-environment validation and production deployment hardening** rather than new feature
development. The project is positioned for a controlled production pilot once the live Telnyx call is
confirmed and the deployment checklist in §10 is completed.

---

*Report generated 2026-07-08 from a full read of the codebase, architecture docs (`backend/BACKEND_ARCHITECTURE.md`), the runbook, and the build changelogs (`CHANGES_NOTE.md`, `CHANGES_2026-06-24.md`, `CHANGES_TODAY.md`).*
