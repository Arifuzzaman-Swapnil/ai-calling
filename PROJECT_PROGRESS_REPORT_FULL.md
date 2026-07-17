# AI Calling System — Full Project Progress Report

> **Historical snapshot (generated 2026-07-17, branch `swapnil/v1.2`, pre-integration).**
> Kept verbatim as the audit record, with four inline post-merge corrections (2026-07-18).
> The fork has since been reconciled in (`f9e95bd`) and the authoritative branch is
> `integrate/phase1b-merge` (`docs/adr/ADR-001-authoritative-branch.md`). In particular:
> Realtime speech-to-speech code *does* now exist in this repository (parked, unrouted:
> `voice/realtime.py`), and the fork's `CallAnalysis`/`tasks_analysis.py` design existed in
> the fork and is parked in-tree (`docs/repository/CALL_ANALYSIS_RECONCILIATION.md`).
> Counts (tests/routes/LOC/pages) are as of the report date — see the latest CI run for
> current numbers. Current subsystem status: `docs/ARCHITECTURE_CURRENT.md`.

**Repository:** `ai-calling` · **Branch:** `swapnil/v1.2` · **Report generated:** 2026-07-17
**Scope:** Complete in-depth audit of backend and frontend — every module, every function, every API endpoint.

---

## Executive summary

This is a **multi-tenant AI voice-calling CRM for real estate**. A lead arrives (web form, Google Sheet, CSV, manual entry); the system places an outbound phone call with an AI agent that qualifies the prospect, answers questions from a per-tenant knowledge base, checks live calendar availability, books a consultation, and sends a confirmation SMS — then writes a full decision trace, recording, transcript and quality score back to the CRM dashboard.

The architecture's defining decision: **the carrier owns the audio, the backend owns only text.** Twilio/Telnyx perform speech-to-text and text-to-speech at the edge; the Django backend receives text frames over a WebSocket relay, runs the LLM turn with a structured tool contract, and returns text. There is no in-process audio buffer, no self-hosted STT/TTS. This keeps latency low and the backend stateless with respect to media.

### Status at a glance

| Dimension | State |
|---|---|
| **Overall maturity** | Feature-complete through Phase 7; production-hardened; not yet deployed to production |
| **Test suite** | **171 tests, all passing** (verified by execution, ~91s) |
| **Backend** | Django 5.0.6 — ~12,100 LOC across 3 apps + voice relay; 16 migrations |
| **Frontend** | React 18 + Vite 5 + TypeScript — ~5,790 LOC; 12 pages, 15 shared components |
| **API surface** | **70 routes** across two REST surfaces (`api` 46, `tenants` 24) |
| **Telephony** | Twilio + Telnyx fully wired; Retell legacy path retained |
| **CI** | GitHub Actions — lint + full test suite on push/PR |
| **Development window** | 2026-07-08 → 2026-07-16, 18 commits, Phases 0–7 |

### What works end-to-end today

Lead intake with dedupe and consent capture · outbound dialing on two carriers · live AI conversation with barge-in · RAG-grounded answers from a per-tenant knowledge base · real-time availability + booking with double-book prevention · Google Calendar sync with Meet links · confirmation/reminder/recap SMS · call recording with checksum integrity · automated call-quality scoring · self-serve reschedule/cancel · in-browser agent sandbox · platform admin with audit trail · full tenant isolation (28 dedicated isolation tests).

### The honest gaps

- **Search router is a stub** — `crm/services/web_search.py` is a placeholder; property-search intent is recognized but not fulfilled.
- **No frontend tests** — zero test files under `frontend/src`; no lint script.
- **Test-discovery landmine** — CI labels `crm` and `tenants` but both contribute 0 tests; all 171 live in `api/tests/`. `tenants/test_views.py` is the sandbox view module, not tests, yet matches Django's `test*.py` discovery glob.
- **SQLite in dev** — Postgres config exists but the committed `db.sqlite3` is what runs locally.
- **`/api/voice/sample-twiml` is public and unsigned** — intentional (static TeXML) but worth noting.

---

## System architecture

### Stack

| Layer | Technology |
|---|---|
| Web framework | Django 5.0.6 + Django REST Framework |
| Auth | `rest_framework_simplejwt` (JWT access/refresh) |
| Voice relay | WebSocket server (`voice/relay_server.py`) |
| Reasoning | OpenAI chat-completions, default `gpt-4o-mini` |
| Telephony / STT / TTS | Twilio *or* Telnyx (carrier-side); Retell legacy |
| Jobs | Celery + Redis, with a built-in scheduler loop fallback |
| Datastore | SQLite (dev) / PostgreSQL (prod-ready) |
| Frontend | React 18, Vite 5, TypeScript 5.6, Tailwind 3.4, TanStack Query 5, Axios, React Router 6 |
| Calendar | Native scheduling engine + Google Calendar two-way sync |

### Component map

```mermaid
graph TB
    subgraph Client
        FE["React SPA<br/>12 pages"]
        PUB["Public: lead form<br/>+ manage appointment"]
    end

    subgraph Carrier["Carrier edge (Twilio / Telnyx)"]
        PSTN["PSTN dial + media"]
        STT["STT (Deepgram nova-3)"]
        TTS["TTS (neural voices)"]
    end

    subgraph Backend["Django backend"]
        TAPI["tenants API<br/>auth, settings, admin, sandbox"]
        AAPI["api<br/>leads, calls, webhooks, functions"]
        RELAY["voice/relay_server<br/>WebSocket text relay"]
        AGENT["voice/agent + tools<br/>LLM turn + tool contract"]
        SVC["crm/services<br/>scheduling, booking, telephony"]
        JOBS["Celery + scheduler loop"]
    end

    subgraph Data
        DB[("Postgres / SQLite")]
        RAG[("KnowledgeChunk<br/>embeddings")]
        MEDIA[("Recordings")]
    end

    subgraph External
        OAI["OpenAI"]
        GCAL["Google Calendar"]
        SHEETS["Google Sheets"]
    end

    FE -->|JWT REST| TAPI
    FE -->|JWT REST| AAPI
    PUB -->|token-gated| AAPI
    AAPI -->|dial| PSTN
    PSTN <-->|audio| STT
    PSTN <-->|audio| TTS
    STT -->|text frames| RELAY
    RELAY --> AGENT
    AGENT -->|LLM| OAI
    AGENT -->|tools| SVC
    AGENT -->|retrieve| RAG
    AGENT -->|text| RELAY
    RELAY -->|text| TTS
    SVC --> DB
    JOBS --> SVC
    SVC <--> GCAL
    JOBS <--> SHEETS
    PSTN -->|webhooks| AAPI
    AAPI --> MEDIA
```

### The live-call sequence

```mermaid
sequenceDiagram
    participant L as Lead
    participant C as Carrier
    participant R as Relay
    participant A as Agent (LLM)
    participant S as Services
    participant D as DB

    S->>C: trigger_outbound_call
    C->>L: dial
    L-->>C: answer
    C->>R: WebSocket connect (call metadata)
    R->>D: resolve tenant + lead + script
    R->>A: build system prompt (+RAG, +script, +direction)
    A-->>R: greeting text
    R-->>C: text → TTS → audio
    L-->>C: speech
    C->>R: transcript text frame
    R->>A: LLM turn
    A->>S: tool call (check_availability)
    S-->>A: slots
    A-->>R: "I have Tuesday at 2…"
    L-->>C: "yes"
    A->>S: hold_slot → confirm read-back → finalize
    S->>D: Appointment (select_for_update)
    S->>C: confirmation SMS
    C->>R: call ended
    R->>D: postcall.save_call → trace, transcript, disposition
    D->>S: evaluate_call → CallAnalysis score
```

### Repository layout

```
ai-calling/
├── backend/
│   ├── api/          REST surface: leads, calls, webhooks, LLM functions, calendar
│   ├── crm/          System of record: models, services, tasks, admin, commands
│   │   ├── services/ scheduling, booking, telephony, google_calendar, evaluator …
│   │   └── utils/    consent, validate, hours, dedupe, log_redaction
│   ├── tenants/      SaaS layer: auth, per-tenant config, KB, sandbox, platform admin
│   ├── voice/        Relay server, agent, tool contract, RAG, postcall, recording
│   ├── config/       settings, celery, urls, wsgi
│   └── knowledge/    Seed KB markdown
├── frontend/src/
│   ├── pages/        12 screens
│   ├── components/   15 shared components
│   ├── api/client.ts Typed API client
│   └── auth/         AuthContext + RequireAuth
└── docs/             FEATURE_MATRIX, MANUAL_TEST_GUIDE
```

---

## Table of contents

1. [Backend — Data Model, Multi-Tenancy & Configuration](#backend--data-model-multi-tenancy--configuration)
2. [Backend — REST API Layer](#backend--rest-api-layer)
3. [Backend — Tenants App: Auth, Settings, Admin & Sandbox API](#backend--tenants-app-auth-settings-admin--sandbox-api)
4. [Backend — Voice & AI Agent Subsystem](#backend--voice--ai-agent-subsystem)
5. [Backend — Services, Jobs & Integrations](#backend--services-jobs--integrations)
6. [Frontend — React Dashboard](#frontend--react-dashboard)
7. [Testing, CI & Project History](#testing-ci--project-history)

---

## Backend — Data Model, Multi-Tenancy & Configuration

The backend is a Django 5.0.6 project (`config`) with three first-party apps: **`tenants`** (SaaS accounts, per-tenant config, billing, audit), **`crm`** (the system of record — leads, calls, appointments, messages, calendar), and **`api`** (REST surface). A separate FastAPI relay (`voice/`) shares the same Django ORM and settings. No `db_table` is overridden anywhere, so every table name is Django's default `<app_label>_<modelname>`.

---

### 1. Data model

#### 1.1 Shared FK helpers and choice enums (`crm/models.py`)

Two module-level factories keep the ownership columns uniform:

| Helper | Ref | Emits |
|---|---|---|
| `_user_fk(related_name)` | `crm/models.py:16-21` | `FK(settings.AUTH_USER_MODEL, on_delete=CASCADE, null=True, blank=True, related_name=…, db_index=True)` — "Nullable for safe migration" |
| `_tenant_fk(related_name)` | `crm/models.py:24-29` | `FK("tenants.Tenant", on_delete=CASCADE, null=True, blank=True, related_name=…, db_index=True)` — "Nullable for safe migration; always set in code" |

`TextChoices` enums, all in `crm/models.py`:

| Enum | Ref | Values |
|---|---|---|
| `ServiceInterest` | `:34-43` | `buying`, `selling`, `rental`, `investor`, `mortgage`, `insurance`, `foreclosure`, `career`, `general` |
| `LeadStatus` | `:46-56` | `new`, `calling`, `contacted`, `booked`, `transferred`, `callback`, `no_answer`, `nurture`, `closed`, `dnc` |
| `UrgencyScore` | `:59-64` | `hot`, `warm`, `nurture`, `unqualified`, `unknown` |
| `Disposition` | `:67-79` | `booked_appointment`, `transferred_to_human`, `requested_callback`, `qualified_manual_followup`, `interested_not_ready`, `no_answer`, `voicemail`, `wrong_number`, `do_not_contact`, `spam` |
| `LeadSource` | `:81-88` | `website_form`, `crm`, `ad_campaign`, `manual`, `property_search`, `saved_search` |
| `EventType` | `:90-98` | `buyer_consultation`, `seller_valuation`, `rental_consultation`, `investor_consultation`, `mortgage_callback`, `foreclosure_callback`, `general_consultation` |
| `CallStatus` | `:101-108` | `registered`, `ongoing`, `ended`, `no_answer`, `failed`, `error` |
| `AppointmentStatus` | `:111-114` | `booked`, `cancelled`, `completed` |
| `SlotHoldStatus` | `:361-365` | `active`, `finalized`, `expired`, `cancelled` |

Note `Lead.lead_source` is a *validated choice column* but `crm/models.py` code paths write unvalidated values through it — `tenants/test_views.py:41` creates the sandbox lead with `lead_source="test"`, which is not in `LeadSource.choices` (accepted because Django only enforces choices at form/serializer validation, not at the DB).

---

#### 1.2 `crm` models

##### `Lead` — table `crm_lead` (`crm/models.py:119-212`)
The prospect to be called and qualified; every other CRM row hangs off it.

| Field | Type / constraints | Ref |
|---|---|---|
| `id` | `BigAutoField` PK (via `DEFAULT_AUTO_FIELD`) | — |
| `tenant` | FK→`tenants.Tenant`, `null`, `blank`, `CASCADE`, `related_name="leads"`, `db_index` (spelled out inline, not via `_tenant_fk`) | `:123-126` |
| `first_name` / `last_name` | `CharField(120, blank=True)` | `:129-130` |
| `phone` | `CharField(32, db_index=True)` — E.164 after normalize | `:131` |
| `email` | `EmailField(blank=True)` | `:132` |
| `phone_hash` | `CharField(64, db_index=True, blank=True)` — sha256 dedup key | `:135` |
| `service_interest` | `CharField(20, choices=ServiceInterest, default=GENERAL)` | `:138-140` |
| `message` | `TextField(blank=True)` | `:141` |
| `lead_source` | `CharField(20, choices=LeadSource, default=WEBSITE_FORM)` | `:142-144` |
| `source_page` | `URLField(blank=True)` | `:145` |
| `property_id` | `CharField(120, blank=True)` | `:146` |
| `listing_url` | `URLField(blank=True)` | `:147` |
| `utm_source` / `utm_campaign` | `CharField(120, blank=True)` | `:148-149` |
| `target_locations` | `CharField(255, blank=True)` | `:152` |
| `property_type` | `CharField(120, blank=True)` | `:153` |
| `budget_min` / `budget_max` | `PositiveIntegerField(null=True, blank=True)` | `:154-155` |
| `timeline` | `CharField(120, blank=True)` | `:156` |
| `financing_status` | `CharField(120, blank=True)` | `:157` |
| `voice_consent` / `sms_consent` / `email_consent` | `BooleanField(default=False)` — TCPA §17 | `:160-162` |
| `is_dnc` | `BooleanField(default=False, verbose_name="Do not contact")` | `:163` |
| `status` | `CharField(16, choices=LeadStatus, default=NEW, db_index=True)` | `:166-168` |
| `urgency_score` | `CharField(12, choices=UrgencyScore, default=UNKNOWN)` | `:169-171` |
| `disposition` | `CharField(32, choices=Disposition, blank=True)` | `:172-174` |
| `next_action` | `CharField(120, blank=True)` | `:175` |
| `callback_datetime` | `DateTimeField(null=True, blank=True)` | `:176` |
| `timezone` | `CharField(64, blank=True)` | `:177` |
| `call_script` | `JSONField(default=dict, blank=True)` — `{opening, goals[], questions[], objections[{trigger,response}], talking_points[]}`, snapshotted onto `CallLog.script` at dial time | `:182` |
| `call_script_updated_at` | `DateTimeField(null=True, blank=True)` | `:183` |
| `call_attempts` | `PositiveSmallIntegerField(default=0)` | `:186` |
| `next_retry_at` | `DateTimeField(null=True, blank=True, db_index=True)` — no-answer re-dial cursor, max 2 retries | `:188` |
| `is_archived` | `BooleanField(default=False, db_index=True)` — soft delete | `:193` |
| `archived_at` | `DateTimeField(null=True, blank=True)` | `:194` |
| `created_at` / `updated_at` | `auto_now_add` / `auto_now` | `:195-196` |

- **Meta** (`:198-199`): `ordering = ["-created_at"]`. No constraints — **no uniqueness on `phone` or `(tenant, phone)`**; dedup is procedural (`crm/utils/dedupe.find_recent_duplicate`, used at `api/views.py:160`).
- `__str__` (`:201-203`): `"{full name or '(no name)'} <phone> [Service display]"`.
- `save()` (`:205-208`): if `phone` is set and `phone_hash` is empty, computes `sha256(phone).hexdigest()`, then delegates to `super().save()`. **It never recomputes on phone change** — a stale hash persists unless the caller blanks `phone_hash` first (exactly what `api/tests/test_isolation.py:385` does: `self.lead.phone_hash = ""  # force re-hash`).
- `full_name` property (`:210-212`): `f"{first_name} {last_name}".strip()`.
- **Purpose**: soft delete (`is_archived`) removes the lead from lists/retries/campaigns while preserving Consent/DNC/audit history; hard removal is a separate typed-confirmation purge that writes a `SuppressedNumber` first (`api.views.lead_purge`, `api/views.py:1055-1073`).

##### `Consent` — table `crm_consent` (`crm/models.py:217-241`)
Append-only TCPA audit trail. Nested enums `Channel` (`voice`/`sms`/`email`, `:220-223`) and `Action` (`granted`/`revoked`, `:225-227`).

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("consents")` | `:229` |
| `lead` | FK→`Lead`, `CASCADE`, `related_name="consents"` | `:230` |
| `channel` | `CharField(8, choices=Channel)` | `:231` |
| `action` | `CharField(8, choices=Action)` | `:232` |
| `source` | `CharField(120, blank=True)` — form, sms-stop, call, manual | `:233` |
| `note` | `CharField(255, blank=True)` | `:234` |
| `created_at` | `auto_now_add` | `:235` |

Meta `ordering = ["-created_at"]` (`:237-238`). `__str__` → `"{lead_id} {channel} {action} @ YYYY-MM-DD"` (`:240-241`). Rows cascade-delete with the Lead — which is precisely why `SuppressedNumber` exists.

##### `SuppressedNumber` — table `crm_suppressednumber` (`crm/models.py:244-275`)
A number that must never be contacted again, **independent of any Lead row**.

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("suppressed_numbers")` | `:252` |
| `phone_hash` | `CharField(64, db_index=True)` — same sha256 scheme as `Lead.phone_hash`; **the raw number is deliberately not stored** | `:253` |
| `reason` | `CharField(200, blank=True)` | `:254` |
| `created_at` | `auto_now_add` | `:255` |

- **Meta** (`:257-262`): `ordering = ["-created_at"]`; `UniqueConstraint(fields=["tenant","phone_hash"], name="uniq_suppressed_number_per_tenant")`.
- `is_suppressed(phone, tenant=None)` **classmethod** (`:267-275`): returns `False` on empty phone; hashes the raw phone, filters by `phone_hash`, narrows by `tenant` when given, returns `.exists()`. Because `tenant=None` skips the filter, a bare call checks **globally across all tenants**.
- **Purpose**: purging a DNC lead cascades away the Lead and its Consents; this row survives, so re-importing the same number via CSV/sheet/web form can never resurrect it as callable. `api/tests/test_isolation.py:396-429` proves the re-imported lead is born `is_dnc=True` with all consents stripped and is never dialed.

##### `CallLog` — table `crm_calllog` (`crm/models.py:280-317`)
One inbound/outbound call attempt plus its post-call result.

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("calls")` | `:283` |
| `lead` | FK→`Lead`, `CASCADE`, `related_name="calls"` | `:284` |
| `retell_call_id` | `CharField(120, blank=True, db_index=True)` — `"provider:call_sid"`; doubles as the trace id | `:285` |
| `provider` | `CharField(16, blank=True)` — twilio/telnyx/retell | `:286` |
| `call_type` | `CharField(40, default="qualify")` | `:287` |
| `status` | `CharField(40, choices=CallStatus, blank=True)` | `:289` |
| `disposition` | `CharField(32, choices=Disposition, blank=True)` | `:290` |
| `transcript` / `summary` | `TextField(blank=True)` | `:292-293` |
| `recording_url` | `URLField(blank=True)` — legacy Retell hot-link | `:294` |
| `recording_file` | `FileField(upload_to="recordings/%Y/%m/", blank=True)` | `:295` |
| `recording_status` | `CharField(20, blank=True)` — pending/ready/failed/expired | `:296` |
| `recording_sha256` | `CharField(64, blank=True)` — integrity checksum | `:297` |
| `trace` | `JSONField(default=dict, blank=True)` — tool events (name/status/code/latency), LLM metadata (model, turns, latency, interruptions), scheduling-preference snapshot, end reason; written once by `voice/postcall.save_call` | `:302` |
| `prompt_version` | `CharField(20, blank=True)` — sha256 prefix of the live prompt | `:303` |
| `direction` | `CharField(8, blank=True)` — inbound/outbound | `:304` |
| `collected_fields` | `JSONField(default=dict, blank=True)` — raw structured extraction | `:305` |
| `script` | `JSONField(default=dict, blank=True)` — pre-call script snapshot | `:306` |
| `sentiment` | `CharField(40, blank=True)` | `:307` |
| `duration_seconds` | `PositiveIntegerField(null=True, blank=True)` | `:309` |
| `created_at` / `ended_at` | `auto_now_add` / `DateTimeField(null=True, blank=True)` | `:310-311` |

Meta `ordering = ["-created_at"]` (`:313-314`). `__str__` → `"Call {retell_call_id or pk} ({status})"` (`:316-317`). **Purpose**: `trace` exists so support can diagnose a bad call without raw server logs; `prompt_version` ties an outcome to the exact prompt that produced it.

##### `Appointment` — table `crm_appointment` (`crm/models.py:322-358`)

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("appointments")` | `:325` |
| `lead` | FK→`Lead`, `CASCADE`, `related_name="appointments"` | `:326` |
| `event_type` | `CharField(40, choices=EventType, default=GENERAL)` | `:327-329` |
| `calcom_booking_id` | `CharField(120, blank=True, db_index=True)` — legacy/unused with the native calendar | `:331` |
| `start_time` | `DateTimeField(null=True, blank=True)` — UTC | `:332` |
| `timezone` | `CharField(64, blank=True)` | `:333` |
| `notes` | `TextField(blank=True)` | `:334` |
| `status` | `CharField(40, choices=AppointmentStatus, default=BOOKED)` | `:335-337` |
| `is_test` | `BooleanField(default=False)` — sandbox booking; **excluded from availability** so it never blocks a real caller | `:340` |
| `google_event_id` | `CharField(255, blank=True)` | `:343` |
| `meet_link` | `URLField(blank=True)` | `:344` |
| `reschedule_token` | `UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)` | `:346` |
| `created_at` | `auto_now_add` | `:347` |

- Meta (`:349-350`): `ordering = ["-start_time"]`.
- `manage_url` property (`:355-358`): `f"{settings.FRONTEND_BASE_URL}/manage/{self.reschedule_token}"` — the public self-serve reschedule/cancel link.
- **No `end_time` column** — duration is derived from `event_type` (`crm/services/scheduling.py`; confirmed in `api/tests/test_isolation.py:268`).

##### `SlotHold` — table `crm_slothold` (`crm/models.py:368-395`)
A temporary hold between the caller picking a time and confirming the read-back (P1.3 confirmation gate).

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("slot_holds")` | `:378` |
| `lead` | FK→`Lead`, `CASCADE`, `related_name="slot_holds"` | `:379` |
| `event_type` | `CharField(40, choices=EventType)` — no default | `:380` |
| `start_time` | `DateTimeField()` — UTC, same convention as `Appointment.start_time` | `:381` |
| `timezone` | `CharField(64)` — business tz the slot was computed in | `:382` |
| `idempotency_key` | `CharField(140, unique=True, db_index=True)` | `:383` |
| `status` | `CharField(20, choices=SlotHoldStatus, default=ACTIVE)` | `:384-385` |
| `expires_at` | `DateTimeField()` | `:386` |
| `appointment` | FK→`Appointment`, `null`, `blank`, **`SET_NULL`**, `related_name="slot_hold"` | `:387-388` |
| `created_at` | `auto_now_add` | `:389` |

Meta `ordering = ["-created_at"]` (`:391-392`). **Purpose** (`:368-377`): no appointment is created without a hold being finalized first — it's what makes "I do not want Monday" and a heard-and-confirmed read-back binding on the AI rather than just prompt text. Two overlapping calls *can* hold the same slot; the real conflict guard is `create_booking`'s `select_for_update` re-check inside `finalize_appointment` — the hold is an early cheap rejection, **not the source of truth**.

##### `CallAnalysis` — table `crm_callanalysis` (`crm/models.py:398-419`)
Automated call-quality evaluation, one row per evaluated call.

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("call_analyses")` | `:405` |
| `call_log` | **`OneToOneField`**→`CallLog`, `CASCADE`, `related_name="analysis"` | `:406` |
| `rules` | `JSONField(default=dict, blank=True)` — `{rule_name: {"passed": bool, "evidence": str, "weight": int}}` | `:408` |
| `score` | `PositiveSmallIntegerField(default=0)` — 0-100 weighted pass ratio | `:409` |
| `flags` | `JSONField(default=list, blank=True)` — failed rule names, for filtering | `:410` |
| `llm` | `JSONField(default=dict, blank=True)` — optional secondary layer | `:411` |
| `created_at` | `auto_now_add` | `:412` |

Meta (`:414-416`): `ordering = ["-created_at"]`, `verbose_name_plural = "call analyses"`. **Purpose**: deterministic rules computed from transcript + `CallLog.trace`, each failure naming its evidence (no unsupported "hallucination" guesses); the LLM layer is skipped cleanly when no OpenAI key is configured (`crm/services/call_evaluator.py`).

##### `Message` — table `crm_message` (`crm/models.py:424-459`)
Nested enums `Channel` (`sms`/`email`, `:427-429`) and `Kind` (`:431-440`): `confirmation`, `call_followup`, `reminder_24h`, `reminder_2h`, `reminder_30m`, `no_answer`, `post_call`, `callback_confirm`, `manual`.

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("messages")` | `:442` |
| `lead` | FK→`Lead`, `CASCADE`, `related_name="messages"` | `:443` |
| `appointment` | FK→`Appointment`, **`SET_NULL`**, `null`, `blank`, `related_name="messages"` | `:444-446` |
| `channel` | `CharField(8, choices=Channel, default=SMS)` | `:447` |
| `kind` | `CharField(20, choices=Kind)` | `:448` |
| `destination` | `CharField(255, blank=True)` | `:449` |
| `body` | `TextField(blank=True)` | `:450` |
| `provider_sid` | `CharField(120, blank=True)` — Twilio SID | `:451` |
| `status` | `CharField(40, default="queued")` — queued/sent/failed | `:452` |
| `created_at` | `auto_now_add` | `:453` |

Meta `ordering = ["-created_at"]` (`:455-456`). `__str__` → `"{Kind display} → {destination} ({status})"` (`:458-459`). Rows double as the **send-idempotency ledger** for reminders.

##### `SheetSource` — table `crm_sheetsource` (`crm/models.py:464-500`)
A connected Google Sheet that feeds leads; polled ~every 5 min.

| Field | Type | Ref |
|---|---|---|
| `tenant` | `_tenant_fk("sheet_sources")` | `:469` |
| `name` | `CharField(120)` | `:470` |
| `spreadsheet_id` | `CharField(200, help_text="The long id in the sheet URL.")` | `:471` |
| `worksheet` | `CharField(120, default="Sheet1")` | `:472` |
| `service_account_json` | **`EncryptedTextField(blank=True, default="")`** | `:473-476` |
| `column_map` | `JSONField(default=dict, blank=True)` — `{"name":…,"phone":…,"email":…,"service":…,"message":…}`; blank = auto-detect by header | `:477-482` |
| `header_row` | `PositiveSmallIntegerField(default=1)` | `:483` |
| `default_service_interest` | `CharField(20, choices=ServiceInterest, default=GENERAL)` | `:484-486` |
| `auto_call` | `BooleanField(default=True)` | `:487` |
| `voice_consent` | `BooleanField(default=True)` | `:488-490` |
| `enabled` | `BooleanField(default=True)` | `:491` |
| `last_row` | `PositiveIntegerField(default=0)` — import cursor | `:492` |
| `last_synced` | `DateTimeField(null=True, blank=True)` | `:493` |
| `created_at` | `auto_now_add` | `:494` |

Meta `ordering = ["-created_at"]` (`:496-497`). The write path (`tenants/sheets_views.py:55-65`) validates the JSON has `"type": "service_account"` and a `client_email`, then returns that email so the user knows who to share the sheet with; `get_has_credentials` (`tenants/sheets_views.py:31-32`) exposes only a boolean — the secret is never echoed.

##### `SiteSetting` — table `crm_sitesetting` (`crm/models.py:505-522`)
Singleton dashboard settings: `kb_website_url` (`URLField(blank=True)`, `:507`), `kb_last_ingested` (`:510`), `updated_at` (`auto_now`, `:511`). Meta `verbose_name = "Site setting"` (`:514`). `load()` classmethod (`:519-522`) does `get_or_create(pk=1)`.
**Finding: this model is dead code.** A repo-wide grep for `SiteSetting` returns hits only in `crm/models.py:505` and `crm/migrations/0005_…py:17` — it is not registered in `crm/admin.py`, not imported by any view, and its two fields were superseded by `TenantConfig.kb_website_url` / `TenantConfig.kb_last_ingested` (`tenants/models.py:105-106`), which is what `tenants/kb_views.py:33-37` actually reads.

##### `KnowledgeChunk` — table `crm_knowledgechunk` (`crm/models.py:525-538`)
`tenant` = `_tenant_fk("knowledge_chunks")` (`:527`); `source` `CharField(255)` (file name or website URL, `:528`); `title` `CharField(255, blank=True)` (`:529`); `text` `TextField()` (`:530`); `embedding` `JSONField(default=list)` — `list[float]` (`:531`); `created_at` (`:532`). Meta `ordering = ["source", "id"]` (`:534-535`). Built by `ingest_knowledge`; searched by `voice/rag.py` with the tenant filter — **isolation here comes from the query's tenant filter, not from vector similarity** (`api/tests/test_isolation.py:216-225`).

##### `Task` — table `crm_task` (`crm/models.py:543-565`)
Per-user calendar to-do. `tenant` `_tenant_fk("tasks")` (`:549`); `user` `_user_fk("calendar_tasks")` (`:550`); `title` `CharField(255)` (`:551`); `notes` `TextField(blank=True)` (`:552`); `start` `DateTimeField(null=True, blank=True, db_index=True)` (`:553`); `end` (`:554`); `all_day` `BooleanField(False)` (`:555`); `is_done` `BooleanField(False)` (`:556`); `color` `CharField(20, blank=True)` (`:557`); `created_at`/`updated_at` (`:558-559`). Meta `ordering = ["-start", "-created_at"]` (`:561-562`). **Reminders only — does NOT block the AI's booking availability** (unlike `TimeOff`); `start`/`end` are optional so an undated backlog task is allowed.

##### `TimeOff` — table `crm_timeoff` (`crm/models.py:570-592`)
`tenant` `_tenant_fk("timeoffs")` (`:578`); `user` `_user_fk("time_offs")` (`:579`); `reason` `CharField(255, blank=True)` (`:580`); `start` `DateTimeField(db_index=True)` **required** (`:581`); `end` `DateTimeField()` **required** (`:582`); `all_day` `BooleanField(default=True)` (`:583`); `created_at` (`:584`). Meta (`:586-589`): `ordering = ["-start"]`, `verbose_name`/`verbose_name_plural` both `"Time off"`. **BLOCKS scheduling** — `crm/services/scheduling.py` won't offer/book overlapping slots. All-day convention: `start` = local midnight of the first day, `end` = local midnight after the last day (exclusive).

##### `GoogleAccount` — table `crm_googleaccount` (`crm/models.py:597-619`)
`tenant` `_tenant_fk("google_accounts")` (`:603`); `user` **`OneToOneField`**→`AUTH_USER_MODEL`, `CASCADE`, `related_name="google_account"`, `null`, `blank` (`:604-607`); `email` `EmailField(blank=True)` (`:608`); **`access_token`** and **`refresh_token`** `EncryptedTextField(blank=True, default="")` (`:609-610`); `token_expiry` (`:611`); `scopes` `TextField(blank=True)` (`:612`); `sync_enabled` `BooleanField(True)` (`:613`); `last_synced` (`:614`); `last_error` `CharField(255, blank=True)` (`:615`); `connected_at` `auto_now_add` (`:616`). **No Meta.** Populated by the OAuth callback; drives the sync job.

##### `GoogleCalendarEvent` — table `crm_googlecalendarevent` (`crm/models.py:622-644`)
Read-only cache of imported events. `tenant` `_tenant_fk("google_events")` (`:624`); `user` `_user_fk("google_events")` (`:625`); `google_event_id` `CharField(255, db_index=True)` (`:626`); `calendar_id` `CharField(255, blank=True)` (`:627`); `summary` `CharField(500, blank=True)` (`:628`); `location` `CharField(500, blank=True)` (`:629`); `html_link` `URLField(blank=True)` (`:630`); `start` `DateTimeField(null, blank, db_index=True)` (`:631`); `end` (`:632`); `all_day` (`:633`); `status` `CharField(40, blank=True)` — confirmed/tentative/cancelled (`:634`); `synced_at` `auto_now` (`:635`). Meta (`:637-641`): `ordering = ["start"]`, `UniqueConstraint(fields=["user","google_event_id"], name="uniq_user_google_event")` — note the uniqueness key is **user-scoped, not tenant-scoped**.

---

#### 1.3 `tenants` models (`tenants/models.py`)

##### `Tenant` — table `tenants_tenant` (`:16-37`)
Nested `Status` (`trial`/`active`/`suspended`, `:19-22`). `owner` **`OneToOneField`**→`AUTH_USER_MODEL`, `CASCADE`, `related_name="owned_tenant"` (`:24-26`) — one user owns at most one tenant, enforced at the DB. `name` `CharField(160)` (`:27`); `slug` `SlugField(80, unique=True)` (`:28`) — the public routing key; `status` `CharField(12, choices=Status, default=TRIAL)` (`:29`); `created_at` (`:30`). No Meta. `is_active` property (`:35-37`): `status != SUSPENDED` (so **trial counts as active**).

##### `TenantMembership` — table `tenants_tenantmembership` (`:40-57`)
Nested `Role` (`owner`/`admin`/`member`, `:43-46`). `tenant` FK `CASCADE` `related_name="memberships"` (`:48`); `user` FK `CASCADE` `related_name="memberships"` (`:49`); `role` `CharField(10, choices=Role, default=OWNER)` (`:50`); `created_at` (`:51`). **Meta** (`:53-54`): `unique_together = ("tenant","user")`. One user → one tenant for now; the table exists to enable team/RBAC later.

##### `TenantConfig` — table `tenants_tenantconfig` (`:60-124`)
Per-tenant agent + voice + telephony + scheduling + KB config; replaces the global `settings.*` dicts. `tenant` **`OneToOneField`** `CASCADE` `related_name="config"` (`:63`).

| Group | Fields | Ref |
|---|---|---|
| Agent | `agent_name` `CharField(120, default="Hailey")`; `business_name` `CharField(160, blank)`; `agent_prompt` `TextField(blank)`; `welcome_greeting` `CharField(500, blank)`; `recording_disclosure` `CharField(300, blank)` | `:66-73` |
| Voice | `tts_voice` `CharField(80, default="en-US-Journey-O")` (Twilio ids); `telnyx_tts_voice` `CharField(80, blank, default="Telnyx.NaturalHD.astra")` | `:76-78` |
| Telephony | **`twilio_account_sid`**, **`twilio_auth_token`** `EncryptedTextField(blank, default="")`; `twilio_from_number` `CharField(32, blank)`; `transfer_number` `CharField(32, blank)` | `:81-84` |
| Scheduling | `timezone` `CharField(64, default="America/New_York")`; `open_hour`/`close_hour` `PositiveSmallIntegerField(null, blank)`; `workdays` `JSONField(default=list)` (Mon=0…Sun=6; empty = settings default Mon-Fri); `min_lead_days`, `max_booking_window_days` (None → 90), `slot_step_minutes`, `buffer_minutes` `PositiveSmallIntegerField(null, blank)`; `event_durations` `JSONField(default=dict)`; `holidays` `JSONField(default=list)` (`["YYYY-MM-DD", …]`) | `:87-102` |
| KB | `kb_website_url` `URLField(blank)`; `kb_last_ingested` `DateTimeField(null, blank)` | `:105-106` |
| Google | `google_client_id` `CharField(255, blank)`; **`google_client_secret`** `EncryptedTextField(blank, default="")` | `:110-111` |
| — | `updated_at` `auto_now` | `:113` |

`recording_disclosure` is spoken **before** the greeting on every call — `voice/tenancy.py:74-92` prepends it, adds a trailing period if missing, and the docstring is explicit: *"disclosure that comes after pleasantries isn't disclosure."*
Properties: `twilio_configured` (`:118-120`) = all three of sid/token/from_number truthy; `google_configured` (`:122-124`) = client_id **and** client_secret.
Every nullable scheduling field means "fall back to `settings.SCHEDULING`" rather than "zero".

##### `KnowledgeSource` — table `tenants_knowledgesource` (`:127-146`)
Nested `Kind`: `website`/`pdf`/`docx`/`markdown` (`:130-134`). `tenant` FK `CASCADE` `related_name="kb_sources"` (`:136`) — **non-nullable**, unlike the crm-side FKs; `kind` `CharField(10, choices=Kind)` (`:137`); `url` `URLField(blank)` (`:138`); `file` `FileField(upload_to="kb/", blank, null)` (`:139`); `title` `CharField(255, blank)` (`:140`); `chunks` `PositiveIntegerField(0)` (`:141`); `status` `CharField(40, default="pending")` — pending/ingested/error (`:142`); `created_at` (`:143`). Uploads are magic-byte validated and size-capped, and website URLs pass `voice.url_guard.is_safe_public_url` (SSRF guard) before a row is created (`tenants/kb_views.py:50-72`).

##### `TenantPhoneNumber` — table `tenants_tenantphonenumber` (`:149-155`)
`tenant` FK `CASCADE` `related_name="phone_numbers"` (`:151`); `e164` `CharField(32, unique=True, db_index=True)` (`:152`). **Purpose**: the inbound-routing lookup table — a globally unique number → exactly one tenant.

##### `PLAN_LIMITS` (`:159-163`)
Module constant, not a model: `free` = 60 min / 50 SMS; `starter` = 1000 / 2000; `pro` = 10000 / 20000. `None` = unlimited.

##### `Subscription` — table `tenants_subscription` (`:166-201`)
Nested `Plan` (`free`/`starter`/`pro`, `:169-172`) and `Status` (`trialing`/`active`/`past_due`/`canceled`, `:174-178`). `tenant` **`OneToOneField`** `CASCADE` `related_name="subscription"` (`:180`); `plan` (default FREE, `:181`); `status` (default TRIALING, `:182`); `monthly_call_minutes` `PositiveIntegerField(null=True, blank=True, default=60)` (`:184`); `monthly_sms` `PositiveIntegerField(null=True, blank=True, default=50)` (`:185`) — **null = unlimited**; `current_period_start`/`current_period_end` (`:186-187`); `stripe_customer_id`/`stripe_subscription_id` `CharField(80, blank)` (kept for when Stripe is wired, `:189-190`); `created_at`/`updated_at`.
`apply_plan(plan)` (`:197-201`): looks up `PLAN_LIMITS`, **defaulting to `free` for an unknown plan**, then sets `plan`, `monthly_call_minutes`, `monthly_sms`. It does **not** save — the caller must.

##### `UsageRecord` — table `tenants_usagerecord` (`:204-227`)
Nested `Kind`: `call`, `call_minutes`, `sms`, `email`, `llm_tokens`, `embedding_tokens` (`:207-213`). `tenant` FK `CASCADE` `related_name="usage"` (`:215`) — non-nullable; `kind` `CharField(20, choices=Kind)` (`:216`); `quantity` `FloatField(default=0)` (`:217`); `call_log` FK→`crm.CallLog`, **`SET_NULL`**, `null`, `blank`, `related_name="usage"` (`:218-220`) — so purging a call keeps the billing row; `created_at` (`:221`). **Meta** (`:223-224`): `indexes = [Index(fields=["tenant","kind","created_at"])]` (named `tenants_usa_tenant__1d7b0b_idx` in migration `0002`) — exactly the shape `usage.month_total`'s aggregate query needs (`tenants/usage.py:38-42`).

##### `AuditLog` — table `tenants_auditlog` (`:230-249`)
`tenant` FK **`SET_NULL`**, `null`, `blank`, `related_name="audit_logs"` (`:232-234`); `actor` FK→`AUTH_USER_MODEL` **`SET_NULL`**, `null`, `blank`, **no related_name** (`:235-237`); `action` `CharField(60, db_index=True)` (`:238`); `target_type` `CharField(40, blank)` (`:239`); `target_id` `CharField(40, blank)` (`:240`) — a string, so it survives the target's deletion; `ip` `GenericIPAddressField(null, blank)` (`:241`); `metadata` `JSONField(default=dict, blank=True)` (`:242`); `created_at` `auto_now_add, db_index=True` (`:243`). Meta `ordering = ["-created_at"]` (`:245-246`). Both FKs are `SET_NULL` **by design**: deleting a tenant or user must not erase the audit trail. Enforced append-only in the admin (`tenants/admin.py:102-106`: `has_add_permission=False`, `has_change_permission=False`).

##### `PlatformSetting` — table `tenants_platformsetting` (`:252-265`)
Singleton, **global not per-tenant**: **`openai_api_key`** `EncryptedTextField(blank, default="")` (`:254`); `openai_model` `CharField(60, default="gpt-4o-mini")` (`:255`); `embed_model` `CharField(60, default="text-embedding-3-small")` (`:256`); `updated_at` (`:257`). `load()` classmethod (`:262-265`): `get_or_create(pk=1)`. The OpenAI key is deliberately platform-level (one key, billed to the platform) with an env fallback — `voice/tenancy.py:44-48`.

##### `VoiceSample` — table `tenants_voicesample` (`:268-290`)
Nested `Provider` (`twilio`/`telnyx`, `:274-276`). `provider` `CharField(16, choices=Provider)` (`:278`); `voice_id` `CharField(80)` (`:279`); `audio_file` `FileField(upload_to="voice_samples/", blank=True)` (`:280`); `sample_text` `TextField(blank=True)` (`:281`); `generated_at` `auto_now` (`:282`). **Meta** (`:284-287`): `UniqueConstraint(fields=["provider","voice_id"], name="uniq_voice_sample")`. Global, not per-tenant. **Purpose**: generated once by `python manage.py generate_voice_samples`, which places a **real** Twilio/Telnyx call and records it, so the Settings preview is byte-identical to what callers hear rather than an approximation from an unrelated TTS engine. Streamed by `tenants/config_views.py:70-80` as `audio/mpeg`.

---

### 2. ER overview

```mermaid
erDiagram
    User ||--o| Tenant : "owns (owned_tenant)"
    User ||--o{ TenantMembership : memberships
    User ||--o| GoogleAccount : google_account
    User ||--o{ Task : calendar_tasks
    User ||--o{ TimeOff : time_offs
    User ||--o{ GoogleCalendarEvent : google_events
    User ||--o{ AuditLog : "actor (SET_NULL)"

    Tenant ||--o{ TenantMembership : memberships
    Tenant ||--|| TenantConfig : config
    Tenant ||--o| Subscription : subscription
    Tenant ||--o{ TenantPhoneNumber : phone_numbers
    Tenant ||--o{ KnowledgeSource : kb_sources
    Tenant ||--o{ UsageRecord : usage
    Tenant ||--o{ AuditLog : "audit_logs (SET_NULL)"
    Tenant ||--o{ Lead : leads
    Tenant ||--o{ CallLog : calls
    Tenant ||--o{ Appointment : appointments
    Tenant ||--o{ Message : messages
    Tenant ||--o{ Consent : consents
    Tenant ||--o{ SuppressedNumber : suppressed_numbers
    Tenant ||--o{ SlotHold : slot_holds
    Tenant ||--o{ CallAnalysis : call_analyses
    Tenant ||--o{ SheetSource : sheet_sources
    Tenant ||--o{ KnowledgeChunk : knowledge_chunks
    Tenant ||--o{ Task : tasks
    Tenant ||--o{ TimeOff : timeoffs
    Tenant ||--o{ GoogleAccount : google_accounts
    Tenant ||--o{ GoogleCalendarEvent : google_events

    Lead ||--o{ CallLog : calls
    Lead ||--o{ Appointment : appointments
    Lead ||--o{ Message : messages
    Lead ||--o{ Consent : consents
    Lead ||--o{ SlotHold : slot_holds

    Appointment ||--o{ Message : "messages (SET_NULL)"
    Appointment ||--o{ SlotHold : "slot_hold (SET_NULL)"
    CallLog ||--o| CallAnalysis : "analysis (O2O)"
    CallLog ||--o{ UsageRecord : "usage (SET_NULL)"

    PlatformSetting {
        text openai_api_key "encrypted; singleton pk=1"
    }
    VoiceSample {
        string provider_voice_id "uniq_voice_sample; global"
    }
    SiteSetting {
        string kb_website_url "DEAD CODE - superseded by TenantConfig"
    }
    SuppressedNumber {
        string phone_hash "survives Lead purge"
    }
```

Every `Tenant → *` edge above is `on_delete=CASCADE` except `AuditLog` (`SET_NULL`). Every crm-side tenant FK is **nullable** (`crm/models.py:24-29`); the `tenants`-side ones (`KnowledgeSource`, `UsageRecord`, `Subscription`, …) are not.

---

### 3. Multi-tenancy

#### 3.1 Shape
A `Tenant` is one customer/business with its own agent config, KB, Twilio creds, Google Sheet, and isolated CRM data (`tenants/models.py:1-7, 16-17`). Signup (`tenants/serializers.py:31-59`) is a single `@transaction.atomic` that creates `User` (username = email) → `Tenant` (slug via `_unique_slug`, which loops `base-2`, `base-3`… until free, `:12-18`) → `TenantMembership(role=OWNER)` → `TenantConfig` seeded from `knowledge/agent_prompt_realestate.md` with `"Jahid Khan"` regex-replaced by the business name (`:46-51`) → `Subscription(FREE, TRIALING)` with `PLAN_LIMITS["free"]`.

#### 3.2 `EncryptedTextField` (`tenants/fields.py`)
Application-level encryption for secrets at rest — a `TextField` subclass storing **Fernet** ciphertext.

- **Scheme**: `cryptography.fernet.Fernet` (AES-128-CBC + HMAC-SHA256, with a random IV and an embedded timestamp), imported lazily inside `_fernet()` (`:14`).
- **Key source**: `settings.FIELD_ENCRYPTION_KEY` (`:16`), which comes from the `FIELD_ENCRYPTION_KEY` env var (`config/settings.py:38-40`). Raises `RuntimeError("FIELD_ENCRYPTION_KEY is not configured")` if empty (`:17-18`). Accepts `str` or `bytes` (`:19`). The docstring is explicit: *"keep OUT of the database; rotate carefully."*
- **Caching**: `@lru_cache(maxsize=1)` on `_fernet()` (`:12`) — the Fernet instance is built once per process, so **a key rotation requires a process restart**, and there is no multi-key `MultiFernet` rotation path.
- **Write** — `get_prep_value` (`:27-30`): `None`/`""` pass through unchanged; otherwise `encrypt(str(value).encode()).decode()`.
- **Read** — `from_db_value` (`:32-39`): `None`/`""` pass through; otherwise decrypt, and **on any exception return the raw stored value** — "Tolerate plaintext/legacy values rather than crashing reads." This is what let `SheetSource.service_account_json` flip from plain `TextField` to encrypted in migration `0005` with no data migration.
- **Consequence worth knowing**: Fernet output is non-deterministic (fresh IV per write), so these columns **cannot be filtered/`__exact`-matched in SQL** — code always loads the row and compares in Python. It also means each `.save()` rewrites a different ciphertext for identical plaintext.
- **Encrypted columns**: `TenantConfig.twilio_account_sid`, `TenantConfig.twilio_auth_token`, `TenantConfig.google_client_secret`, `PlatformSetting.openai_api_key`, `crm.SheetSource.service_account_json`, `crm.GoogleAccount.access_token`, `crm.GoogleAccount.refresh_token`.
- **Defense in depth at the edges**: secrets are write-only over the API — `config_views._mask()` (`tenants/config_views.py:85-88`) returns `first2 + bullets + last4`, and PATCH only overwrites a secret when a **non-empty** value arrives (`:129-132`, `:172-175`). The admin's `ConfigInline` excludes `twilio_auth_token` (`tenants/admin.py:26`) — though **`twilio_account_sid` is not excluded** and renders decrypted in the admin form; `PlatformSettingAdmin` shows only a boolean `openai_key_set` (`:58-60`).

#### 3.3 How tenant scoping is enforced — explicitly, per view
**There is no tenant middleware and no threadlocal.** Confirmed: `config/settings.py:63-72` lists only stock Django + CORS middleware; `find backend -name "middleware*.py"` returns nothing; grepping `threading.local` / `_thread_locals` across the backend returns nothing. Scoping is a deliberate, explicit filter at every call site:

- **`tenants/utils.py:7-15 — `tenant_for_user(user)`**: `None` for anonymous; else `user.owned_tenant` if present, else `user.memberships.select_related("tenant").first().tenant`, else `None`. Owner wins over membership.
- **`tenants/utils.py:18-27 — `require_tenant(request)`**: returns the cached `request._tenant` if set; else resolves and caches it; raises DRF `PermissionDenied` → **403** when the account has no tenant.
- **`tenants/utils.py:30-31 — `tenant_by_slug(slug)`**: the public path (web-form intake) — `Tenant.objects.filter(slug=slug, status__in=["trial","active"]).first()`, i.e. a **suspended tenant cannot receive public leads**. (Note the literals here are hardcoded strings, not `Tenant.Status` members.)
- **Views**: every authenticated read/write pairs `require_tenant(request)` with an explicit `.filter(tenant=tenant)` — ~34 occurrences in `api/views.py` alone (`api/views.py:217, 469, 971, 1007, 1029, 1055, 1186, 1359, 1397, …`), plus `tenants/config_views.py:16-18`, `tenants/kb_views.py:44,85,95`, `tenants/sheets_views.py:44,92,105`, `tenants/test_views.py:23,58`. Cross-tenant ids return **404, never 403** (`api/tests/test_isolation.py:98-100`) so ids aren't enumerable.
- **DRF defaults are permissive on purpose**: `DEFAULT_PERMISSION_CLASSES = [AllowAny]` (`config/settings.py:188`) because webhooks/functions/intake/manage must stay open; sensitive views opt in with `permission_classes=[IsAuthenticated]` explicitly (documented at `config/settings.py:182-184`). Platform-admin views use `IsAdminUser` (`tenants/admin_views.py:40, 47, 56, 69, 97`).
- **Voice runtime** (no `request` object): `voice/tenancy.py:17-23 resolve_tenant(tenant_id)` reads the tenant off the call session; `voice/tools.py get_lead` and `voice/postcall.save_call` filter by `session.tenant_id`. `api/tests/test_isolation.py:467-556` locks in the Phase-1a fix: a session/webhook supplying **another tenant's `lead_id`** must not resolve it — `get_lead` falls back to a tenant-scoped phone lookup or creates a fresh lead, `save_call` writes **nothing**, and the Retell webhook returns 404.
- **Config resolution cascade** (`voice/tenancy.py`): platform-level for the OpenAI key (`openai_key`/`openai_model`/`embed_model` → `PlatformSetting` then env, `:44-62`), per-tenant for everything else (`tts_voice`, `greeting`, `twilio_creds`, `telnyx_creds`, `telnyx_voice`, `:67-126`), each degrading to global `settings.*` so single-tenant dev works before any tenant config is filled in.
- **The isolation surface is test-locked**: `api/tests/test_isolation.py` covers leads, appointments, settings, metrics, RAG, scheduling, call logs, delete/purge, and the voice path (9 test classes).

#### 3.4 The null-tenant backfill story
1. **`0005`** added `tenant` to the six pre-existing CRM models **nullable** — you cannot add a non-null FK to a table with rows and no default. `_tenant_fk`'s docstring records the intent: *"Nullable for safe migration; always set in code."*
2. **`0007_backfill_null_tenant`** (`crm/migrations/0007_backfill_null_tenant.py`) is a `RunPython(backfill, reverse_code=noop)` that adopts every orphan:
   - **Exactly one non-legacy tenant → assign all orphans to it** (`:51-54`).
   - **Otherwise → `_get_or_create_legacy_tenant`** (`:28-46`): reuses or creates `Tenant(slug="legacy", name="Legacy (pre-tenant)", status="suspended")`, owned by a dedicated system `User(username="legacy", is_active=False, email="legacy@localhost")`. Both the **suspended status** and the **inactive owner** are the mechanism: a suspended tenant is filtered out by `tenant_by_slug`, and nobody can log in as the owner — so legacy rows *"are never returned by a real tenant's queryset."*
   - Prints a per-model count line (`:65`) so the operator sees what moved.
3. **Two gaps worth flagging:**
   - The `MODELS` list (`:18-25`) covers `Lead`, `CallLog`, `Appointment`, `Message`, `Consent`, `SheetSource` — but **not `KnowledgeChunk`**, which has existed since `0004` and got its tenant FK in the same `0005`. Any pre-`0005` KB chunk keeps `tenant = NULL` forever, and since `voice/rag.py` scopes by tenant, those chunks are simply unreachable (fail-closed, not a leak). `Task`/`TimeOff`/`GoogleAccount`/`GoogleCalendarEvent` are absent for a benign reason: `0006` created them, so they had no rows to orphan.
   - The docstring says *"After verifying the results, consider making the tenant FK non-nullable via a follow-up schema migration."* **That never happened** — through `0016` every crm-side tenant FK is still `null=True`, and new models added later (`SlotHold` `0013`, `SuppressedNumber` `0014`, `CallAnalysis` `0016`) inherited the nullable shape from `_tenant_fk` even though nothing needs backward compatibility. Nothing at the DB level prevents a tenant-less CRM row; only code discipline does.

---

### 4. Migration history (`crm/migrations/`, 0001 → 0016)

| # | Migration | What it added / changed | Why |
|---|---|---|---|
| 0001 | `0001_initial` (2026-06-16) | Creates **Lead** (identity, intent/UTM, qualification, consent flags, scoring, `call_attempts`), **Consent**, **CallLog**, **Appointment**, **Message**. All `-created_at` ordered; `Appointment` by `-start_time`. | The spec §20 CRM core: the Django admin over these models *is* the dashboard, replacing Google Sheets. |
| 0002 | `0002_alter_appointment_event_type` | `Appointment.event_type`: free-text `CharField(120, blank)` → `CharField(40, choices=EventType, default="general_consultation")`. | Consultation types had to be a closed set before durations could be derived per type. |
| 0003 | `0003_sheetsource_appointment_reschedule_token` | Creates **SheetSource** (`service_account_json` still a plain `TextField`); adds `Appointment.reschedule_token` `UUIDField(unique, db_index, editable=False)`. | Sheet intake (§13) + public self-serve reschedule/cancel links (§10) needing an unguessable key. |
| 0004 | `0004_knowledgechunk` | Creates **KnowledgeChunk** (`source`, `title`, `text`, `embedding` JSON). | Part N — RAG so the agent answers from the business's own content. |
| 0005 | `0005_sitesetting_appointment_tenant_calllog_tenant_and_more` | Creates **SiteSetting**; adds nullable `tenant` FK to **Appointment, CallLog, Consent, KnowledgeChunk, Lead, Message, SheetSource**; converts `SheetSource.service_account_json` → `EncryptedTextField`. Depends on `tenants.0001_initial`. | **The single-tenant → SaaS pivot** (Part P). Nullable because live rows existed; the field swap works with no data migration thanks to `from_db_value`'s plaintext tolerance. |
| 0006 | `0006_googleaccount_googlecalendarevent_task_timeoff_and_more` | Creates **GoogleAccount** (encrypted OAuth tokens, O2O user), **GoogleCalendarEvent** (+ `uniq_user_google_event`), **Task**, **TimeOff**. | Calendar §9 extension: personal tasks (reminders only) vs. TimeOff (blocks AI availability), plus read-only Google Calendar import. |
| 0007 | `0007_backfill_null_tenant` | **Data migration**: orphans → the sole tenant, else a suspended `legacy` tenant owned by an inactive system user. `reverse_code=noop`. | Close the null-tenant window opened by 0005 before going live. See §3.4 for its two gaps. |
| 0008 | `0008_appointment_is_test_calllog_provider_calllog_script_and_more` | Adds `Appointment.is_test`, `CallLog.provider`, `CallLog.script`, `Lead.call_script`, `Lead.call_script_updated_at`; `Appointment.status` → `AppointmentStatus` choices; `CallLog.status` → `CallStatus` choices (`registered/ongoing/ended/failed/error`); `Message.kind` += `manual`. | Multi-provider telephony, the pre-call AI script (draft on Lead, snapshot on CallLog), and a sandbox "Test your agent" booking that must not consume real availability. |
| 0009 | `0009_appointment_google_event_id_appointment_meet_link_and_more` | Adds `Appointment.google_event_id`, `Appointment.meet_link`, `Lead.next_retry_at` (indexed); `CallLog.status` += `no_answer`; `Lead.status` += `no_answer`. | Google Calendar push with Meet links, and no-answer as a **first-class** state driving the 2h auto-retry (max 2). |
| 0010 | `0010_calllog_recording_file_and_more` | Adds `CallLog.recording_file` (`recordings/%Y/%m/`), `CallLog.recording_status`. | P1.10 — stop depending on the provider's expiring hot-link; own the artifact. |
| 0011 | `0011_calllog_direction` | Adds `CallLog.direction`. | Inbound calls arrived; the same table now serves both directions. |
| 0012 | `0012_alter_message_kind` | `Message.kind` += `post_call`. | Post-call recap SMS. |
| 0013 | `0013_slothold` | Creates **SlotHold** (unique `idempotency_key`, `expires_at`, `SET_NULL` → Appointment). Depends on `tenants.0005`. | P1.3 confirmation gate — a booking can't exist without a finalized hold, making the read-back binding. |
| 0014 | `0014_calllog_recording_sha256_lead_archived_at_and_more` | Adds `CallLog.recording_sha256`, `Lead.is_archived` (indexed), `Lead.archived_at`; creates **SuppressedNumber** + `uniq_suppressed_number_per_tenant`. | P1.11 — recording integrity, plus delete-as-archive (preserves consent history) with a separate purge that leaves a hash-only tombstone so a purged DNC number can't be re-imported. |
| 0015 | `0015_alter_message_kind` | `Message.kind` += `callback_confirm`. | Confirming an agreed callback time in writing. |
| 0016 | `0016_calllog_prompt_version_calllog_trace_callanalysis` | Adds `CallLog.prompt_version`, `CallLog.trace`; creates **CallAnalysis** (O2O CallLog, `rules`/`score`/`flags`/`llm`). | P2.4 observability + P2.5 automated call-quality scoring — diagnose a bad call from the DB, attributable to an exact prompt version. |

**Narrative arc**: a single-tenant CRM (0001-0004) → SaaS retrofit (0005-0007) → provider/feature breadth (0008-0012) → correctness and compliance hardening (0013-0016). Dependency shape: `crm.0005` needs `tenants.0001`; `crm.0006`/`0007` need `tenants.0002`; `crm.0013`/`0014`/`0016` need `tenants.0005`.

**Parallel `tenants/migrations/`**: `0001_initial` (Tenant, TenantConfig, TenantMembership, TenantPhoneNumber, KnowledgeSource, PlatformSetting) → `0002_auditlog_subscription_usagerecord` (billing + audit) → `0003_tenantconfig_google_client_id_and_more` (per-tenant Google OAuth app) → `0004_voicesample_tenantconfig_telnyx_tts_voice_and_more` (Telnyx voice + VoiceSample) → `0005_tenantconfig_buffer_minutes_and_more` (the 7 scheduling overrides: `buffer_minutes`, `event_durations`, `holidays`, `max_booking_window_days`, `min_lead_days`, `slot_step_minutes`, `workdays`) → `0006_tenantconfig_recording_disclosure`.

---

### 5. Settings (`config/settings.py`, 382 lines)

#### 5.1 Bootstrap and fail-fast guards
`django-environ` with typed defaults declared up front (`:12-18`): `DJANGO_DEBUG` bool/False, `DJANGO_ALLOWED_HOSTS` list/`["localhost","127.0.0.1"]`, `CELERY_ENABLED` bool/False, `CALL_WINDOW_START_HOUR` int/9, `CALL_WINDOW_END_HOUR` int/20. `.env` is read only if it exists, "In prod, real env vars take precedence" (`:20-23`).

**Four boot-time `ImproperlyConfigured` guards — all conditioned on `not DEBUG`:**

| Guard | Ref | Rule |
|---|---|---|
| Secret key | `:30-33` | Refuses to boot if `SECRET_KEY == "dev-insecure-change-me"`. |
| Encryption key | `:41-44` | Refuses if `FIELD_ENCRYPTION_KEY` is still the dev fallback `"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="` — a *valid but insecure* Fernet key (base64url of 32 zero-bytes) chosen so dev values decrypt across restarts. Prod must supply `Fernet.generate_key()`. |
| S3 | `:133-142` | If `RECORDINGS_S3_BUCKET` is set but `storages` won't import, raises with the exact fix (`pip install django-storages[s3]`). |
| Celery | `:343-350` | Refuses if `CELERY_ENABLED` is false in prod, because eager mode would run SMS/email/Calendar/recording network calls **synchronously on the live-call websocket or HTTP thread**. Broker *reachability* is deliberately left to `/api/health/workers` as a runtime concern. |

#### 5.2 Apps, middleware, URLs, templates
- `INSTALLED_APPS` (`:49-61`): the six `django.contrib.*` + `rest_framework` + `corsheaders` + **`tenants`, `crm`, `api`** — `tenants` before `crm` since `crm` imports `tenants.fields`.
- `MIDDLEWARE` (`:63-72`), order-critical: `CorsMiddleware` **first** (must set headers before anything can short-circuit, incl. `SecurityMiddleware`'s SSL redirect) → `SecurityMiddleware` → `SessionMiddleware` → `CommonMiddleware` → `CsrfViewMiddleware` → `AuthenticationMiddleware` → `MessageMiddleware` → `XFrameOptionsMiddleware`. **No tenant middleware** (see §3.3); no WhiteNoise.
- `ROOT_URLCONF = "config.urls"` (`:74`); `WSGI_APPLICATION = "config.wsgi.application"` (`:91`).
- `TEMPLATES` (`:76-89`): `DIRS: []`, `APP_DIRS: True` — admin-only; the real UI is a separate SPA.
- `config/urls.py`: `admin/`, `api/` ← `tenants.urls`, `api/` ← `api.urls` (both mounted at `/api/`, so the two apps share a namespace); `static(MEDIA_URL, …)` **only when `DEBUG`** (`:12-13`) — prod must serve media via the webserver/S3.
- `config/wsgi.py`: stock; sets `DJANGO_SETTINGS_MODULE=config.settings`.

#### 5.3 Database, cache, storage
- **DB** (`:93-102`): `DATABASE_URL` (parsed by `env.db()`) when non-empty, else SQLite at `BASE_DIR/db.sqlite3`. No `CONN_MAX_AGE` / pooling configured.
- **Redis** (`:104-106`): `REDIS_URL` — shared voice-session store (Part P2) + Celery broker; **empty = in-memory dev fallback**, which only works single-process. `VOICE_SESSION_TTL` = 3600s.
- **Static/media** (`:120-123`): `STATIC_URL="static/"`, `STATIC_ROOT=BASE_DIR/staticfiles`, `MEDIA_URL="media/"`, `MEDIA_ROOT=BASE_DIR/media`.
- **Recordings** (`:125-155`): `RECORDING_MAX_MB` (100), `RECORDING_RETENTION_DAYS` (90). If `RECORDINGS_S3_BUCKET` is set, `STORAGES["default"]` becomes `storages.backends.s3.S3Storage` with `default_acl="private"`, `file_overwrite=False`, `region_name`, `endpoint_url` — switching **all** media (recordings, KB uploads, voice samples), not just recordings. `django-storages` is *deliberately* absent from `requirements.txt` "so a default install stays light."
- `DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"` (`:156`) — hence every PK above.

#### 5.4 Auth, DRF, CORS
- `AUTH_PASSWORD_VALIDATORS` (`:108-113`): all four stock validators. Uses **`django.contrib.auth.User`** (no custom user model) — `tenants/serializers.py:33` sets `username=email`.
- `REST_FRAMEWORK` (`:175-196`): JSON-only renderer; parsers JSON + **MultiPart** (KB uploads) + Form; `DEFAULT_AUTHENTICATION_CLASSES = [simplejwt JWTAuthentication]`; `DEFAULT_PERMISSION_CLASSES = [AllowAny]` (intentional, §3.3); `PageNumberPagination` with `PAGE_SIZE: 25`; throttles `AnonRateThrottle` + `UserRateThrottle` with rates **`anon: 60/min`, `user: 600/min`, `public_write: 20/min`** (the last is a custom scope for public intake).
- `SIMPLE_JWT` (`:198-203`): `ACCESS_TOKEN_LIFETIME=12h`, `REFRESH_TOKEN_LIFETIME=14d`. (`from datetime import timedelta  # noqa: E402` sits mid-file at `:198`.) No rotation/blacklist configured. Endpoints: `/api/auth/signup`, `/api/auth/login` (`TokenObtainPairView`), `/api/auth/refresh`, `/api/auth/me` (`tenants/urls.py:7-10`).
- `CORS_ALLOWED_ORIGINS` (`:206-209`): defaults to the Vite dev server (`localhost:5173`, `127.0.0.1:5173`). Allowlist only — no `CORS_ALLOW_ALL_ORIGINS`, no `CORS_ALLOW_CREDENTIALS` (JWT rides in a header, not a cookie).
- **Prod hardening, `if not DEBUG` only** (`:211-220`): `SECURE_SSL_REDIRECT`, HSTS 31536000 + `INCLUDE_SUBDOMAINS` + `PRELOAD`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_CONTENT_TYPE_NOSNIFF`, `SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO","https")`.
- I18N/TZ (`:115-118`): `LANGUAGE_CODE="en-us"`, **`TIME_ZONE="America/New_York"`** ("Jahid serves NY area"), `USE_I18N=True`, **`USE_TZ=True`** — all datetimes are tz-aware UTC in the DB.

#### 5.5 Integration blocks
| Setting | Ref | Contents |
|---|---|---|
| `PUBLIC_BASE_URL` | `:47` | Public URL of this backend (Retell hits function/webhook endpoints here). |
| `FRONTEND_BASE_URL` | `:159` | SPA base — builds `Appointment.manage_url`. |
| Email | `:161-173` | `EMAIL_BACKEND` (dev default = **console backend**, no creds needed), `EMAIL_HOST`, `EMAIL_PORT` (587), `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` (True), `DEFAULT_FROM_EMAIL`. |
| `RETELL` | `:223-229` | `API_KEY`, `AGENT_ID`, `FROM_NUMBER`, `WEBHOOK_SECRET`, `FUNCTION_TOKEN`. |
| `TRANSFER_NUMBER_DEFAULT` / `_FALLBACK` | `:231-232` | Human transfer targets (§6.1) — **real numbers hardcoded as defaults**. |
| `SCHEDULING` | `:234-244` | `WORKDAYS=[0,1,2,3,4]` (hardcoded, not env), `OPEN_HOUR` 9, `CLOSE_HOUR` 18, `DEFAULT_SLOT_MINUTES` 30, `SLOT_STEP_MINUTES` 30, `LEAD_TIME_BUFFER_MINUTES` 120, `MIN_LEAD_DAYS` 2. Each is the fallback for a nullable `TenantConfig` override. |
| `WEB_SEARCH_API_KEY` | `:249` | P2.1 stub — "No provider is wired up yet; setting this alone does not enable live search, it only satisfies `is_configured()`." |
| `TWILIO` | `:251-255` | `ACCOUNT_SID`, `AUTH_TOKEN`, `FROM_NUMBER` (global fallback under `TenantConfig`). |
| `TELNYX` | `:257-279` | `API_KEY`, `FROM_NUMBER`, `TEXML_APP_ID`, `ACCOUNT_SID` (distinct from TEXML_APP_ID — needed for the Recordings sub-resource; the comment notes the reliable way to obtain it is the `AccountSid` form field Telnyx POSTs), `TTS_VOICE` (`Telnyx.Natural.abbie`), `TRANSCRIPTION_PROVIDER` (`deepgram`), `SPEECH_MODEL` (`nova-3`), `LANGUAGE` (`en`), `PUBLIC_KEY` (Ed25519, verifies webhook signatures). |
| `GOOGLE_OAUTH` | `:281-292` | `CLIENT_ID`, `CLIENT_SECRET`, `REDIRECT_URI` — global fallback beneath per-tenant `TenantConfig.google_client_id/_secret`. |
| `VOICE` | `:294-308` | `PROVIDER` (`twilio`\|`telnyx`\|`retell`), `OPENAI_API_KEY`, `OPENAI_MODEL`, `PUBLIC_BASE` (relay ngrok; `wss://` derived), `TTS_VOICE`, `WELCOME`, `INTERRUPTIBLE` (`any`), `WELCOME_INTERRUPTIBLE` (`any`), `INTERRUPT_SENSITIVITY` (`high`) — barge-in: caller talks over the agent, TTS stops, spoken-so-far text is trimmed back into history. |
| `SCRIPT_MODEL` | `:311` | Model for pre-call script generation; blank → `OPENAI_MODEL`. |
| `KB` | `:313-328` | `EMBED_MODEL`, `FILES=["faq.md","compliance.md"]`, `WEBSITE_URLS` (3 cbamhomes defaults), `TOP_K` 4, `MIN_SCORE` 0.25, `MAX_CRAWL_PAGES` 25. |
| `CALL_WINDOW_START_HOUR` / `_END_HOUR` | `:330-331` | 9 / 20 — the §3.1 calling-window guard. |

#### 5.6 Celery
`CELERY_ENABLED` (`:334`), `CELERY_BROKER_URL` (`redis://localhost:6379/0`, `:335`), `CELERY_RESULT_BACKEND` (`redis://…/1`, `:336`), `CELERY_TASK_ALWAYS_EAGER = not CELERY_ENABLED` (`:351`).
`config/celery.py`: app name `"aicalling"`, `config_from_object("django.conf:settings", namespace="CELERY")`, `autodiscover_tasks()`. **Beat schedule** (`:15-28`): `crm.tasks.run_scheduler_tick_task` every **60s**, `crm.tasks.sync_sheets_task` every **300s**, `voice.recording.purge_expired_recordings_task` every **24h**. Requires `celery -A config beat` alongside the worker(s). Rationale in the comment: periodic jobs belong on the durable queue because "a worker restart doesn't lose a tick the way a killed thread would."
`config/__init__.py` imports the app so `@shared_task` works, wrapped in `try/except Exception` so the project still imports without Celery installed.

#### 5.7 Logging and Sentry
`LOGGING` (`:353-364`): `version 1`, `disable_existing_loggers: False`, a single `console` StreamHandler at root level `INFO`, with the filter **`redact_phones` → `crm.utils.log_redaction.PhoneRedactionFilter`** attached. The filter masks phone middles *before* the record is emitted so shipped logs don't become an unintentional PII store; it keeps first/last two digits so a number is still correlatable across lines, and deliberately excludes `.` as a separator because Celery task durations like `0.030000000000005s` were being matched as phone numbers (`crm/utils/log_redaction.py:1-20`).
**Sentry** (`:366-382`): active only when `SENTRY_DSN` is set — `DjangoIntegration(transaction_style="url")` + `LoggingIntegration(level=INFO, event_level=ERROR)`, `traces_sample_rate=0.05`, **`send_default_pii=False`**.

#### 5.8 Environment variables

**Every variable in `.env.example` (99 lines).** "Required" = the app is broken/insecure without it, given the guards above.

| Var | Line | Purpose | Required? |
|---|---|---|---|
| `DJANGO_SECRET_KEY` | 7 | Django signing key. | **Yes in prod** — boot fails on the dev default (`settings.py:30-33`). |
| `DJANGO_DEBUG` | 8 | Debug mode; gates all prod hardening, the 4 guards, and media serving. | No (default False) |
| `DJANGO_ALLOWED_HOSTS` | 9 | Host allowlist (comma list). | **Yes in prod** |
| `PUBLIC_BASE_URL` | 11 | Public base of **this backend**; Retell function/webhook URLs point here. | Yes for Retell |
| `DATABASE_URL` | 14 (commented) | Postgres URL; blank → SQLite. | **Yes in prod** |
| `RETELL_API_KEY` | 17 | Retell auth. | Only if `VOICE_PROVIDER=retell` |
| `RETELL_AGENT_ID` | 18 | Retell agent to dial with. | Only if retell |
| `RETELL_FROM_NUMBER` | 20 | Outbound caller id (E.164). | Only if retell |
| `RETELL_WEBHOOK_SECRET` | 22 | Verifies webhook signatures. | **Yes if retell** (security) |
| `RETELL_FUNCTION_TOKEN` | 24 | Bearer token required on custom-function calls; must match Retell's function headers. | **Yes if retell** (security) |
| `TRANSFER_NUMBER_DEFAULT` | 27 | Primary human-transfer target (§6.1). | No (hardcoded default) |
| `TRANSFER_NUMBER_FALLBACK` | 28 | Secondary transfer target. | No (hardcoded default) |
| `SCHED_OPEN_HOUR` | 31 | Business open hour. | No (9) |
| `SCHED_CLOSE_HOUR` | 32 | Business close hour. | No (18) |
| `SCHED_SLOT_MINUTES` | 33 | Default appointment length. | No (30) |
| `SCHED_SLOT_STEP_MINUTES` | 34 | Slot grid granularity. | No (30) |
| `SCHED_BUFFER_MINUTES` | 35 | Minimum notice before a slot is offered. | No (120) |
| `GOOGLE_OAUTH_CLIENT_ID` | 40 | Google OAuth client; blank disables "Connect Google". | No |
| `GOOGLE_OAUTH_CLIENT_SECRET` | 41 | Google OAuth secret. | No |
| `GOOGLE_OAUTH_REDIRECT_URI` | 42 | Must match an authorized redirect in Google Cloud Console. | Only with Google |
| `CORS_ALLOWED_ORIGINS` | 45 | SPA origins allowed to call the API. | **Yes in prod** |
| `FRONTEND_BASE_URL` | 46 | SPA base for `manage_url` reschedule links. | **Yes in prod** |
| `EMAIL_BACKEND` | 50 | Console (dev) vs SMTP (prod). | **Yes in prod** |
| `EMAIL_HOST` | 52 | SMTP host. | Yes if SMTP |
| `EMAIL_PORT` | 53 | SMTP port. | No (587) |
| `EMAIL_HOST_USER` | 54 | SMTP user. | Yes if SMTP |
| `EMAIL_HOST_PASSWORD` | 55 | SMTP password. | Yes if SMTP |
| `EMAIL_USE_TLS` | 56 | STARTTLS. | No (True) |
| `DEFAULT_FROM_EMAIL` | 57 | From header on all mail. | No (default set) |
| `TWILIO_ACCOUNT_SID` | 60 | Global Twilio fallback under `TenantConfig`. | Yes if twilio & no per-tenant creds |
| `TWILIO_AUTH_TOKEN` | 61 | ditto. | ditto |
| `TWILIO_FROM_NUMBER` | 62 | ditto. | ditto |
| `TELNYX_API_KEY` | 68 | Telnyx v2 API key. | Only if telnyx |
| `TELNYX_FROM_NUMBER` | 69 | Telnyx caller id. | Only if telnyx |
| `TELNYX_TEXML_APP_ID` | 70 | `{connection_id}` in `POST /v2/texml/calls/{id}`. | Only if telnyx |
| `TELNYX_TTS_VOICE` | 71 | Telnyx voice id (invalid id breaks the call — interpolated into TeXML). | No |
| `TELNYX_TRANSCRIPTION_PROVIDER` | 72 | STT provider. | No (deepgram) |
| `TELNYX_LANGUAGE` | 73 | STT language. | No (en) |
| `TELNYX_PUBLIC_KEY` | 74 | Ed25519 key verifying Telnyx webhooks. | **Yes if telnyx** (security) |
| `VOICE_PROVIDER` | 78 | `twilio`\|`telnyx`\|`retell` — same OpenAI brain behind all three. | No (twilio) |
| `OPENAI_API_KEY` | 79 | Env fallback under `PlatformSetting.openai_api_key`. | **Yes** (no key = no agent, no embeddings, no LLM eval) |
| `OPENAI_MODEL` | 80 | Chat model. | No (gpt-4o-mini) |
| `VOICE_PUBLIC_BASE` | 82 | Public https base of the FastAPI relay; `wss://` derived. | **Yes for real calls** |
| `VOICE_TTS_VOICE` | 84 | Twilio ConversationRelay voice id. | No |
| `VOICE_WELCOME` | 85 | Default first line. | No |
| `SCRIPT_MODEL` | 87 | Pre-call script model; blank → `OPENAI_MODEL`. | No |
| `REDIS_URL` | 91 | Voice-session store + broker. Blank = in-memory (single worker only). | **Yes in prod** |
| `VOICE_SESSION_TTL` | 93 | Per-call session TTL, refreshed each turn. | No (3600) |
| `SCHEDULER_ENABLED` | 99 | In-relay scheduler thread: no-answer retries, reminders, sheet polling, stale-call sweep. **Not read by `settings.py`** — read via `os.environ.get("SCHEDULER_ENABLED", "true")` at `voice/relay_server.py:34`. Set False when running `manage.py run_scheduler` separately. | No (defaults true **in the relay**) |
| `CALL_WINDOW_START_HOUR` | 102 | Earliest legal dial hour (§3.1). | No (9) |
| `CALL_WINDOW_END_HOUR` | 103 | Latest legal dial hour. | No (20) |
| `CELERY_BROKER_URL` | 106 | Broker. | Yes in prod |
| `CELERY_RESULT_BACKEND` | 107 | Result store. | Yes in prod |
| `CELERY_ENABLED` | 109 | False → eager/synchronous tasks. | **Yes in prod (must be true)** — boot fails otherwise (`settings.py:343-350`) |

**Read by `settings.py` but MISSING from `.env.example`** — a real drift gap:

| Var | settings ref | Note |
|---|---|---|
| **`FIELD_ENCRYPTION_KEY`** | `:38` | **The most important omission.** Prod boot *hard-fails* without it (`:41-44`), yet nothing in `.env.example` mentions it or how to generate one (`Fernet.generate_key()`). |
| `SCHED_MIN_LEAD_DAYS` | `:243` | The other five `SCHED_*` are documented; this one isn't. |
| `RECORDING_MAX_MB`, `RECORDING_RETENTION_DAYS` | `:126-127` | Recording caps (100 MB / 90 days). |
| `RECORDINGS_S3_BUCKET`, `RECORDINGS_S3_REGION`, `RECORDINGS_S3_ENDPOINT` | `:132, 148, 149` | The entire S3 media path is undocumented in the example. |
| `WEB_SEARCH_API_KEY` | `:249` | P2.1 stub. |
| `TELNYX_ACCOUNT_SID`, `TELNYX_SPEECH_MODEL` | `:269, 275` | Other seven `TELNYX_*` are documented; `ACCOUNT_SID` is required for recordings and is the one the code itself calls "not documented clearly anywhere." |
| `VOICE_INTERRUPTIBLE`, `VOICE_WELCOME_INTERRUPTIBLE`, `VOICE_INTERRUPT_SENSITIVITY` | `:305-307` | Barge-in tuning. |
| `KB_EMBED_MODEL`, `KB_WEBSITE_URLS`, `KB_TOP_K`, `KB_MIN_SCORE`, `KB_MAX_CRAWL_PAGES` | `:315-327` | The whole KB block. |
| `SENTRY_DSN` | `:367` | Error tracking toggle. |

---

### 6. Dependencies (`requirements.txt`, 45 lines)

| Group | Package (pinned) | Why it's here |
|---|---|---|
| **Core** | `Django==5.0.6` | The framework; ORM + admin (the admin *is* the CRM dashboard, `crm/models.py:5`). |
| | `djangorestframework==3.15.1` | Every API surface — `@api_view`, serializers, throttling, pagination (`settings.py:175-196`). |
| | `django-environ==0.11.2` | The `env(...)` reader and `env.db(DATABASE_URL)` parser; the whole config layer (`settings.py:8, 12`). |
| | `django-cors-headers==4.4.0` | `corsheaders` app + first middleware; lets the Vite SPA call the API (`settings.py:57, 64, 206`). |
| **Integrations** | `retell-sdk==4.16.0` | The Retell provider path (`crm/services/retell.py`). |
| | `twilio==9.2.3` | Outbound voice + SMS; also the credential validation ping in `config_views._twilio_status` (`tenants/config_views.py:111-115`). |
| | `requests==2.32.3` | Telnyx has no pinned SDK here — its TeXML calls API is hit over raw HTTP (`crm/services/telephony_telnyx.py`). |
| **Self-hosted AI voice (Part M)** | `openai==1.51.0` | The agent brain + embeddings; shared across all three providers. |
| | `fastapi==0.115.0` | The relay server (`voice/relay_server.py`) — separate ASGI process from Django's WSGI. |
| | `uvicorn[standard]==0.30.6` | ASGI server for the relay; `[standard]` brings uvloop/httptools/websockets extras. |
| | `websockets==12.0` | The ConversationRelay socket both Twilio and Telnyx speak. |
| | `pydantic==2.13.4` | Validates voice **tool arguments** (`voice/tools.py`) — pinned explicitly rather than inherited, though it's also a FastAPI dep. |
| **KB RAG (Part N)** | `beautifulsoup4==4.12.3` | Website HTML → text during crawl/ingest (`voice/extract.py`, capped by `KB_MAX_CRAWL_PAGES`). |
| **Multi-tenant SaaS (Part P)** | `djangorestframework-simplejwt==5.3.1` | JWT auth class + the login/refresh views mounted at `tenants/urls.py:8-9`. |
| | `cryptography==43.0.1` | **Fernet** behind `EncryptedTextField` (`tenants/fields.py:14`) — every secret at rest. |
| | `pypdf==4.3.1` | PDF `KnowledgeSource` text extraction. |
| | `python-docx==1.1.2` | DOCX `KnowledgeSource` text extraction. |
| | `pgvector==0.3.3` | Postgres vector store for prod, "Phase 3" — **not yet used**; today `KnowledgeChunk.embedding` is a plain `JSONField` and similarity is computed in Python. |
| **Phone / timezone** | `phonenumbers==8.13.40` | E.164 normalization + validity (`crm/utils/validate.normalize_phone`). Strict enough that `555` numbers fail — which is why the isolation tests use `+1202555…` (`api/tests/test_isolation.py:382-384`). |
| **Google** | `google-api-python-client==2.137.0` | Sheets read + Calendar read/write. |
| | `google-auth==2.32.0` | Service-account creds for `SheetSource.service_account_json`. |
| | `google-auth-oauthlib==1.2.1` | The user OAuth flow filling `GoogleAccount.access_token`/`refresh_token`. |
| **Async tasks** | `celery==5.4.0` | Worker + beat (`config/celery.py`); mandatory in prod per `settings.py:343-350`. |
| | `redis==5.0.7` | Broker/result backend **and** the shared voice-session store (`REDIS_URL`). |
| **Prod DB** | `psycopg2-binary==2.9.9` | Postgres driver for `DATABASE_URL`; dev stays on SQLite. |
| **Dev** | `gunicorn==22.0.0` | WSGI server for the Django half (mislabeled "Dev" — this is the prod server; the relay half uses uvicorn). |

**Notes / gaps:**
- Everything is `==` pinned, but there is **no lockfile** (no `requirements.lock` / `pip-tools` / `poetry.lock`), so transitive deps float.
- **`sentry-sdk` is missing.** `config/settings.py:369-371` does `import sentry_sdk` (+ `DjangoIntegration`, `LoggingIntegration`) whenever `SENTRY_DSN` is set — setting that env var on a clean install raises `ModuleNotFoundError` **at settings import**, i.e. the process won't boot. Unlike the S3 case, there's no `try/except` with a helpful message.
- `django-storages[s3]` is intentionally omitted with an explicit `ImproperlyConfigured` message naming the fix (`settings.py:129-142`) — a deliberate choice, not an oversight.
- `pgvector` is installed but currently unused (embeddings live in JSON).

---

## Backend — REST API Layer

All routes are mounted under the `api/` prefix by `config/urls.py:9` (`path("api/", include("api.urls"))`), alongside `tenants.urls` at the same prefix (`config/urls.py:8`). Paths in `api/urls.py` carry **no trailing slash**.

---

### 1. Endpoint index

| Method(s) | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/health` | public (`AllowAny`) | Liveness probe |
| GET | `/api/health/workers` | public (`AllowAny`) | Celery worker readiness probe |
| POST | `/api/leads/intake` | public + tenant-slug throttle | Create lead, dedupe, optionally dial |
| POST | `/api/calls/start` | authenticated (JWT) | Manually dial an existing lead |
| POST | `/api/webhooks/retell` | webhook-signature (Retell) | Post-call analysis → score + messaging |
| POST | `/api/webhooks/telnyx` | webhook-signature (Telnyx Ed25519) | Call lifecycle events |
| POST | `/api/webhooks/sms-status/twilio` | webhook-signature (Twilio) | SMS delivery receipt |
| POST | `/api/webhooks/sms-status/telnyx` | webhook-signature (Telnyx Ed25519) | SMS delivery receipt |
| POST | `/api/webhooks/recording/twilio` | webhook-signature (Twilio) | Recording finished → store file |
| POST | `/api/webhooks/recording/telnyx` | webhook-signature (Telnyx Ed25519) | Recording finished → enqueue pull |
| GET, POST | `/api/voice/sample-twiml` | **public, unsigned** | Static TeXML for voice preview |
| POST | `/api/functions/check-availability` | token-gated (bearer) | Mid-call slot lookup |
| POST | `/api/functions/book-appointment` | token-gated (bearer) | Mid-call booking |
| POST | `/api/functions/appointment-booking` | token-gated (bearer) | Mid-call booking confirmation |
| POST | `/api/functions/send-notification` | token-gated (bearer) | Log chat/summary as CallLog |
| POST | `/api/functions/log-callback` | token-gated (bearer) | Store requested callback |
| POST | `/api/functions/mark-dnc` | token-gated (bearer) | Suppress lead |
| POST | `/api/messages/send` | webhook-signature (Twilio) | Inbound SMS / STOP handling + send |
| GET | `/api/leads` | authenticated | Paginated, filtered lead list |
| GET, DELETE | `/api/leads/<int:pk>` | authenticated | Full lead; DELETE = **archive** (soft) |
| POST | `/api/leads/<int:pk>/restore` | authenticated | Un-archive |
| POST | `/api/leads/<int:pk>/purge` | authenticated | **Hard delete**, typed confirmation |
| POST | `/api/leads/<int:pk>/call` | authenticated | "Call now" |
| POST | `/api/leads/<int:pk>/dnc` | authenticated | Mark do-not-contact |
| GET, PATCH | `/api/leads/<int:pk>/script` | authenticated | View/edit pre-call script |
| POST | `/api/leads/<int:pk>/script/generate` | authenticated | AI-generate script |
| POST | `/api/leads/<int:pk>/message` | authenticated | Manual SMS/email (consent-gated) |
| GET | `/api/calls/<int:pk>/recording` | authenticated | Stream audio, Range-capable |
| GET, POST | `/api/appointments` | authenticated | List / manually book |
| GET | `/api/availability` | authenticated | Free slots |
| GET | `/api/metrics` | authenticated | Dashboard KPIs |
| GET | `/api/calendar` | authenticated | Unified calendar feed |
| GET, POST | `/api/tasks` | authenticated | User's tasks |
| GET, PUT, PATCH, DELETE | `/api/tasks/<int:pk>` | authenticated | Task CRUD (owner-scoped) |
| GET, POST | `/api/timeoff` | authenticated | User's day-offs |
| GET, PUT, PATCH, DELETE | `/api/timeoff/<int:pk>` | authenticated | TimeOff CRUD (owner-scoped) |
| GET | `/api/integrations/google/status` | authenticated | Connection state |
| POST | `/api/integrations/google/connect` | authenticated | Get consent URL |
| GET | `/api/integrations/google/callback` | public (`AllowAny`) | OAuth redirect target |
| POST | `/api/integrations/google/sync` | authenticated | Pull events now |
| POST | `/api/integrations/google/disconnect` | authenticated | Remove connection |
| GET | `/api/appointments/manage/<uuid:token>` | token-gated (UUID in path) | Masked booking info |
| POST | `/api/appointments/manage/<uuid:token>/verify` | token-gated | Identity probe |
| GET | `/api/appointments/manage/<uuid:token>/slots` | token-gated | Reschedule options |
| POST | `/api/appointments/manage/<uuid:token>/reschedule` | token + identity check | Move appointment |
| POST | `/api/appointments/manage/<uuid:token>/cancel` | token + identity check | Cancel appointment |

---

### 2. Cross-cutting configuration

Defined in `config/settings.py:175-196` (`REST_FRAMEWORK`).

- **Renderers/parsers**: `JSONRenderer` only. Parsers: `JSONParser`, `MultiPartParser`, `FormParser`.
- **Authentication**: `DEFAULT_AUTHENTICATION_CLASSES = ["rest_framework_simplejwt.authentication.JWTAuthentication"]` — the *only* class. There is no `SessionAuthentication`, so DRF's CSRF enforcement never engages and Django session cookies do not authenticate the API.
- **Permissions**: `DEFAULT_PERMISSION_CLASSES = ["rest_framework.permissions.AllowAny"]`. **This is the key default to internalize**: any view lacking an explicit `@permission_classes` is public. The webhook views (`retell_webhook` `views.py:230`), all six `fn_*` views, and all five `manage_*` views declare no permission class and therefore rely entirely on their own in-body signature/token checks.
- **JWT lifetimes** (`settings.py:200-203`): access 12 hours, refresh 14 days.
- **Pagination**: `PageNumberPagination`, `PAGE_SIZE: 25`. Applies to the generic views only — `LeadListView`, `AppointmentListCreateView`, `TaskListCreateView`, `TimeOffListCreateView`. Response envelope: `{"count", "next", "previous", "results": [...]}`. Hand-rolled `@api_view` list responses (`calendar_feed`, `availability`, `metrics`) are **unpaginated** and return raw dicts.
- **Throttling**: `DEFAULT_THROTTLE_CLASSES = [AnonRateThrottle, UserRateThrottle]`; rates `{"anon": "60/min", "user": "600/min", "public_write": "20/min"}`.
- **CORS**: `corsheaders` app (`settings.py:57`) + `corsheaders.middleware.CorsMiddleware` (`settings.py:64`). `CORS_ALLOWED_ORIGINS` (`settings.py:206-209`) defaults to `["http://localhost:5173", "http://127.0.0.1:5173"]`. No `CORS_ALLOW_CREDENTIALS` is set (defaults False) — consistent with bearer-token auth.
- **Production hardening** (`settings.py:212-221`, active only when `DEBUG=False`): `SECURE_SSL_REDIRECT`, HSTS 31536000 w/ subdomains+preload, secure session/CSRF cookies, `SECURE_CONTENT_TYPE_NOSNIFF`, `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`.

#### `IntakeTenantThrottle` — `views.py:64`

`SimpleRateThrottle` subclass, `scope = "public_write"` → 20/min. `get_cache_key` (`views.py:69`) keys on `request.data.get("tenant") or request.query_params.get("tenant")`, falling back to `self.get_ident(request)` (IP) when no slug is supplied. So the bucket is **per tenant slug**, and all sluglesss traffic shares a per-IP bucket.

Applied via `@throttle_classes([IntakeTenantThrottle])` on `leads_intake` (`views.py:140`). Note this **replaces** the default throttle list rather than appending — intake is governed solely by the 20/min tenant bucket, never by `anon: 60/min`. Since the key is caller-supplied, an attacker rotating the `tenant` field escapes the per-slug bucket; only `tenant_by_slug` validity (below) bounds this.

#### Tenant resolution — `tenants/utils.py`

- `tenant_for_user(user)` (`tenants/utils.py:7`): returns `user.owned_tenant` if present, else `user.memberships.select_related("tenant").first().tenant`, else `None`. Returns `None` for anonymous users.
- `require_tenant(request)` (`tenants/utils.py:18`): memoizes on `request._tenant`; raises DRF `PermissionDenied` → **403** with `"No tenant for this account."` when the user has no tenant. Every authenticated view calls this as its first line.
- `tenant_by_slug(slug)` (`tenants/utils.py:30`): `Tenant.objects.filter(slug=slug, status__in=["trial", "active"]).first()` — suspended/cancelled tenants resolve to `None`.

---

### 3. Authentication — `api/auth.py`

Four independent verifiers, each returning `bool`. All follow the same fail-open-in-dev / fail-closed-in-prod shape, keyed on `settings.DEBUG`.

#### `verify_retell_webhook(request)` — `auth.py:17`

- **Secret**: `settings.RETELL["WEBHOOK_SECRET"] or settings.RETELL["API_KEY"]` (`auth.py:23`) — falls back to the API key when no dedicated webhook secret exists.
- **Header**: `X-Retell-Signature`.
- **Fail-open branch** (`auth.py:28`): only when `settings.DEBUG and not settings.RETELL["WEBHOOK_SECRET"]` *and* either secret or signature is missing. Note the condition tests `WEBHOOK_SECRET` specifically, not the resolved `secret` — so in DEBUG with only an `API_KEY` set and no signature header, the request is let through.
- **Verification**: `Retell.verify(request.body.decode("utf-8"), api_key=secret, signature=signature)` from the vendor SDK (`auth.py:36`). Any exception → logged + `False`.
- **No timestamp/replay check** — delegated entirely to the SDK.

#### `verify_twilio_webhook(request)` — `auth.py:46`

- **Import guard** (`auth.py:54`): if the `twilio` package is absent, returns `settings.DEBUG`.
- **Token**: `settings.TWILIO["AUTH_TOKEN"]`. Unset → `True` in DEBUG, `False` (logged as error) in production.
- **Verification**: `RequestValidator(auth_token).validate(url, params, signature)` where `url = request.build_absolute_uri()`, `signature = request.headers.get("X-Twilio-Signature", "")`, and `params = request.POST.dict() if request.method == "POST" else {}`.
- **Note on `params`**: `request.POST` is populated only for form-encoded bodies. Twilio signs form-encoded posts, so this matches — but a JSON-bodied POST would validate against an empty param dict (i.e. the URL alone), which is why the recording/SMS-status callbacks must stay form-encoded.

#### `verify_telnyx_webhook(request)` — `auth.py:77`

- **Key**: `settings.TELNYX["PUBLIC_KEY"]` (base64, from the Telnyx portal).
- **Headers**: `telnyx-signature-ed25519` (base64 signature) + `telnyx-timestamp` (unix seconds).
- **Missing key/signature/timestamp** → `True` in DEBUG, `False` in production.
- **Signed payload** (`auth.py:97`): `f"{timestamp}|".encode("utf-8") + request.body` — the raw body bytes, not the parsed data.
- **Verification**: `Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(base64.b64decode(signature), signed)`.
- **No timestamp freshness/tolerance check.** The timestamp is consumed only as signature input; there is no comparison against `now()`. A captured, validly-signed Telnyx webhook therefore replays indefinitely. This is the one place where the "timestamp check" implied by the header set is not actually enforced — worth flagging to the team, since Telnyx's own guidance is a ±5 min window.

#### `verify_function_token(request)` — `auth.py:107`

- **Expected**: `settings.RETELL["FUNCTION_TOKEN"]`. Unset → `True` in DEBUG, `False` in production.
- **Header format**: `Authorization: Bearer <token>`. Parsed as `auth.replace("Bearer ", "").strip()` (`auth.py:120`) — a `replace` rather than a prefix strip, so the scheme substring is removed wherever it occurs.
- **Compare**: `hmac.compare_digest(provided, expected)` — constant-time.
- This is a **single shared secret across all tenants**; it carries no tenant identity, which is why the `fn_*` views cannot tenant-scope their lookups (see §4).

---

### 4. View-by-view internals

#### Health

**`health(request)` — `views.py:97`** · `@api_view(["GET"])`, `AllowAny`. Returns `{"status": "ok"}` / 200. No I/O.

**`health_workers(request)` — `views.py:103`** · `@api_view(["GET"])`, `AllowAny`.
- If `settings.CELERY_ENABLED` is False → `{"healthy": True, "celery_enabled": False, "workers": []}` / 200 (eager dev mode counts as healthy since work still runs inline).
- Else `celery_app.control.inspect(timeout=2.0).ping()`. Exception → `{"healthy": False, "celery_enabled": True, "workers": [], "error": str(exc)}` / **503**.
- Else `workers = list(pong.keys())`; `healthy = bool(workers)`; 200 if any worker answered, **503** otherwise.
- Unauthenticated and it broadcasts worker hostnames — fine behind a private LB, exposed if the path is publicly routable.

#### Intake

**`_resolve_intake_tenant(request)` — `views.py:75`** · Order: `request.data["tenant"]` or `request.query_params["tenant"]` → `tenant_by_slug(slug)`; else, if `request.user.is_authenticated`, `tenant_for_user(request.user)`; else `None`. The single-tenant dev fallback was deliberately removed (docstring `views.py:79-82`). Note a **stale docstring** on `leads_intake` itself (`views.py:144-146`) still advertises "else the only tenant if exactly one exists (dev)" — the code no longer does this.

**`leads_intake(request)` — `views.py:141`** · `@api_view(["POST"])`, `AllowAny`, `@throttle_classes([IntakeTenantThrottle])`.
1. `_resolve_intake_tenant` → `None` yields `{"error": "unknown tenant"}` / **400**.
2. `IntakeSerializer(data=request.data).is_valid(raise_exception=True)` → **400** with DRF field errors on failure.
3. `normalize_phone(data["phone"])` → falsy yields `{"error": "invalid phone number"}` / **400**.
4. **Dedupe**: `find_recent_duplicate(phone, within_hours=24, tenant=tenant)`. Hit → `{"lead": LeadSummarySerializer(...), "deduped": True}` / **200** (not 201). This is the endpoint's idempotency window — 24h, per tenant, keyed on normalized phone.
5. **Suppression**: `SuppressedNumber.is_suppressed(phone, tenant=tenant)` (`crm/models.py:268`, SHA-256 of the phone).
6. **DB write**: `Lead.objects.create(...)` with `tenant`, `first_name`, `last_name`, `phone`, `email=normalize_email(...)`, `service_interest`, `message`, `lead_source=data["lead_source"] or "website_form"`, `source_page`, `property_id`, `listing_url`, `utm_source`, `utm_campaign`, `timezone=infer_timezone(phone) or ""`. When suppressed: all three consents forced `False`, `is_dnc=True`, `status="dnc"` — "DNC-from-birth", uncallable.
7. Suppressed → early return `{"lead": ..., "call": {"started": False, "reason": "number is on the suppression list"}}` / **201**.
8. **Side effect**: if `data["call_now"]` → `trigger_outbound_call(lead, call_type="qualify")` (`crm/services/retell.py:47`) — routes to Twilio/Telnyx/Retell per `settings.VOICE["PROVIDER"]`, gated by `can_call()`, creates a `CallLog`, increments `lead.call_attempts`, sets `lead.status="calling"`. Returns `{"started": bool, "reason": str, "call_id"?: str}`.
9. `{"lead": LeadSummarySerializer(lead).data, "call": call_result}` / **201**. `call_result` defaults to `{"started": False, "reason": "call_now disabled"}`.

Note steps 4-8 are **not** in a transaction; a create-then-dial race between two concurrent intakes for the same number can slip past the dedupe check.

#### Calls

**`calls_start(request)` — `views.py:215`** · `@api_view(["POST"])`, `IsAuthenticated`.
- Body: `lead_id` (int), `call_type` (str, default `"qualify"`).
- `require_tenant(request)`, then `Lead.objects.filter(id=lead_id, tenant=tenant).first()` — tenant-scoped, so a cross-tenant id is a **404** `{"error": "lead not found"}`, not a 403 (no existence leak).
- `trigger_outbound_call(lead, call_type=call_type)` → **200** if `result["started"]`, else **409 Conflict** with the same body (`{"started": False, "reason": ...}`). Consent/quiet-hours/DNC refusals surface as 409.

#### Retell post-call webhook

**`retell_webhook(request)` — `views.py:231`** · `@api_view(["POST"])`, **no `@permission_classes`** → `AllowAny`; guarded solely by `verify_retell_webhook` → **401** `{"error": "invalid signature"}`.
1. `event = payload.get("event")`; anything other than `"call_analyzed"` → `{"received": event}` / **200** (acks `call_started`/`call_ended` without work).
2. Identity from `call["metadata"]`: `lead_id`, `tenant_id`. Queryset `Lead.objects.filter(id=lead_id)`, **additionally** `.filter(tenant_id=tenant_id)` only when `tenant_id` is truthy — a payload omitting `tenant_id` resolves the lead globally. Miss → logged warning + **404**.
3. `disposition = (collected.get("disposition") or _infer_disposition(analysis)).strip()` where `collected = analysis["custom_analysis_data"]`.
4. **Idempotent write**: `CallLog.objects.update_or_create(retell_call_id=call_id, defaults={...})` (`views.py:264`) — keyed on `call_id`, so redeliveries update rather than duplicate. Defaults: `tenant=lead.tenant`, `lead`, `provider="retell"`, `status=call.get("call_status", "ended")`, `disposition` (**only if in `dict(Disposition.choices)`**, else `""`), `transcript`, `summary=analysis["call_summary"]`, `recording_url`, `collected_fields=collected`, `sentiment=analysis["user_sentiment"]`, `duration_seconds=call["duration_ms"] // 1000` (None when absent).
5. `_apply_collected_to_lead(lead, collected)` (`views.py:550`): copies `target_locations`, `property_type`, `timeline`, `financing_status` truncated to `[:255]`; `budget_min`/`budget_max` cast to `int` only when the raw value `isinstance(raw, (int, float))` or is an all-digit string.
6. `score_lead(disposition=..., collected=...)` → assigns `lead.urgency_score`, `lead.status`, `lead.next_action`; `lead.disposition` set only when the value is a valid choice. `lead.save()` (full save).
7. **Side effect**: `_post_call_messaging(lead, disposition)` (`views.py:567`) —
   - `Disposition.BOOKED` → `notify_booking(appt, kind="confirmation")` on `lead.appointments.order_by("-created_at").first()` (SMS + email).
   - `Disposition.NO_ANSWER` → `schedule_retry(lead.id, (lead.call_attempts or 1) + 1)`.
   - `QUALIFIED_MANUAL` / `NOT_READY` / `CALLBACK` → `send_sms_task(lead.id, Message.Kind.FOLLOWUP, {"first_name", "next_step": lead.next_action, "booking_url": settings_booking_url()})`.
   - `settings_booking_url()` (`views.py:584`) = `f"{settings.PUBLIC_BASE_URL}/book"`.
   - Steps 4-7 are **not** transactional and the messaging is unconditional on redelivery: a replayed `call_analyzed` re-fires the confirmation SMS/email even though the `CallLog` upsert itself is idempotent.
8. `{"ok": True, "lead_id": ..., "score": ..., "disposition": ...}` / **200**.

**`_infer_disposition(analysis)` — `views.py:543`**: `Disposition.NO_ANSWER` when `analysis.get("call_successful") is False`, else `Disposition.QUALIFIED_MANUAL`.

#### Telnyx call-events webhook

**`telnyx_webhook(request)` — `views.py:306`** · `AllowAny` + `verify_telnyx_webhook` → **401** on bad signature.
- Payload shape `{"data": {"event_type", "payload": {...}}}`; `call_id = payload.get("call_sid") or payload.get("call_control_id")`.
- **`call.hangup`**: finds `CallLog` by `retell_call_id=f"telnyx:{call_id}"`, `.exclude(status__in=["ended", "no_answer", "failed"])` (this exclusion is the idempotency guard — a redelivered hangup no-ops). If `not call.transcript` → `mark_no_answer(call)` (relay never connected ⇒ nobody picked up; triggers the 2h retry, max 2). Else `call.status = "ended"`, `save(update_fields=["status"])`.
- **`call.recording.saved`**: `_handle_recording_saved("telnyx", request, payload)`.
- Always `{"received": event}` / **200**.
- Transcript + scoring for this provider are written by the relay (`voice/postcall.save_call`), not here.

#### Recording + SMS-status plumbing

**`_handle_recording_saved(provider, request, payload=None)` — `views.py:342`** · Not a view.
- Reconciles on **our own** `call_sid` / `lead_id` **query params** (stamped onto the callback URL by `voice/recording.py:_callback_url`), never the carrier's body ids — Telnyx exposes two different ids for one call. No `call_sid` → silent return.
- `find_call_log(provider, call_sid, lead_id=lead_id)`; miss → warning + return (never raises).
- **twilio**: `recording_url = request.data.get("RecordingUrl", "")`; `tenancy.twilio_creds(call_log.tenant)` → `store_recording(call_log, recording_url + ".mp3", auth=(account_sid, auth_token))`.
- **telnyx**: URL from `payload["recording_urls"]["mp3"]` → `payload["public_recording_urls"]["mp3"]` → `payload["recording_url"]`. `store_recording(call_log, recording_url)` with **no auth header** — the mp3 URL is a pre-signed S3 URL and a Bearer header makes S3 400 on conflicting auth (`views.py:374-376`).

**`_SMS_TERMINAL_STATUSES` — `views.py:380`**: `("delivered", "undelivered", "failed", "sent")`.

**`_apply_sms_status(provider_sid, sms_status)` — `views.py:383`**: lowercases; no-ops unless both `provider_sid` truthy and status in the terminal tuple. `Message.objects.filter(provider_sid=provider_sid).update(status=sms_status)` — **not tenant-scoped** (the sid is the carrier's global key). Zero rows → `logger.info` only, never an error, so a webhook for another environment's message can't 500 us.

**`sms_status_webhook_twilio` — `views.py:398`** · `AllowAny` + `verify_twilio_webhook` → 401. Reads `MessageSid`, `MessageStatus`. → `{"received": True}` / 200.

**`sms_status_webhook_telnyx` — `views.py:409`** · `AllowAny` + `verify_telnyx_webhook` → 401. Reads `data["payload"]["id"]`, `data["payload"]["status"]`. Telnyx's terminal statuses map 1:1 onto ours, so no translation table. → `{"received": event_type}` / 200.

**`recording_webhook_twilio` — `views.py:424`** · `AllowAny` + `verify_twilio_webhook` → 401. Acts only when `request.data.get("RecordingStatus", "completed") == "completed"`. → `{"received": True}` / 200.

**`recording_webhook_telnyx` — `views.py:435`** · `AllowAny` + `verify_telnyx_webhook` → 401. Rather than parse the drifting callback payload, it re-uses the verified pull path: enqueues `fetch_telnyx_recording_task.apply_async(args=(call_sid,), kwargs={"lead_id": lead_id, "timeout_s": 15}, task_id=f"fetch-recording:telnyx:{call_sid}")`. The deterministic `task_id` **dedupes** against the relay's redundant post-hangup poll; whichever runs first wins and the other no-ops on `recording_file`. Dispatched to a worker specifically because the poll can take 15s and a slow webhook response invites carrier retries. → `{"received": True}` / 200.

**`call_recording(request, pk)` — `views.py:459`** · `@api_view(["GET"])`, `IsAuthenticated`.
- `require_tenant`, `CallLog.objects.filter(pk=pk, tenant=tenant).first()`. Missing call *or* missing `recording_file` → `{"error": "no recording available"}` / **404**.
- Range parsing: `re.fullmatch(r"bytes=(\d*)-(\d*)", request.META.get("HTTP_RANGE", "").strip())`. Only a well-formed **single** range with an explicit start is honored; anything else falls through to the full 200.
- Valid range: `end = min(int(group(2)), size - 1)` or `size - 1`; `start >= size or start > end` → **416** with `Content-Range: bytes */{size}`. Otherwise seek/read → **206**, `content_type="audio/mpeg"`, headers `Content-Range: bytes {start}-{end}/{size}`, `Content-Length`, `Accept-Ranges: bytes`.
- Full response: `FileResponse(..., content_type="audio/mpeg")` + `Accept-Ranges: bytes` / **200**.
- The 206 path reads the whole slice into memory before responding; a client sending `bytes=0-` gets a `HttpResponse`-buffered full file rather than the streaming `FileResponse`.

#### Voice sample TeXML

**`_start_sample_recording(call_sid)` — `views.py:500`**: best-effort `POST https://api.telnyx.com/v2/texml/Accounts/{ACCOUNT_SID}/Calls/{call_sid}/Recordings.json` with `Authorization: Bearer {TELNYX.API_KEY}`, body `{"RecordingChannels": "single"}`, `timeout=10`. No-ops unless both `API_KEY` and `ACCOUNT_SID` are configured. All exceptions swallowed + logged.

**`sample_twiml(request)` — `views.py:524`** · `@api_view(["GET", "POST"])`, `AllowAny`, **no signature verification of any kind**.
- Params: `voice` (GET), `text` (GET, default `"Hello."`), `call_sid` (`request.GET["call_sid"]` or `request.POST["CallSid"]`).
- `text` is sanitized by replacing `&`→`and` and stripping `<`, `>`, `"`→`'`. `voice` is **interpolated into the XML attribute unsanitized** (`views.py:538`) — a `voice` value containing `"` breaks out of the attribute.
- **Side effect**: any `call_sid` present triggers `_start_sample_recording` → an authenticated outbound POST to Telnyx. Since the endpoint is unsigned and public, this is an unauthenticated trigger for a Telnyx API call with a caller-chosen `call_sid`.
- Returns raw `HttpResponse(xml, content_type="text/xml")` / 200. Called at the moment Telnyx fetches the TeXML — the one point where the call is known to be genuinely answered, which is why recording is armed here rather than from the calling script.

#### Custom-function endpoints (called mid-call)

All six: `@api_view(["POST"])`, **no `@permission_classes`** (→ `AllowAny`), gated by `verify_function_token` → **401** `{"error": "unauthorized"}`. All return **200** even on failure, with a spoken `response` string — the agent must always have something to say, so errors are conversational rather than HTTP.

**`_function_args(request)` — `views.py:914`**: accepts Retell's `{"call": {...}, "name": ..., "args": {...}}` or a flat body (for curl). Backfills `lead_id` from `call["retell_llm_dynamic_variables"]["lead_id"]` or `call["metadata"]["lead_id"]`, and `phone`/`name`/`email`/`summary` from dynamic variables when the LLM omitted them.

**`_resolve_lead(args, *, create=False)` — `views.py:813`**: `lead_id` lookup first, then `normalize_phone(args["phone"])` → `Lead.objects.filter(phone=e164).order_by("-created_at").first()`. With `create=True` and no match, creates a lead with `lead_source="manual"`, `timezone=infer_timezone(e164) or ""`, `voice_consent=True` ("they are live on a call"). **Neither branch filters by tenant, and the created lead has no `tenant` set** — a consequence of the function token being a single global secret with no tenant identity.

**`fn_check_availability` — `views.py:592`** · args `phone`/`lead_id`, `date` (`YYYY-MM-DD`), `time`, optional `event_type`.
- `tz = lead.timezone or "America/New_York"`; `event_type = args["event_type"] or _event_type_for_lead(lead)`.
- **Case A** (date + time): `scheduling.is_free(event_type, f"{date}T{hm}:00", tz, tenant=tenant)` → `{"available": True, "response": "Yes, {when} is available. Shall I book it?", "slots": [requested]}`. Taken → same-day openings via `_day_slots`, else next 10 days `limit=4`.
- **Case B** (date only): all that day's openings (`_day_slots`, `limit=16`), else next 10 days `limit=4`.
- **Case C** (neither): `get_slots(..., now → now+10d, limit=3)`.
- Blanket `except Exception` → `{"response": "I'm having trouble checking the calendar right now. Let me have the team follow up with available times."}` / **200**.

**`fn_book_appointment` — `views.py:656`** · args `name`, `email`, `phone`, `summary`, `date`, `time`/`start_time`, `event_type`.
- `_resolve_lead(args, create=True)`; no lead → `{"response": "Before I book this, could you confirm the best phone number to reach you?"}`.
- `_compose_start_iso(args)` (`views.py:855`) → none → `{"response": "Sure — what date and time would you like me to book?"}`.
- `booking.book_for_lead(lead=, start=, event_type=, tz=, first_name=, last_name=, email=normalize_email(...), summary=)` — the same helper the live-voice tool uses: persists confirmed name/email/summary, conflict-checks, books, marks lead booked.
- `scheduling.BookingError` → logged at info + `{"response": "That time isn't available anymore. Could we try another slot?"}`. Any other exception → `{"response": "That time didn't go through. Could we try another slot?"}`. Both **200**.
- Success → `{"response": "You're booked for {label}. You'll get a confirmation by text and email.", "appointment_id": appt.id}`.

**`fn_appointment_booking` — `views.py:742`** · args `phone`. The agent's confirmation step immediately after `book_appointment_cal`. No lead → `{"response": "Noted."}`. **Side effect**: `notify_booking(appt, kind="confirmation")` on the newest appointment. Sets `lead.status="booked"`, `lead.disposition=Disposition.BOOKED`, `save(update_fields=["status", "disposition", "updated_at"])`. → `{"response": "Your appointment is confirmed — a confirmation is on its way."}`. **Not idempotent** — each call re-fires the confirmation SMS+email.

**`fn_send_notification` — `views.py:769`** · args `phone`, and chat text from the first truthy of `chat` / `summary` / `notification` / `message`. `_resolve_lead(args, create=True)`. **DB write**: `CallLog.objects.create(tenant=getattr(lead, "tenant", None), lead=lead, call_type="notification", status="ended", summary=str(chat)[:5000])`. → `{"response": "Notification sent."}`.

**`fn_log_callback` — `views.py:712`** · args `lead_id`, `callback_datetime`, `reason`. Looks up **by `lead_id` only** (`Lead.objects.filter(id=args.get("lead_id"))`, no phone fallback, no tenant filter) — miss → `{"response": "Noted."}`. Sets `callback_datetime`, `next_action=f"callback: {reason or 'requested'}"`, `status="callback"`, `disposition=Disposition.CALLBACK`, full `save()`. → `{"response": "Got it, we'll call you back then."}`.

**`fn_mark_dnc` — `views.py:729`** · args `phone`/`lead_id`, `reason`. `revoke_all(lead, source="call", note=reason)` (`crm/utils/consent.py:61`) → sets `is_dnc=True`, clears all three consents, `status="dnc"`, writes a `Consent` audit row. Always → `{"response": "Understood — I've removed you from our contact list."}` / 200, even when no lead matched.

**Helpers**: `_event_type_for_lead` (`views.py:788`) maps `ServiceInterest`→`EventType` (BUYING→BUYER, SELLING→SELLER, RENTAL→RENTAL, INVESTOR→INVESTOR, MORTGAGE→MORTGAGE, FORECLOSURE→FORECLOSURE, default `EventType.GENERAL`; `None` lead → GENERAL). `_split_name` (`views.py:806`). `_norm_time` (`views.py:844`) accepts `%H:%M`, `%I:%M %p`, `%I:%M%p`, `%I %p`, `%I%p` → `"HH:MM"`. `_pretty_date` (`views.py:866`) `'2026-06-22'`→`'Monday, Jun 22'`. `_day_slots` (`views.py:874`) builds a 00:00–23:59 window in `ZoneInfo(tz)` (falling back to `America/New_York` on a bad tz), `limit=16`. `_fmt_time` (`views.py:891`) `'11:00 AM'` with `lstrip("0")` for OS portability. `_slots_response` (`views.py:896`) → `{"available", "response", "slots": [iso]}`; empty → `{"available": False, "response": "I don't see open slots soon. I can have the team reach out with more options."}`; same-day slot lists are spoken as times only, multi-day as `"Monday Jun 22 at 2:00 PM"`.

#### Messages

**`messages_send(request)` — `views.py:941`** · `@api_view(["POST"])`, `AllowAny` + `verify_twilio_webhook` → **401**.
- Despite the URL (`/api/messages/send`) and the module docstring's "send an SMS", this is really the **inbound Twilio carrier webhook** (`views.py:942`).
- `Lead.objects.filter(id=data.get("lead_id")).first()` — **no tenant scoping**; miss → **404**.
- **Opt-out first**: `str(data.get("inbound_body", "")).strip().upper() in {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL"}` → `revoke_all(lead, source="sms-stop")` → `{"ok": True, "dnc": True}` / 200. Handled regardless of any requested template.
- Else **side effect**: `send_sms_task(lead.id, data.get("kind", Message.Kind.FOLLOWUP), data.get("ctx", {"first_name": lead.first_name}), data.get("appointment_id"))` → `{"ok": True}` / 200.

#### Frontend read/action API

**`LeadListView(generics.ListAPIView)` — `views.py:965`** · `LeadListSerializer`, `IsAuthenticated`, paginated (25).
- `get_queryset` (`views.py:970`): base `Lead.objects.filter(tenant=require_tenant(self.request)).order_by("-created_at")`.
- **Archive filter first** (`views.py:974`): `?archived=1|true` shows **only** archived; otherwise `is_archived=False`. Archived leads are hidden by default.
- Exact-match filters: `?status=`, `?service_interest=`, `?urgency_score=`.
- `?search=` → `Q(first_name__icontains) | Q(last_name__icontains) | Q(phone__icontains) | Q(email__icontains)`.
- Invalid `status`/`service_interest`/`urgency_score` values are passed straight to `filter()` — a non-choice string yields an empty page, not a 400.
- Query params `?page=` (and DRF's default `PageNumberPagination`, no client-settable page size).

**`LeadDetailView(generics.RetrieveDestroyAPIView)` — `views.py:995`** · `LeadDetailSerializer`, `IsAuthenticated`. Queryset `Lead.objects.filter(tenant=require_tenant(self.request))` — tenant-scoped, cross-tenant → 404.
- **`perform_destroy`** (`views.py:1009`) — DELETE **archives, never deletes**: writes `audit.log("lead.archive", request=, tenant=, target_type="lead", target_id=, phone=)`, then `is_archived=True`, `archived_at=timezone.now()`, `next_retry_at=None` (cancels pending auto-retry), `callback_datetime=None` (cancels scheduled callback), `save(update_fields=[...])`. **204**. Consent/DNC/audit history fully preserved. Note the audit row records the raw `phone`.
- The detail view serializes nested `calls`/`appointments`/`messages` without `prefetch_related` — three extra queries per lead fetch.

**`lead_restore(request, pk)` — `views.py:1026`** · POST, `IsAuthenticated`. `Lead.objects.filter(pk=pk, tenant=tenant, is_archived=True).first()` — miss → `{"error": "archived lead not found", "code": "not_found"}` / **404**. Sets `is_archived=False`, `archived_at=None`. `audit.log("lead.restore", ...)`. Returns full `LeadDetailSerializer` / 200. DNC/consent untouched (archive never modified it).

**`lead_purge(request, pk)` — `views.py:1047`** · POST, `IsAuthenticated`. **Permanent**, cascades calls/appointments/messages/consents at the DB level.
1. Tenant-scoped lookup → **404** `{"error": "lead not found", "code": "not_found"}`.
2. **Typed confirmation**: `(request.data or {}).get("confirm", "") != lead.phone` → `{"error": "confirmation mismatch — send the lead's exact phone number as `confirm`", "code": "confirmation_required"}` / **400**. Guards against a stray click.
3. **Suppression written FIRST** (`views.py:1066`): if `lead.is_dnc and lead.phone_hash` → `SuppressedNumber.objects.get_or_create(tenant=tenant, phone_hash=lead.phone_hash, defaults={"reason": "purged DNC lead"})`. This ordering is the point — purging can never launder a do-not-contact number back into callability.
4. `audit.log("lead.purge", ..., was_dnc=lead.is_dnc)`, then `lead.delete()` → **204** empty.

**`lead_call(request, pk)` — `views.py:1081`** · POST, `IsAuthenticated`. Tenant-scoped lookup → 404. `trigger_outbound_call(lead, call_type=request.data.get("call_type", "re-engage"))` — note the default differs from `calls_start`'s `"qualify"`. **200** / **409** on `started`.

**`lead_dnc(request, pk)` — `views.py:1093`** · POST, `IsAuthenticated`. Body `reason`. Tenant-scoped → 404. `revoke_all(lead, source="dashboard", note=reason)` + `audit.log("lead.dnc", ...)` → `{"ok": True, "is_dnc": True}` / 200.

**`lead_script(request, pk)` — `views.py:1107`** · `@api_view(["GET", "PATCH"])`, `IsAuthenticated`. Tenant-scoped → 404.
- PATCH: body is `request.data["script"]` or the whole body; `voice.script._normalize(body if isinstance(body, dict) else {})` — a non-dict silently normalizes an empty dict rather than 400ing. Sets `call_script`, `call_script_updated_at=timezone.now()`.
- Both methods return `{"script": lead.call_script or {}, "updated_at": iso|None}` / 200. The draft is snapshotted onto the `CallLog` at dial time and injected into the live agent.

**`lead_script_generate(request, pk)` — `views.py:1130`** · POST, `IsAuthenticated`. Tenant-scoped → 404. `generate_call_script(lead, tenant=lead.tenant)` (LLM call, **synchronous/inline**), persists, → `{"script": ..., "updated_at": iso}` / 200. No error handling around the generation call.

**`lead_send_message(request, pk)` — `views.py:1146`** · POST, `IsAuthenticated`. Body: `channel` (`"sms"`|`"email"`, default `"sms"`), `body` (required), `subject` (email only, default `"A message from our team"`).
- Tenant-scoped → 404. Empty `body` → `{"error": "Message body is required."}` / **400**.
- **Consent gate**: `can_email(lead)` / `can_sms(lead)` (`crm/utils/consent.py:50`/`:30`) → refusal returns `{"error": reason}` / **409** with the human reason (e.g. `"no email consent on record"`, `"lead marked do-not-contact"`).
- **Side effects**: `send_email(lead, kind=Message.Kind.MANUAL, subject=, body=)` or `send_sms(lead, kind=Message.Kind.MANUAL, body=)` — both **synchronous**, not enqueued. Then `usage.record(lead.tenant, "email"|"sms", 1)`.
- Returns `MessageSerializer(msg).data`, **201** normally or **502 Bad Gateway** when `msg.status == "failed"` (the Message row is persisted either way).

**`AppointmentListCreateView(generics.ListCreateAPIView)` — `views.py:1179`** · `AppointmentSerializer`, `IsAuthenticated`, paginated (25).
- `get_queryset`: `Appointment.objects.filter(tenant=require_tenant(...)).select_related("lead").order_by("-start_time")`; `?when=upcoming` → `start_time__gte=now`, `?when=past` → `start_time__lt=now`.
- **`create`** (`views.py:1197`) fully overrides `ListCreateAPIView.create` and **bypasses the serializer for input** — reads `request.data` directly:
  1. `Lead.objects.filter(id=request.data.get("lead_id"), tenant=tenant).first()` → **404**.
  2. `event_type = request.data.get("event_type") or _event_type_for_lead(lead)`.
  3. `scheduling.create_booking(lead=, start=request.data.get("start_time"), event_type=, tz=lead.timezone or "America/New_York", notes=request.data.get("notes", ""))`.
  4. `scheduling.BookingError` → `{"error": str(exc), "code": exc.code}` / **409**. `BookingError` (`crm/services/scheduling.py:22`) carries a machine-readable `code` (default `"booking_error"`) precisely so callers get a stable contract instead of string-matching the message.
  5. `lead.status="booked"`, `lead.disposition=Disposition.BOOKED`, `save(update_fields=["status", "disposition", "updated_at"])`.
  6. **Side effect**: `notify_booking(appt, kind="confirmation")`.
  7. `AppointmentSerializer(appt).data` / **201**.
  - Atomicity lives inside `create_booking` (`transaction.atomic` + `select_for_update`, `scheduling.py:299`), not in the view. A missing/invalid `start_time` surfaces as a `BookingError` 409 rather than a 400.

**`availability(request)` — `views.py:1337`** · GET, `IsAuthenticated`. Query: `lead_id` (optional), `event_type` (optional), `days` (default `7`), `limit` (default `12`). `tz` from the lead or `"America/New_York"`. `scheduling.get_slots(event_type, tz, now, now + timedelta(days=days), limit=, tenant=)` → `{"timezone", "event_type", "slots": [iso]}` / 200. `int()` on `days`/`limit` is unguarded — a non-numeric value raises `ValueError` → **500**.

**`metrics(request)` — `views.py:1354`** · GET, `IsAuthenticated`, tenant-scoped.
- Response: `total_leads`, `hot`, `warm`, `nurture`, `booked`, `contacted`, `calls_today`, `appointments_upcoming`, `conversion_pct`, `by_status` (dict keyed by every `LeadStatus` value), `by_score` (dict keyed by every `UrgencyScore` value).
- `contacted = leads.exclude(status=LeadStatus.NEW).count()`; `conversion = round((booked / total) * 100, 1) if total else 0.0`; `calls_today` filters `created_at__date=today`; `appointments_upcoming` filters `start_time__gte=now, status="booked"`.
- **N+1 by construction**: `by_status` and `by_score` are dict comprehensions issuing one `COUNT` per choice — 10 `LeadStatus` + 5 `UrgencyScore` = 15 queries, plus 5 more, per request. A single `.values(...).annotate(Count("id"))` per grouping would collapse this to two.

#### Calendar

**`_parse_range_param(value)` — `views.py:1444`**: `parse_datetime` → falls back to `parse_date` (`YYYY-MM-DD` → midnight) → `None`. Naive results are made aware with `timezone.get_current_timezone()`.

**`TaskListCreateView` — `views.py:1388`** · `TaskSerializer`, `IsAuthenticated`, paginated.
- `get_queryset`: `Task.objects.filter(tenant=require_tenant(...), user=self.request.user)` — **double-scoped** by tenant *and* user. With `?start=` and `?end=`: `Q(start__isnull=True) | Q(start__lt=end, start__gte=start - timedelta(days=1))` — undated tasks are always returned so a backlog stays visible; the `-1 day` slack catches multi-day spillover. Ordered `("start", "-created_at")`.
- `perform_create`: `serializer.save(tenant=require_tenant(self.request), user=self.request.user)` — `tenant`/`user` set server-side, never accepted from the client.

**`TaskDetailView(generics.RetrieveUpdateDestroyAPIView)` — `views.py:1408`** · GET/PUT/PATCH/DELETE, queryset scoped to tenant + `request.user`. Another user's task → 404.

**`TimeOffListCreateView` — `views.py:1419`** / **`TimeOffDetailView` — `views.py:1433`**: identical pattern with `TimeOffSerializer`, ordered `-start`, no range filter on list. TimeOff blocks scheduling availability (consumed by `scheduling._busy_intervals`).

**`calendar_feed(request)` — `views.py:1463`** · GET, `IsAuthenticated`.
- Query `start`/`end`; defaults `now - 14 days` → `now + 75 days`.
- Merges four sources into one `items` list, each item sharing `{kind, id, ref_id, title, subtitle, start, end, all_day, status}` with `id` namespaced (`f"appointment-{a.id}"`, `f"task-{t.id}"`, `f"timeoff-{o.id}"`, `f"google-{g.id}"`):
  - **`appointment`** — tenant-wide (not user-scoped), `start_time__gte=start, start_time__lt=end`, `select_related("lead")`. `title = a.get_event_type_display()`, `subtitle = a.lead.full_name or a.lead.phone`, `end = start_time + timedelta(minutes=scheduling.duration_minutes(a.event_type))`, `all_day: False`, plus `lead: a.lead_id`. Note `duration_minutes` is called **without `tenant=`**, so per-tenant `TenantConfig.event_durations` overrides (`scheduling.py:94`) are ignored here and the feed can render a different block length than the booking engine reserved.
  - **`task`** — tenant + user, same undated-inclusive `Q` as `TaskListCreateView`. `subtitle = t.notes[:80]`, `status = "done" if t.is_done else "open"`, plus `color`.
  - **`timeoff`** — tenant + user, overlap `start__lt=end, end__gt=start`. `title = o.reason or "Day off"`, `status: "off"`.
  - **`google`** — tenant + user, `start__lt=end` and `Q(end__gt=start) | Q(end__isnull=True, start__gte=start)`. `title = g.summary or "(no title)"`, `subtitle = g.location`, plus `url: g.html_link`.
- Returns `{"start", "end", "timezone": settings.TIME_ZONE, "items": [...]}` / 200. Unpaginated.

#### Google Calendar integration

**`google_status(request)` — `views.py:1554`** · GET, `IsAuthenticated`. `GoogleAccount.objects.filter(tenant=tenant, user=request.user).first()`. → `{"configured": google_calendar.is_configured(tenant), "connected": bool(account), "email", "sync_enabled", "last_synced": iso|None, "last_error", "event_count"}` / 200.

**`google_connect(request)` — `views.py:1571`** · POST, `IsAuthenticated`. Not configured → **503** with the "Paste your Google OAuth Client ID/Secret in Settings…" message. `google_calendar.authorization_url(request.user, tenant=tenant)`; `GoogleNotConfigured` → `{"error": str(exc), "code": exc.code}` / **503**. → `{"auth_url": url}`.

**`google_callback(request)` — `views.py:1590`** · GET, `AllowAny` — the OAuth redirect target, so it cannot require a bearer token.
- Query: `code`, `state`, `error`. Any of `error`, missing `code`, missing `state` → `redirect(f"{FRONTEND_BASE_URL}/calendar?google=error")`.
- Auth rests entirely on the **signed `state`**: `google_calendar.user_id_from_state(state)` → `get_user_model().objects.get(id=user_id)` → `tenant_for_user(user)` → `exchange_code(code=, state=, tenant=, user=)`.
- Then a best-effort first `sync_events(account)`; `GoogleSyncError` is swallowed (connected; retryable from the UI).
- Any exception in the whole block → `redirect(".../calendar?google=error")`. Success → `redirect(".../calendar?google=connected")`. Always a **302**, never JSON.

**`google_sync(request)` — `views.py:1623`** · POST, `IsAuthenticated`. No account → `{"error": "Google account not connected."}` / **400**. `GoogleSyncError`/`GoogleNotConfigured` → `{"error", "code"}` / **502**. → `{"ok": True, "imported": count, "last_synced": iso|None}`. Runs the sync **inline**, not on a worker.

**`google_disconnect(request)` — `views.py:1639`** · POST, `IsAuthenticated`. `google_calendar.disconnect(account)` if connected (removes connection + cached events). Always → `{"ok": True, "connected": False}` / 200 — idempotent.

#### Self-serve reschedule / cancel (public, token-gated — Part E-3)

All five are `@api_view` with **no `@permission_classes`** → `AllowAny`. The only credential is the `<uuid:token>` in the path, matched against `Appointment.reschedule_token`.

**`_get_appt_or_404(token)` — `views.py:1250`**: `Appointment.objects.select_related("lead").filter(reschedule_token=token).first()`. Not tenant-scoped — the UUID is the capability.

**`_mask_email(email)` — `views.py:1225`**: `"jahid@x.com"` → `"j****@x.com"`; non-email → `""`. **`_mask_phone(phone)` — `views.py:1232`**: `"•••• 1234"`.

**`_verify_identity(appt, data) — `views.py:1236`**: True if a provided `email` case-insensitively equals `lead.email`, **or** if the digits of a provided `phone` match `lead.phone`'s **last 4**. Deliberately light ("Light identity check"), but combined with `manage_detail` returning `phone_masked = "•••• {last4}"` (`views.py:1268`), the token holder is *handed* the exact value that satisfies the phone branch — so the check adds no entropy beyond possession of the token. Treat the reschedule token as the sole secret.

**`manage_detail(request, token)` — `views.py:1255`** · GET. No identity check. → `{"event_type", "event_type_display", "start_time": iso|None, "timezone", "status", "first_name", "email_masked", "phone_masked"}` / 200; miss → `{"error": "not found"}` / 404.

**`manage_verify(request, token)` — `views.py:1273`** · POST, body `email` and/or `phone`. → `{"verified": bool}` / **200** either way (a failed check is not a 403 here). Unthrottled beyond the global `anon: 60/min`.

**`manage_slots(request, token)` — `views.py:1282`** · GET. No identity check. `get_slots(appt.event_type, tz, now, now + timedelta(days=14), limit=12, tenant=appt.tenant)` → `{"timezone", "slots": [iso]}` / 200.

**`manage_reschedule(request, token)` — `views.py:1296`** · POST, body `start_time` (or `date`+`time` via `_compose_start_iso`) plus `email`/`phone`. `_verify_identity` failure → `{"error": "verification failed"}` / **403**. `scheduling.reschedule_booking(appt, new_start, tz)` — `BookingError` → `{"error", "code"}` / **409**. **Side effect**: `notify_booking(appt, kind="confirmation", email_kind="reschedule_confirm")`. → `AppointmentSerializer(appt).data` / 200.

**`manage_cancel(request, token)` — `views.py:1318`** · POST, body `email`/`phone`. `_verify_identity` failure → **403**. `scheduling.cancel_booking(appt)` (sets `status="cancelled"`, frees the slot). **Side effect**: `send_email_task(appt.lead.id, "cancelled", {"first_name", "event_type": appt.get_event_type_display()}, appt.id)`. → `{"ok": True, "status": "cancelled"}` / 200.

---

### 5. Serializers — `crm/serializers.py`

#### `IntakeSerializer(serializers.Serializer)` — `serializers.py:16`

Plain (non-model) serializer; validates the website/CRM lead payload. Every field is optional except `phone`.

| Field | Type | Required | Default |
|---|---|---|---|
| `first_name` | `CharField(allow_blank=True)` | no | `""` |
| `last_name` | `CharField(allow_blank=True)` | no | `""` |
| `phone` | `CharField()` | **yes** | — |
| `email` | `EmailField(allow_blank=True)` | no | `""` |
| `service_interest` | `ChoiceField(choices=ServiceInterest.choices)` | no | `ServiceInterest.GENERAL` |
| `message` | `CharField(allow_blank=True)` | no | `""` |
| `lead_source` | `CharField(allow_blank=True)` | no | `"website_form"` |
| `source_page` | `CharField(allow_blank=True)` | no | `""` |
| `property_id` | `CharField(allow_blank=True)` | no | `""` |
| `listing_url` | `CharField(allow_blank=True)` | no | `""` |
| `utm_source` | `CharField(allow_blank=True)` | no | `""` |
| `utm_campaign` | `CharField(allow_blank=True)` | no | `""` |
| `voice_consent` | `BooleanField` | no | `False` |
| `sms_consent` | `BooleanField` | no | `False` |
| `email_consent` | `BooleanField` | no | `False` |
| `call_now` | `BooleanField` | no | **`True`** |

- Consent defaults are `False` by design (spec §17): "we will NOT call without voice_consent" (`serializers.py:34`). But `call_now` defaults to **`True`** — a bare `{"phone": ...}` post attempts a dial, which then bounces off `can_call()`'s `voice_consent` gate and returns `{"started": False, "reason": "no voice consent on record"}`. The consent gate, not the serializer, is the actual chokepoint.
- No `validate_phone` here — phone normalization/rejection happens in the view via `normalize_phone` (`views.py:155`).
- The `tenant` slug read by `_resolve_intake_tenant` and `IntakeTenantThrottle` is **not** a serializer field; it's read straight off `request.data`/`query_params` and ignored by validation.

#### `LeadSummarySerializer(ModelSerializer)` — `serializers.py:43`

Model `Lead`. Fields: `id`, `first_name`, `last_name`, `phone`, `email`, `service_interest`, `status`, `urgency_score`, `disposition`, `voice_consent`, `sms_consent`, `is_dnc`, `created_at`. No declared overrides, no `read_only_fields` — used **output-only** (intake responses).

#### `LeadListSerializer(ModelSerializer)` — `serializers.py:55`

Model `Lead`. Row data for the leads table. Declared read-only extras:
- `full_name = CharField(read_only=True)` — the `Lead.full_name` property.
- `service_interest_display = CharField(source="get_service_interest_display", read_only=True)`
- `status_display = CharField(source="get_status_display", read_only=True)`

Fields: `id`, `full_name`, `first_name`, `last_name`, `phone`, `email`, `service_interest`, `service_interest_display`, `status`, `status_display`, `urgency_score`, `disposition`, `next_action`, `is_dnc`, `voice_consent`, `sms_consent`, `target_locations`, `call_attempts`, `is_archived`, `created_at`.

#### `CallLogSerializer(ModelSerializer)` — `serializers.py:72`

Model `CallLog`. Nested (many, read-only) under `LeadDetailSerializer.calls`.
- `disposition_display = CharField(source="get_disposition_display", read_only=True)`
- `has_recording = SerializerMethodField()` → `get_has_recording` (`serializers.py:85`) returns `bool(obj.recording_file)` — exposes recording presence without leaking the storage path.

Fields: `id`, `retell_call_id`, `provider`, `call_type`, `status`, `disposition`, `disposition_display`, `summary`, `transcript`, `recording_url`, `has_recording`, `recording_status`, `direction`, `sentiment`, `duration_seconds`, `script`, `created_at`, `ended_at`.

Note `transcript` (full call text) and `recording_url` (the raw carrier URL) are both serialized in full on every lead-detail fetch.

#### `AppointmentSerializer(ModelSerializer)` — `serializers.py:89`

Model `Appointment`. Used for both read and the `AppointmentListCreateView` list; `create` bypasses it for input.
- `event_type_display = CharField(source="get_event_type_display", read_only=True)`
- `lead_name = CharField(source="lead.full_name", read_only=True)`
- `lead_phone = CharField(source="lead.phone", read_only=True)`

Fields: `id`, `lead` (writable PK relation), `lead_name`, `lead_phone`, `event_type`, `event_type_display`, `start_time`, `timezone`, `status`, `notes`, `meet_link`, `is_test`, `created_at`. `reschedule_token` is **not** exposed — correct, since it is the manage-page capability.

#### `MessageSerializer(ModelSerializer)` — `serializers.py:102`

Model `Message`. Nested read-only under `LeadDetailSerializer.messages`; also the response body of `lead_send_message`.
- `kind_display = CharField(source="get_kind_display", read_only=True)`

Fields: `id`, `channel`, `kind`, `kind_display`, `destination`, `body`, `status`, `created_at`. `provider_sid` is deliberately not exposed.

#### `LeadDetailSerializer(ModelSerializer)` — `serializers.py:113`

Model `Lead`. Full record with **three nested relations**, all `many=True, read_only=True`:
- `calls = CallLogSerializer(...)`, `appointments = AppointmentSerializer(...)`, `messages = MessageSerializer(...)`
- Plus `full_name`, `service_interest_display`, `status_display` as above.

Fields: `id`, `full_name`, `first_name`, `last_name`, `phone`, `email`, `service_interest`, `service_interest_display`, `message`, `lead_source`, `source_page`, `property_id`, `listing_url`, `target_locations`, `property_type`, `budget_min`, `budget_max`, `timeline`, `financing_status`, `voice_consent`, `sms_consent`, `email_consent`, `is_dnc`, `status`, `status_display`, `urgency_score`, `disposition`, `next_action`, `callback_datetime`, `timezone`, `call_attempts`, `next_retry_at`, `call_script`, `call_script_updated_at`, `is_archived`, `archived_at`, `created_at`, `updated_at`, `calls`, `appointments`, `messages`.

No `read_only_fields` declared, but the view (`RetrieveDestroyAPIView`) exposes no write method, so it is effectively read-only. `phone_hash` is not serialized.

#### `TaskSerializer(ModelSerializer)` — `serializers.py:141`

Model `Task`. Docstring is explicit: "`tenant`/`user` are set server-side, never from the client" — and neither appears in `fields`, so they cannot be mass-assigned.

Fields: `id`, `title`, `notes`, `start`, `end`, `all_day`, `is_done`, `color`, `created_at`, `updated_at`. `read_only_fields = ("id", "created_at", "updated_at")`.

`validate(attrs)` (`serializers.py:152`): raises `ValidationError("end must be after start")` when `start and end and end < start`. Note **`<`**, so `end == start` is allowed (a zero-length task).

#### `TimeOffSerializer(ModelSerializer)` — `serializers.py:159`

Model `TimeOff`. Fields: `id`, `reason`, `start`, `end`, `all_day`, `created_at`. `read_only_fields = ("id", "created_at")`. Same tenant/user exclusion as `TaskSerializer`.

`validate(attrs)` (`serializers.py:167`): `"end must be after start"` when `start and end and end <= start`. Note **`<=`** here — unlike `TaskSerializer`, a zero-length day-off is rejected. The asymmetry is intentional-looking (a zero-length block would block nothing) but the two messages are identical, which may confuse clients.

Both validators only fire when *both* values are present; `Task.start`/`end` are nullable (undated backlog tasks), so a task with only an `end` passes.

---

### 6. Notable cross-cutting observations

- **`transaction.atomic` appears nowhere in `views.py`.** All booking atomicity is delegated to `scheduling.create_booking` / `reschedule_booking` (`transaction.atomic` + `select_for_update`, `scheduling.py:299`/`:353`). Multi-step view handlers (`leads_intake` create→dial, `retell_webhook` CallLog→Lead→messaging, `lead_purge` suppress→delete) are non-atomic; a mid-sequence failure leaves partial state. `lead_purge` is ordered so the *safe* side (writing `SuppressedNumber`) commits first.
- **Idempotency** is per-endpoint and inconsistent: strong in `retell_webhook` (`update_or_create` on `retell_call_id`), `telnyx_webhook` (status `exclude`), `recording_webhook_telnyx` (deterministic `task_id`), `leads_intake` (24h dedupe window), and `google_disconnect`. Absent in `fn_appointment_booking` and `retell_webhook`'s messaging tail — both re-fire confirmation SMS+email on redelivery.
- **Tenant scoping** is applied consistently across every `IsAuthenticated` view via `require_tenant` + a `filter(tenant=...)`, always yielding 404 (not 403) for cross-tenant ids. It is **absent by design** in the token-gated `fn_*` views, `messages_send`, and `_apply_sms_status`, because the function token and carrier sids carry no tenant identity. `_resolve_lead(create=True)` (`views.py:832`) therefore creates leads with **`tenant=NULL`**, and `fn_send_notification` propagates that null into `CallLog.tenant` — these rows are invisible to every tenant-scoped dashboard query. That's the sharpest structural gap in the layer: a per-tenant function token (or a `tenant_id` in Retell's `metadata`, which `retell_webhook` already reads at `views.py:249`) would close it.
- **Error-handling styles** split cleanly by audience: dashboard views return `{"error": ..., "code": ...}` with real HTTP codes (400/403/404/409/502/503); the mid-call `fn_*` views return **200 with a spoken `response` string** for every failure so the agent always has a line to say; carrier webhooks return 200 for unknown ids and log, so a foreign/replayed event never 500s.
- **Auth summary**: JWT bearer for dashboard, a single shared `Bearer` token for `fn_*`, per-provider signatures for webhooks, and a UUID path token for the manage pages. `sample_twiml` (`views.py:524`) is the sole write-triggering endpoint with **no** credential of any kind.
- Two items worth raising with the team beyond documentation: the missing **Telnyx timestamp-freshness check** (`auth.py:97` — replay window is unbounded) and the unauthenticated Telnyx API trigger in **`sample_twiml`** (`views.py:534`). Both are noted in context above.

---

## Backend — Tenants App: Auth, Settings, Admin & Sandbox API

The `tenants` app is the **second REST surface** of the backend. `config/urls.py:8-9` mounts it *before* `api.urls` at the same prefix:

```python
path("api/", include("tenants.urls")),
path("api/", include("api.urls")),
```

Django resolves top-to-bottom, so **`tenants.urls` wins any path collision**. In practice the two surfaces are disjoint: `tenants` owns `auth/*`, `settings/*`, `agent/test/*`, and `admin/*`; `api` owns leads/calls/webhooks/functions/calendar. Note `config/urls.py:7` also mounts Django's own admin site at `/admin/` (not `/api/admin/`), so there is no clash with `admin_views`. `config/urls.py:12-13` serves `MEDIA_URL` from `MEDIA_ROOT` only when `DEBUG` — relevant to `voice_sample` and KB uploads.

---

### 1. Endpoint index

All paths below are prefixed with `/api/`. "Auth" = the DRF `permission_classes` actually declared on the view. The project default is `AllowAny` (`config/settings.py:188`) with `JWTAuthentication` as the only authentication class (`config/settings.py:185-187`), so every non-public view here declares its permission explicitly.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `auth/signup` | `AllowAny` | Create user + tenant + config + subscription, return JWT pair |
| POST | `auth/login` | (simplejwt) | `{username,password}` → `{access,refresh}` |
| POST | `auth/refresh` | (simplejwt) | `{refresh}` → `{access}` |
| GET | `auth/me` | `IsAuthenticated` | Current user email, staff flag, tenant |
| GET/PATCH | `settings/agent` | `IsAuthenticated` | Agent name/business/prompt/greeting + both TTS voice ids |
| GET | `settings/voices` | `IsAuthenticated` | Curated voice catalog for both providers + active provider |
| GET | `settings/voices/<provider>/<voice_id>/sample` | `IsAuthenticated` | Stream pre-recorded real-carrier preview MP3 |
| GET/PATCH | `settings/telephony` | `IsAuthenticated` | Twilio creds (write-only) + masked status, optional live validation |
| GET/PATCH | `settings/scheduling` | `IsAuthenticated` | `timezone`, `open_hour`, `close_hour` |
| GET/PATCH | `settings/google` | `IsAuthenticated` | Per-tenant Google OAuth client id/secret + connection status |
| GET/POST | `settings/sheets` | `IsAuthenticated` | List / connect Google Sheet lead sources |
| DELETE | `settings/sheets/<int:pk>` | `IsAuthenticated` | Disconnect a sheet |
| POST | `settings/sheets/<int:pk>/sync` | `IsAuthenticated` | Force an immediate sheet import |
| GET/POST | `settings/knowledge` | `IsAuthenticated` | List KB sources / add URL or file upload |
| POST | `settings/knowledge/rebuild` | `IsAuthenticated` | Re-chunk + re-embed all of this tenant's sources |
| DELETE | `settings/knowledge/<int:pk>` | `IsAuthenticated` | Delete one KB source |
| POST | `agent/test/start` | `IsAuthenticated` | Open a sandbox agent session, return greeting |
| POST | `agent/test/turn` | `IsAuthenticated` | One text turn through the real agent brain |
| POST | `agent/test/end` | `IsAuthenticated` | Discard the sandbox session |
| GET | `admin/tenants` | `IsAdminUser` | Cross-tenant list with usage/limits |
| GET | `admin/tenants/<int:pk>` | `IsAdminUser` | One tenant's brief |
| POST | `admin/tenants/<int:pk>/suspend` | `IsAdminUser` | **Toggle** suspend ↔ active |
| GET | `admin/audit` | `IsAdminUser` | Last 200 audit entries, filterable |
| GET/PUT | `admin/openai-key` | `IsAdminUser` | Masked status / rotate the GLOBAL OpenAI key |

That is 24 routes across 21 `path()` entries (`tenants/urls.py:6-41`).

**Throttling** applies globally to all of them via `config/settings.py:191-195`: `AnonRateThrottle` at `60/min`, `UserRateThrottle` at `600/min` (a `public_write` scope of `20/min` is defined but not used by this app).

---

### 2. Auth — `tenants/auth_views.py`, `tenants/serializers.py`

#### `signup(request)` — `tenants/auth_views.py:12-32`
`@api_view(["POST"])`, `@permission_classes([AllowAny])`.

**Request:** `{"email": <EmailField>, "password": <str, min_length=8>, "business_name": <str, max 160>}` (`serializers.py:22-24`).

**Response 201:**
```json
{"access": "...", "refresh": "...",
 "user": {"email": "..."},
 "tenant": {"name": "...", "slug": "..."}}
```

**Steps:** validate via `SignupSerializer` → `s.save()` → `RefreshToken.for_user(user)` (`auth_views.py:18`) → `tenant_for_user(user)` → `audit.log("tenant.signup", request=request, tenant=tenant, actor=user, target_type="tenant", target_id=tenant.id if tenant else "")` (`auth_views.py:22-23`).

#### `SignupSerializer` — `serializers.py:21-59`
`validate_email` (`serializers.py:26-29`) rejects when a `User` exists with that **username *or* email**: `"An account with this email already exists."`

`create(self, data)` is `@transaction.atomic` (`serializers.py:31`) and seeds **four rows**:

1. **`User`** — `User.objects.create_user(username=data["email"], email=data["email"], password=data["password"])` (`serializers.py:33-35`). Email doubles as username; that's why `auth/login` takes `{username,password}`.
2. **`Tenant`** — `owner=user`, `name=business_name`, `slug=_unique_slug(business_name)` (`serializers.py:36-38`). Status defaults to `Tenant.Status.TRIAL` (`models.py:29`).
3. **`TenantMembership`** — `role=TenantMembership.Role.OWNER` (`serializers.py:39`).
4. **`TenantConfig`** — `business_name` plus a **seeded agent prompt** (`serializers.py:40-51`): reads `Path(settings.BASE_DIR) / "knowledge" / "agent_prompt_realestate.md"`, and if present does `re.sub(r"Jahid Khan", data["business_name"], p.read_text(encoding="utf-8"))` — the bundled real-estate template with the hardcoded broker name swapped for the signup's business name. If the file is missing, `prompt` stays `""`.
5. **`Subscription`** — `plan=Subscription.Plan.FREE`, `status=Subscription.Status.TRIALING`, `monthly_call_minutes=PLAN_LIMITS["free"]["call_minutes"]` (60), `monthly_sms=PLAN_LIMITS["free"]["sms"]` (50) (`serializers.py:52-58`).

Returns `user`.

`_unique_slug(name)` (`serializers.py:12-18`): `slugify(name) or "tenant"`, then appends `-2`, `-3`, … until unused. Note the loop starts at `i=1` and pre-increments, so the first collision yields `-2`.

#### `me(request)` — `auth_views.py:35-43`
`@api_view(["GET"])`, `@permission_classes([IsAuthenticated])`. Returns:
```json
{"email": "...", "is_staff": true|false,
 "tenant": {"name": "...", "slug": "..."} | null}
```
`tenant` is `null` when `tenant_for_user` finds nothing (e.g. a bare `createsuperuser` staff account) — this is the only tenant-scoped view in the app that tolerates a missing tenant instead of 403ing.

#### `MeSerializer` — `serializers.py:62-65`
Declares `email` (`source="user.email"`), `tenant_name`, `tenant_slug`. **Dead code** — `me()` builds its dict by hand and never imports this.

#### JWT
`auth/login` → `TokenObtainPairView`, `auth/refresh` → `TokenRefreshView`, both imported straight from `rest_framework_simplejwt.views` (`urls.py:2, 8-9`). Lifetimes are configured at `config/settings.py:200-203`:
```python
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=12),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
}
```
No rotation/blacklist settings — refresh tokens are reusable for their full 14 days.

#### `tenants/utils.py` (helpers used by nearly every view)
- `tenant_for_user(user) -> Tenant | None` (`utils.py:7-15`) — `None` for anonymous; else `user.owned_tenant` (the `OneToOneField` reverse from `Tenant.owner`), else `user.memberships.select_related("tenant").first().tenant`, else `None`. **Owner-first**, membership as fallback.
- `require_tenant(request) -> Tenant` (`utils.py:18-27`) — memoizes on `request._tenant`; raises DRF `PermissionDenied("No tenant for this account.")` → **HTTP 403** when there is no tenant.
- `tenant_by_slug(slug) -> Tenant | None` (`utils.py:30-31`) — filters `status__in=["trial", "active"]`, i.e. suspended tenants are invisible to slug lookup. Uses string literals rather than `Tenant.Status`.

---

### 3. `tenants/config_views.py` — per-tenant settings

Module contract (`config_views.py:1-5`): *"Secrets are write-only (never echoed): GET returns masked status; PATCH only updates a secret when a non-empty value is sent."*

`_config(request) -> TenantConfig` (`config_views.py:16-19`) — `require_tenant(request)` then `TenantConfig.objects.get_or_create(tenant=tenant)`. Every settings view goes through this, so a tenant missing its config row gets one lazily (with model defaults, *not* the signup-seeded prompt).

#### Storage & env-default merge model
Per-tenant config lives in `TenantConfig` rows; platform/env defaults live in `settings.VOICE`, `settings.TELNYX`, `settings.TWILIO`, `settings.GOOGLE_OAUTH`, `settings.SCHEDULING`. The merge is **not** done in these views — they read/write the DB row only. Resolution happens at use time in `voice/tenancy.py` (`config_for`, `greeting`, `twilio_creds`) and `crm/services/google_calendar.py:_cfg`. The pattern is: blank/null DB field → fall back to the env dict. `TenantConfig` documents each fallback inline: `open_hour`/`close_hour` fall back to `settings.SCHEDULING` (`models.py:86-89`), `min_lead_days` → `SCHED_MIN_LEAD_DAYS` (`models.py:92-93`), `max_booking_window_days` → 90 (`models.py:94-95`), Google creds → `settings.GOOGLE_OAUTH` (`models.py:108-109`).

The one thing these views *do* surface from env is **read-only status**: `active_provider` / `provider` from `dj.VOICE["PROVIDER"]`, Telnyx readiness from `dj.TELNYX`, and `public_base_configured` from `dj.VOICE["PUBLIC_BASE"]`.

#### `agent_settings(request)` — `config_views.py:43-51`
`@api_view(["GET", "PATCH"])`, `IsAuthenticated`.

Serializer `AgentConfigSerializer` (`config_views.py:24-40`), a `ModelSerializer` over `TenantConfig` with exactly these fields (`config_views.py:27-30`):
`agent_name`, `business_name`, `agent_prompt`, `welcome_greeting`, `tts_voice`, `telnyx_tts_voice`.

**Validation:**
- `validate_tts_voice` (`config_views.py:32-35`) — non-empty value must be in `VALID_IDS`, else `"Unknown voice id."`
- `validate_telnyx_tts_voice` (`config_views.py:37-40`) — must be in `TELNYX_VALID_IDS`, else `"Unknown voice id."`

Empty string passes both (the `if v and ...` guard), so a voice can be cleared.

**PATCH** is `partial=True` + `raise_exception=True`; response is the same serializer's data either way. Note: **`recording_disclosure` is a `TenantConfig` field (`models.py:73`) but is not exposed by this serializer** — it is spoken before every greeting (`voice/tenancy.py:80-85`) yet is only editable via Django admin, not this API.

#### `voices(request)` — `config_views.py:54-65`
`@api_view(["GET"])`, `IsAuthenticated`. Response:
```json
{"twilio": VOICES, "telnyx": TELNYX_VOICES,
 "active_provider": settings.VOICE.get("PROVIDER", "twilio")}
```
Purpose per docstring: drives *"which list + which TenantConfig field the Settings picker edits"*.

#### `voice_sample(request, provider, voice_id)` — `config_views.py:68-80`
`@api_view(["GET"])`, `IsAuthenticated`. The **preview mechanism**:

1. `VoiceSample.objects.filter(provider=provider, voice_id=voice_id).first()`.
2. Missing row **or** empty `audio_file` → `{"error": "no sample generated for this voice yet"}`, **404**.
3. Else `FileResponse(sample.audio_file.open("rb"), content_type="audio/mpeg")`.

The clips are **global, not per-tenant**, and are pre-recorded from *real carrier calls* — `models.py:269-272`: *"generated once via `generate_voice_samples` by placing a short real Twilio/Telnyx call and recording it, so the preview is byte-identical to what callers actually hear (not an approximation from an unrelated TTS engine)."* Since `VoiceSample` has no tenant scope, this endpoint is authenticated but not tenant-filtered — any signed-in user can fetch any sample, which is fine as the catalog is public-by-nature.

#### `_mask(s)` — `config_views.py:85-88`
```python
return s[:2] + "•" * max(0, len(s) - 6) + s[-4:] if len(s) > 6 else "•" * len(s)
```
Empty → `""`. ≤6 chars → all bullets. Otherwise first 2 + bullets + last 4.

#### `_twilio_status(cfg, validate=False)` — `config_views.py:91-119`
Builds the GET/PATCH payload for telephony:

| Field | Source |
|---|---|
| `configured` | `cfg.twilio_configured` (sid AND token AND from_number — `models.py:118-120`) |
| `from_number` | `cfg.twilio_from_number` |
| `account_sid_masked` | `_mask(cfg.twilio_account_sid)` |
| `valid` | `None` unless validated (see below) |
| `provider` | `dj.VOICE.get("PROVIDER", "twilio")` |
| `telnyx_configured` | `bool(API_KEY and FROM_NUMBER and TEXML_APP_ID)` from `settings.TELNYX` |
| `telnyx_from_number` | `settings.TELNYX["FROM_NUMBER"]` |
| `public_base_configured` | `bool(dj.VOICE.get("PUBLIC_BASE"))` |

**Live validation** (`config_views.py:109-118`): only when `validate and cfg.twilio_configured`. Constructs `twilio.rest.Client(cfg.twilio_account_sid, cfg.twilio_auth_token)` and calls `.api.accounts(sid).fetch()`. Success → `valid=True`; **any** exception → `valid=False` (network failure is indistinguishable from bad creds). The auth token is decrypted in memory here but never returned — only `account_sid_masked` leaves the process.

#### `telephony_settings(request)` — `config_views.py:122-143`
`@api_view(["GET", "PATCH"])`, `IsAuthenticated`.

**GET:** returns `_twilio_status(cfg, validate=request.query_params.get("validate") == "1")` — i.e. `?validate=1` opts into the live Twilio round-trip; default GET is DB-only.

**PATCH** field semantics differ deliberately between secrets and non-secrets (`config_views.py:129-136`):
- `twilio_account_sid` — updated **only if truthy** (`if data.get(...)`), `.strip()`. Cannot be cleared via API.
- `twilio_auth_token` — same write-only rule.
- `twilio_from_number` — updated if the **key is present** (`if "twilio_from_number" in data`), coerced `(x or "").strip()`. **Can** be cleared.
- `transfer_number` — same key-presence rule, can be cleared. (Not a secret; used for warm transfer.)

Then `cfg.save()`, `audit.log("settings.telephony", request=request, tenant=cfg.tenant, from_number=cfg.twilio_from_number)`, and returns `_twilio_status(cfg, validate=True)` — **PATCH always validates against Twilio**, so the UI gets immediate credential feedback on save.

#### `_google_status(request, cfg)` — `config_views.py:148-161`
Imports `crm.models.GoogleAccount` and `crm.services.google_calendar`. Returns:
```json
{"configured": google_calendar.is_configured(tenant),
 "client_id_masked": _mask(cfg.google_client_id),
 "has_secret": bool(cfg.google_client_secret),
 "redirect_uri": google_calendar.redirect_uri(),
 "connected": bool(account),
 "connected_email": account.email if account else ""}
```
`account` is `GoogleAccount.objects.filter(tenant=tenant, user=request.user).first()` — so `connected`/`connected_email` are **per-user within the tenant**, while `configured` is per-tenant. `is_configured` requires CLIENT_ID, CLIENT_SECRET *and* REDIRECT_URI (`crm/services/google_calendar.py:82-84`); `redirect_uri()` is server-level from `settings.GOOGLE_OAUTH["REDIRECT_URI"]` (`google_calendar.py:77-79`, env default `http://localhost:8000/api/integrations/google/callback` — `config/settings.py:288-291`) and is echoed so the tenant knows what to paste into Google Cloud Console.

#### `google_settings(request)` — `config_views.py:164-180`
`@api_view(["GET", "PATCH"])`, `IsAuthenticated`. PATCH rules (`config_views.py:170-176`):
- `google_client_id` — `if data.get("google_client_id") is not None:` then `(x or "").strip()`. Clearable (send `""`). Not a secret.
- `google_client_secret` — `if data.get("google_client_secret"):` — write-only, not clearable.

`cfg.save()` then `audit.log("settings.google", request=request, tenant=cfg.tenant)`. Both GET and PATCH return `_google_status(request, cfg)` (the `return` is outside the `if`).

#### `scheduling_settings(request)` — `config_views.py:191-199`
`@api_view(["GET", "PATCH"])`, `IsAuthenticated`. `SchedulingSerializer` (`config_views.py:185-188`) is a `ModelSerializer` exposing **only** `timezone`, `open_hour`, `close_hour`. No custom validation — `timezone` is a plain `CharField(max_length=64)` (`models.py:87`), so an invalid IANA zone is accepted here and only fails downstream. The other 8 scheduling fields on `TenantConfig` (`workdays`, `min_lead_days`, `max_booking_window_days`, `slot_step_minutes`, `buffer_minutes`, `event_durations`, `holidays`) are **not exposed** by this API — admin-only.

---

### 4. `tenants/kb_views.py` — knowledge base

Docstring (`kb_views.py:1-8`) lists the four routes. Module logger at `kb_views.py:22`.

`KnowledgeSourceSerializer` (`kb_views.py:25-28`) — `ModelSerializer` over `KnowledgeSource`, fields: `id`, `kind`, `url`, `title`, `status`, `chunks`, `created_at`. (`file` is deliberately not exposed.)

`_kb_payload(tenant)` (`kb_views.py:31-38`):
```json
{"sources": [...], "chunk_count": <KnowledgeChunk count for tenant>,
 "last_ingested": <cfg.kb_last_ingested or null>}
```
Sources ordered `created_at` ascending; `chunk_count` counts `crm.models.KnowledgeChunk` filtered by tenant.

#### `knowledge(request)` — `kb_views.py:41-78`
`@api_view(["GET", "POST"])`, `IsAuthenticated`, `require_tenant`.

**GET** → `_kb_payload(tenant)`.

**POST** — accepts either `file` (multipart; `MultiPartParser` is enabled at `config/settings.py:179`) or `url`. Branches (`kb_views.py:50-75`):

*File branch:*
1. `kind = extract.kind_for_filename(upload.name)` — maps `.pdf`→`"pdf"`, `.docx`→`"docx"`, `.md`/`.markdown`→`"markdown"`, `.txt`→`"markdown"`, else `None` (`voice/extract.py:186-197`). Falsy → 400 `"Unsupported file type. Use PDF, DOCX, MD, or TXT."`
2. `upload.size > extract.MAX_FILE_BYTES` (10 MB — `voice/extract.py:13`) → 400 `"File too large (max 10 MB)."`
3. `extract.validate_file_magic(upload, kind)` — checks magic bytes (`%PDF` at 0 for pdf, `PK\x03\x04` for docx, nothing required for markdown/txt) and resets the cursor; `ExtractError` → 400 with `str(exc)`. This is the "a renamed .exe cannot be processed" guard (`voice/extract.py:31-45`).
4. `KnowledgeSource.objects.create(tenant=tenant, kind=kind, file=upload, title=upload.name, status="pending")`.

*URL branch:*
1. `ok, reason = is_safe_public_url(url)` — SSRF guard returning `(ok, reason)`; rejects non-http(s) schemes and missing hosts among others (`voice/url_guard.py:13-25`). Failure → 400 `f"URL not allowed: {reason}"`.
2. `KnowledgeSource.objects.create(tenant=tenant, kind="website", url=url, title=url, status="pending")`.

Neither → 400 `"Provide a website URL or a file."`

**Response 201:** the single `KnowledgeSourceSerializer(src).data` (not the list payload).

**Important:** POST does **not** trigger ingestion. It only records a `status="pending"` row; embedding happens on an explicit `rebuild`.

#### `knowledge_delete(request, pk)` — `kb_views.py:81-89`
`@api_view(["DELETE"])`, `IsAuthenticated`. Tenant-scoped lookup `filter(id=pk, tenant=tenant)` → 404 `{"error": "not found"}` on miss (so cross-tenant probing is indistinguishable from a bad id). `src.delete()` → `{"ok": True}`. Deleting the source does **not** delete its `KnowledgeChunk` rows — the chunks disappear only on the next rebuild.

#### `knowledge_rebuild(request)` — `kb_views.py:92-108` — **the RAG ingestion trigger**
`@api_view(["POST"])`, `IsAuthenticated`. Late-imports `rebuild_knowledge` from `voice.ingest` (`kb_views.py:96`) and calls `rebuild_knowledge(tenant)` **synchronously in the request** — no Celery hop.

Error handling:
- `RuntimeError` → 400 with `str(exc)`; the comment marks this as *"OpenAI key missing"* (`kb_views.py:100-101`).
- Any other `Exception` → `logger.exception("KB rebuild failed for tenant %s", tenant.id)` then 400 `f"rebuild failed: {exc}"`.

On success: `audit.log("kb.rebuilt", request=request, tenant=tenant, **result)` — the result dict is splatted into the audit metadata. Response is `{**result, **_kb_payload(tenant)}`.

`rebuild_knowledge(tenant, include_default_files=False) -> dict` (`voice/ingest.py:90-132`) does the actual work: gathers items per source, **cross-source dedupes** on whitespace-normalized lowercase text (`ingest.py:94-105`), embeds in batches of 64 via `rag.embed` (`ingest.py:110-111`), then in a **single transaction** deletes `KnowledgeChunk.objects.filter(tenant=tenant)` and `bulk_create`s the new chunks (`ingest.py:116-122`). Embeddings are computed *before* the transaction so an embed failure never leaves the KB empty (`ingest.py:113-115`), and the delete is per-tenant — the comment calls this the fix for *"the cross-tenant delete leak."* It then saves each touched source's `status`/`chunks` and stamps `cfg.kb_last_ingested = timezone.now()`. Returns `{"created": len(items), "sources": <distinct source count>}`.

---

### 5. `tenants/sheets_views.py` — Google Sheet lead sources

Module docstring (`sheets_views.py:1-7`): *"A connected sheet is polled by the scheduler (~every 5 min): new rows become leads (deduped by phone) and, when `auto_call` is on, the AI dials them immediately. The service-account JSON is write-only (encrypted at rest, never echoed back)."*

`SheetSourceSerializer` (`sheets_views.py:19-32`) — `ModelSerializer` over `crm.models.SheetSource`. Fields (`sheets_views.py:24-28`): `id`, `name`, `spreadsheet_id`, `worksheet`, `header_row`, `default_service_interest`, `auto_call`, `voice_consent`, `enabled`, `last_row`, `last_synced`, `has_credentials`, `created_at`. Read-only: `id`, `last_row`, `last_synced`, `created_at`. `has_credentials` is a `SerializerMethodField` → `bool(obj.service_account_json)` (`sheets_views.py:31-32`) — this is how the encrypted JSON is surfaced without echoing it. `column_map` (`crm/models.py:477-482`) is **not** exposed, so header auto-detection is the only mapping available via API.

`_payload(tenant)` (`sheets_views.py:35-37`) → `{"sources": [...]}`, ordered `-created_at`.

#### `sheets(request)` — `sheets_views.py:40-86`
`@api_view(["GET", "POST"])`, `IsAuthenticated`, `require_tenant`.

**GET** → `_payload(tenant)`.

**POST** validation chain:
1. `spreadsheet_id` required → 400 `"spreadsheet_id is required."`
2. `service_account_json` required → 400 `"Paste the Google service-account JSON."`
3. **JSON shape check** (`sheets_views.py:55-65`): `json.loads(raw_creds)`, then require `parsed.get("type") == "service_account"` **and** a non-empty `client_email`; any failure → 400 `"That doesn't look like a valid service-account JSON key (needs \"type\": \"service_account\" and a client_email)."`

Creation (`sheets_views.py:66-76`) with defaults: `name` → `f"Sheet {spreadsheet_id[:8]}…"` when blank; `worksheet` → `"Sheet1"`; `header_row` → `int(data.get("header_row") or 1)`; `auto_call` → `bool(data.get("auto_call", True))`; `voice_consent` → `bool(data.get("voice_consent", True))`; `enabled=True` hardcoded. `service_account_json=raw_creds` lands in an `EncryptedTextField` (`crm/models.py:473-476`).

Side effect: `audit.log("settings.sheet_connected", request=request, tenant=tenant, target_type="sheet", target_id=source.id)`.

**Response 201** — the list payload plus onboarding hints:
```json
{"sources": [...], "share_with": "<client_email>",
 "hint": "Share the Google Sheet with <client_email> (Viewer is enough)."}
```
Note `header_row` uses a bare `int()` — a non-numeric value raises `ValueError` → 500, not a 400. And `bool(data.get("auto_call", True))` means a JSON `false` correctly disables it, but the string `"false"` (form-encoded) would be truthy.

#### `sheet_delete(request, pk)` — `sheets_views.py:89-97`
`@api_view(["DELETE"])`, `IsAuthenticated`. Tenant-scoped `filter(tenant=tenant, pk=pk)` → 404 `{"error": "not found"}`. `source.delete()` → `{"ok": True, **_payload(tenant)}`. Not audited (unlike connect).

#### `sheet_sync(request, pk)` — `sheets_views.py:100-114`
`@api_view(["POST"])`, `IsAuthenticated`. Docstring: *"Sync one sheet now (also runs automatically ~every 5 minutes)."* Tenant-scoped lookup → 404. Late-imports `crm.services.sheets_sync.sync_source` and runs it **synchronously**. Any exception → 400 `f"Sync failed: {exc}"` (the raw exception text is surfaced to the client). Success → `{**result, **_payload(tenant)}`, where `sync_source(source) -> dict` returns `{created, called, skipped}` (`crm/services/sheets_sync.py:66-83`). Not audited.

---

### 6. `tenants/test_views.py` — the "Test your agent" sandbox

**This is not a test file** — it is the in-browser sandbox (Part P3-4). Docstring (`test_views.py:1-5`): *"Runs the real voice agent brain (voice.agent + tools + RAG) over plain text — no telephony, sandboxed so it never writes real Appointments/CallLogs/leads. The frontend adds browser STT/TTS on top."*

#### `test_start(request)` — `test_views.py:20-52`
`@api_view(["POST"])`, `IsAuthenticated`, `require_tenant`.

**Request:** `{"name": str, "phone": str, "email": str, "service_interest": str}` — all optional.

**Steps:**
1. Late-imports `crm.models.Lead`, `ServiceInterest`, and `crm.utils.validate.normalize_email/normalize_phone`.
2. Splits `name` with `first, _, last = name.partition(" ")` (`test_views.py:35`) — everything after the first space is the last name.
3. **Creates a real `Lead` row** (`test_views.py:36-42`): `phone=normalize_phone(...) or ""`, `email=normalize_email(...)`, `service_interest=si if si in ServiceInterest.values else ServiceInterest.GENERAL`, `lead_source="test"`, `voice_consent=True`. The comment explains why (`test_views.py:25-26`): *"Build a real but TEST-tagged lead so the agent has concrete caller context ({{name}}, service interest) and can complete a booking during the test."*
4. `session_id = f"webtest:{uuid.uuid4().hex}"` (`test_views.py:44`) — the `webtest:` prefix is the sandbox marker checked by the other two views.
5. `state.get_or_create(session_id, tenant_id=tenant.id, lead_id=lead.id, phone=lead.phone, is_test=True)` — the `session_id` occupies the `call_sid` slot of `voice.state.Session` (`voice/state.py:25`).
6. `agent.init_session(session)` — *"seeds system prompt with this lead's context (no OpenAI call)"* (`test_views.py:48`; impl at `voice/agent.py:312-326`).
7. `greeting = tenancy.greeting(tenant, lead)` — same first line a real call would open with, including the recording disclosure prefix if configured (`voice/tenancy.py:74-92`).
8. Appends `("assistant", greeting)` to `session.transcript`, `state.save(session)`.

**Response:** `{"session_id": "webtest:<hex>", "greeting": "..."}`.

#### `test_turn(request)` — `test_views.py:55-75`
`@api_view(["POST"])`, `IsAuthenticated`.

**Request:** `{"session_id": "...", "text": "..."}`.

1. **Guard:** `if not session_id.startswith("webtest:") or not text:` → 400 `{"error": "session_id and text required"}`. This prevents driving a *real* call's session through the sandbox endpoint.
2. `session = state.get_or_create(session_id)` — note the no-kwargs form: on a miss it silently constructs an **empty** Session (`tenant_id=None`), which then fails the next check.
3. **Tenant ownership check:** `if session.tenant_id != tenant.id:` → 404 `{"error": "not found"}` (`test_views.py:65-66`). This is the cross-tenant isolation guard and also what a stale/expired session hits.
4. `reply = agent.respond(session, text)` — the real turn loop: appends to `messages` + `transcript`, calls OpenAI with tools, runs any tool calls (`voice/agent.py:347-...`).
5. `RuntimeError` → 400 `str(exc)` (*"OpenAI key not configured"*); any other exception → `logger.exception("test turn failed")` + 400 `{"error": "agent error"}`.
6. `state.save(session)`.

**Response:** `{"reply": "..."}`.

#### `test_end(request)` — `test_views.py:78-84`
`@api_view(["POST"])`, `IsAuthenticated`. **No `require_tenant`** and no ownership check — it only checks the `webtest:` prefix, then `state.pop(session_id)` with the comment *"sandbox: discard, no post-call save"* (`test_views.py:83`). Always returns `{"ok": True}`, including for a non-`webtest:` id (which is a silent no-op). Because the id is a random 128-bit hex, unguessability is doing the access control here.

#### Session state
`voice.state.Session` (`voice/state.py:23-87`) is a dataclass with two interchangeable backends (`voice/state.py:90-107`): **Redis** at key `voice:session:{call_sid}` with `settings.VOICE_SESSION_TTL` when `settings.REDIS_URL` is set and reachable, else an in-process `_SESSIONS` dict. Sandbox sessions are stored exactly like real calls; `save()` stamps `last_activity` (`voice/state.py:126-132`).

#### How the sandbox differs from a real call
`is_test=True` (`voice/state.py:37`: *"browser 'Test your agent' — sandbox (no real Appointment/CallLog writes)"*) propagates through the whole stack:

| Behavior | Real call | Sandbox (`is_test=True`) |
|---|---|---|
| Transport | Twilio/Telnyx ConversationRelay WebSocket | plain JSON HTTP, browser STT/TTS |
| LLM token metering | `usage.record(...)` | skipped — `voice/agent.py:331-332` |
| Post-call SMS | sent per disposition | skipped — `voice/postcall.py:158-159` |
| Call-quality eval | `analyze_call_task` queued | skipped — `voice/postcall.py:111` |
| Telnyx recording fetch | queued | skipped — `voice/relay_server.py:403` |
| Unknown-caller lead creation | `lead_source="manual"`, `voice_consent=False` | `lead_source="test"`, `voice_consent=True` — *"Only the browser 'Test your agent' sandbox self-consents"* (`voice/tools.py:461-469`) |
| Teardown | post-call save | `state.pop`, discarded (`test_views.py:83`) |

**Appointments are the notable exception to "never writes real Appointments."** A sandbox booking *is* persisted, tagged `is_test=True`. `crm/models.py:338-340`: *"Sandbox booking from the 'Test your agent' flow — persisted so the test feels real, but EXCLUDED from availability so it never blocks a real caller's slot."* The flag flows `session.is_test` → `voice/tools.py:749` → `booking.finalize_appointment(..., is_test=is_test)` (`crm/services/booking.py:95-119`) → `book_for_lead(..., is_test=...)` (`booking.py:28-56`), which prefixes notes with `"[test] "` (`booking.py:53`) and passes `is_test` into `scheduling.create_booking`. The booking still flips the lead to `status="booked"`/`Disposition.BOOKED` (`booking.py:58-60`) and still writes `audit.log("appointment.book", ..., is_test=is_test, via="voice_tool")` (`voice/tools.py:770-774`). `is_test` is exposed on the appointments API via `crm/serializers.py:98`.

So the accurate statement is: the sandbox writes a `lead_source="test"` Lead and (if the conversation gets that far) an `is_test=True` Appointment; it does **not** write CallLogs, usage records, SMS, or quality evaluations.

---

### 7. `tenants/admin_views.py` — platform admin

Docstring (`admin_views.py:1-5`): *"Staff-only (IsAdminUser): cross-tenant management, usage/analytics, audit feed, and the global OpenAI key status/rotation. Secrets are never echoed — only masked status."*

**Permission — precisely:** every view here uses `@permission_classes([IsAdminUser])` (`admin_views.py:40, 47, 56, 69, 97`). DRF's `IsAdminUser` checks **`request.user and request.user.is_staff`** — *not* `is_superuser`, and not any tenant role. So the gate is the Django `is_staff` flag only; there is no `TenantMembership.Role`-based check anywhere in this module, and no per-object scoping (that is the point — these are deliberately cross-tenant). `me` exposes `is_staff` (`auth_views.py:41`) so the frontend can show/hide the admin area.

#### `_tenant_brief(t)` — `admin_views.py:16-36`
Uses `getattr(t, "config", None)` and `getattr(t, "subscription", None)` so a tenant missing either row doesn't explode. Returns:

```json
{"id", "name", "slug", "status", "owner_email": t.owner.email, "created_at",
 "plan": sub.plan | null, "sub_status": sub.status | null,
 "twilio_configured": bool(cfg and cfg.twilio_configured),
 "kb_chunks": <KnowledgeChunk count>, "leads": <Lead count>,
 "usage": usage.summary(t),
 "limits": {"call_minutes": sub.monthly_call_minutes | null,
            "sms": sub.monthly_sms | null}}
```

Note this is **N+1-prone**: `kb_chunks`, `leads`, and `usage.summary` (6 aggregate queries) each run per tenant, so `tenants_list` issues ~8 queries × tenant count despite the `select_related`.

#### `tenants_list(request)` — `admin_views.py:39-43`
`@api_view(["GET"])`, `IsAdminUser`. `Tenant.objects.select_related("owner", "config", "subscription").order_by("-created_at")` → `{"tenants": [_tenant_brief(t) for t in qs]}`. Unpaginated despite `PAGE_SIZE: 25` (that default only applies to generic views).

#### `tenant_detail(request, pk)` — `admin_views.py:46-52`
`@api_view(["GET"])`, `IsAdminUser`. Miss → 404 `{"error": "not found"}`. Hit → `_tenant_brief(t)`.

#### `tenant_suspend(request, pk)` — `admin_views.py:55-65`
`@api_view(["POST"])`, `IsAdminUser`. Despite the name it is a **toggle** (`admin_views.py:61`):
```python
t.status = Tenant.Status.ACTIVE if t.status == Tenant.Status.SUSPENDED else Tenant.Status.SUSPENDED
```
A `TRIAL` tenant suspended then un-suspended therefore comes back as **`ACTIVE`, not `TRIAL`** — the trial state is not recoverable through this endpoint. Saves with `update_fields=["status"]`, then audits `"tenant.suspend"` or `"tenant.reactivate"` chosen by the *new* status (`admin_views.py:63-64`), with `target_type="tenant"`, `target_id=t.id`. Response: `{"id": t.id, "status": t.status}`. Suspension takes effect via `Tenant.is_active` (`models.py:35-37`) and `tenant_by_slug`'s `status__in=["trial", "active"]` filter (`utils.py:31`).

#### `audit_feed(request)` — `admin_views.py:68-93`
`@api_view(["GET"])`, `IsAdminUser`. Docstring: *"Return up to 200 recent audit log entries."*

Query params (`admin_views.py:78-83`): `?tenant=<slug>` → `filter(tenant__slug=slug)`; `?action=<str>` → `filter(action__startswith=action)` — **prefix** match, e.g. `?action=call` also matches `call_minutes`-style actions. Hard cap `qs[:200]` after `select_related("actor", "tenant").order_by("-created_at")`.

Each entry: `id`, `created_at`, `action`, `actor` (email or `null`), `tenant` (slug or `null`), `target_type`, `target_id`, `ip`, `metadata`. Wrapped as `{"entries": [...]}`. Since `metadata` is echoed verbatim, anything a caller splats into `audit.log(**metadata)` becomes admin-visible — e.g. `kb.rebuilt`'s `{created, sources}`.

#### `openai_key(request)` — `admin_views.py:96-115` — **the global OpenAI key**
`@api_view(["GET", "PUT"])`, `IsAdminUser`. Docstring: *"GET masked status / PUT rotate the GLOBAL OpenAI key. The key value is never returned."*

`ps = PlatformSetting.load()` — the singleton `get_or_create(pk=1)` (`models.py:262-265`).

**PUT** (`admin_views.py:101-109`): reads `openai_api_key` and `openai_model`, both `.strip()`ed; each is written **only if non-empty**, so a PUT with only a model changes only the model. `ps.save()`, then `audit.log("platform.openai_key_rotated", request=request, model=ps.openai_model)` — no tenant (it's platform-scope), and the key itself never reaches the audit metadata, only the model name.

**Response (both methods):**
```json
{"configured": bool(ps.openai_api_key), "model": ps.openai_model,
 "embed_model": ps.embed_model, "updated_at": ps.updated_at}
```
There is no `_mask()` applied here — unlike telephony/google, the key is reduced to a pure boolean. `embed_model` is readable but **not writable** via this endpoint (admin site only). The stored key is what `voice/tenancy.py:_platform()` resolves for all LLM/embedding calls — hence a missing key surfacing as the `RuntimeError` → 400 in `knowledge_rebuild` and `test_turn`.

---

### 8. `tenants/usage.py` — metering & quotas

Docstring (`usage.py:1-4`): *"All writes are best-effort — metering must never break a call/message flow, so failures are swallowed and logged."* Logger at `usage.py:10`.

#### `record(tenant, kind: str, quantity: float = 1, call_log=None) -> None` — `usage.py:13-22`
Returns immediately if `tenant is None`. Late-imports `UsageRecord` and creates the row. Wrapped in `try/except Exception` → `logger.exception("usage.record failed (%s, %s)", kind, quantity)`. **Never raises.**

#### `_period_start(tenant)` — `usage.py:25-31`
*"Start of the current billing period (subscription period, else this month)."* Returns `sub.current_period_start` when a subscription exists and the field is set; otherwise `timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)` — the first instant of the current calendar month.

#### `month_total(tenant, kind: str) -> float` — `usage.py:34-42`
`UsageRecord.objects.filter(tenant=tenant, kind=kind, created_at__gte=_period_start(tenant)).aggregate(s=Sum("quantity"))`, returning `agg["s"] or 0`. Backed by the composite index on `("tenant", "kind", "created_at")` (`models.py:224`). Unlike `record`, this **can** raise.

#### `summary(tenant) -> dict` — `usage.py:45-56`
Six aggregate queries, one per `UsageRecord.Kind`:
```json
{"calls": int, "call_minutes": round(..., 1), "sms": int,
 "email": int, "llm_tokens": int, "embedding_tokens": int}
```
`call_minutes` is the only float (1 dp); the rest are `int()`-truncated. Consumed by `_tenant_brief` (`admin_views.py:31`).

#### `within_call_quota(tenant) -> tuple[bool, str]` — `usage.py:59-74`
Gate order:
1. No `subscription` → `(True, "ok")` — **fails open**.
2. `sub.status in ("past_due", "canceled")` → `(False, f"subscription {sub.status}")`. String literals, not `Subscription.Status` — `"trialing"` and `"active"` both pass.
3. `sub.monthly_call_minutes is None` → `(True, "ok")` (`# unlimited`).
4. `used = month_total(tenant, UsageRecord.Kind.CALL_MINUTES)`; `used >= limit` → `(False, f"monthly call quota reached ({int(used)}/{limit} min)")`.
5. Else `(True, "ok")`.

#### `within_sms_quota(tenant) -> tuple[bool, str]` — `usage.py:77-92`
Structurally identical against `UsageRecord.Kind.SMS` / `sub.monthly_sms`; exhausted message is `f"monthly SMS quota reached ({int(used)}/{limit})"`.

Both are check-then-act with no lock, so concurrent calls can overshoot a limit slightly — acceptable for soft quotas.

---

### 9. `tenants/audit.py` — the audit writer

Docstring (`audit.py:1-4`): *"Append-only audit logging (Part P4). Best-effort — auditing must never break the action it records, so all failures are swallowed."*

#### `_client_ip(request)` — `audit.py:10-16`
`None` when `request is None`. Reads `request.META["HTTP_X_FORWARDED_FOR"]` and takes `xff.split(",")[0].strip()` (leftmost = original client) if present, else `request.META.get("REMOTE_ADDR")`. **Caveat:** XFF is client-spoofable unless a trusted proxy overwrites it — the leftmost-wins choice is correct behind a proxy, forgeable without one.

#### `log(action, *, request=None, tenant=None, actor=None, target_type="", target_id="", **metadata)` — `audit.py:19-37`
Keyword-only after `action`; all remaining kwargs collapse into `metadata`.

1. Late-imports `AuditLog`.
2. **Actor resolution** (`audit.py:24-26`): if `actor is None` and `request` given, take `request.user` when `u.is_authenticated`, else `None`. Explicit `actor=` wins — used by `signup`, where the user is created mid-request and `request.user` is still anonymous (`auth_views.py:22`).
3. `AuditLog.objects.create(action=..., tenant=..., actor=..., target_type=..., target_id=str(target_id) if target_id else "", ip=_client_ip(request), metadata=metadata or {})` — note `target_id` is coerced to `str` and a falsy id (including `0`) becomes `""`.
4. Whole body in `try/except Exception` → `logger.exception("audit.log failed (%s)", action)`. **Never raises.**

**Actions emitted from this app:** `tenant.signup` (`auth_views.py:22`), `settings.telephony` (`config_views.py:140`), `settings.google` (`config_views.py:179`), `settings.sheet_connected` (`sheets_views.py:79`), `kb.rebuilt` (`kb_views.py:107`), `tenant.suspend` / `tenant.reactivate` (`admin_views.py:63`), `platform.openai_key_rotated` (`admin_views.py:109`). Elsewhere: `appointment.book` (`voice/tools.py:770`).

---

### 10. `tenants/fields.py` — `EncryptedTextField`

Docstring (`fields.py:1-5`): *"Application-level encryption for secrets at rest (Part P security fix). Stores Fernet ciphertext in a TextField; transparently decrypts on read. Key = settings.FIELD_ENCRYPTION_KEY (keep OUT of the database; rotate carefully)."*

#### Scheme
**Fernet** (`cryptography.fernet.Fernet`) — symmetric AES-128-CBC + HMAC-SHA256 authenticated encryption with a version byte and timestamp, base64url-encoded. Ciphertext is stored as text in a plain `TextField` column.

#### Key source / derivation
There is **no derivation** — the key is used verbatim. `_fernet()` (`fields.py:12-19`) is `@lru_cache(maxsize=1)`, so the `Fernet` object is built **once per process**:
```python
key = settings.FIELD_ENCRYPTION_KEY
if not key:
    raise RuntimeError("FIELD_ENCRYPTION_KEY is not configured")
return Fernet(key.encode() if isinstance(key, str) else key)
```
It accepts `str` or `bytes`. Because of the cache, **changing the setting at runtime has no effect until restart** — relevant to key rotation.

`FIELD_ENCRYPTION_KEY` comes from env via django-environ (`config/settings.py:38-40`) with a dev fallback of `"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="` — described in the settings comment as *"a VALID but insecure Fernet key (base64url of 32 zero-bytes) so values decrypt across restarts"*. Production is guarded: `config/settings.py:41-44` raises `ImproperlyConfigured("FIELD_ENCRYPTION_KEY must be set in production.")` if `not DEBUG` and the key is still the dev default. Generate a real one with `Fernet.generate_key()`.

#### `get_prep_value(self, value)` — `fields.py:27-30` (encrypt)
`value in (None, "")` → returned unchanged (*"Empty stays empty"*). Else `_fernet().encrypt(str(value).encode()).decode()`. Runs on every write **and on every query parameter** — which is why an encrypted field can never be filtered/looked-up by value: Fernet is non-deterministic (random IV + timestamp), so the same plaintext encrypts differently each time and `filter(twilio_account_sid="AC...")` can never match.

#### `from_db_value(self, value, expression, connection)` — `fields.py:32-39` (decrypt)
`None`/`""` → unchanged. Else `_fernet().decrypt(value.encode()).decode()` inside a bare `except Exception:` that **returns the raw stored value** on failure — *"Tolerate plaintext/legacy values rather than crashing reads."* This is what makes migration from plaintext and post-rotation reads non-fatal, at the cost of silently returning ciphertext (or a stale plaintext) if the key is wrong. Nothing logs this.

#### Where it's used
`TenantConfig.twilio_account_sid`, `TenantConfig.twilio_auth_token` (`models.py:81-82`), `TenantConfig.google_client_secret` (`models.py:111`), `PlatformSetting.openai_api_key` (`models.py:254`), and `crm.models.SheetSource.service_account_json` (`crm/models.py:473`). Each pairs it with `blank=True, default=""` so "unset" stays a plain empty string rather than a ciphertext blob.

---

### 11. `tenants/models.py` — every model

Module docstring (`models.py:1-7`): *"A Tenant = one customer/business with its own agent config, knowledge base, Twilio creds, Google Sheet, and isolated CRM data. Every business model in crm.models gets a `tenant` FK (Part P1-2b); these models hold the per-tenant configuration that used to live in global settings.\* dicts."* (`import uuid` at `models.py:8` is unused.)

#### `Tenant` — `models.py:16-37`
*"One customer account / workspace. Owns all their leads, calls, KB, config."*

`Status` (`models.py:19-22`): `TRIAL = "trial"`, `ACTIVE = "active"`, `SUSPENDED = "suspended"`.

| Field | Definition |
|---|---|
| `owner` | `OneToOneField(settings.AUTH_USER_MODEL, on_delete=CASCADE, related_name="owned_tenant")` |
| `name` | `CharField(max_length=160)` |
| `slug` | `SlugField(max_length=80, unique=True)` |
| `status` | `CharField(max_length=12, choices=Status.choices, default=Status.TRIAL)` |
| `created_at` | `DateTimeField(auto_now_add=True)` |

Methods: `__str__` → `self.name` (`models.py:32-33`); `is_active` property → `self.status != self.Status.SUSPENDED` (`models.py:35-37`) — note **TRIAL counts as active**. The `OneToOneField` owner means one user can own at most one tenant, which is what makes `tenant_for_user`'s `owned_tenant` shortcut unambiguous.

#### `TenantMembership` — `models.py:40-57`
*"User ↔ Tenant link (one user → one tenant for now; enables team/RBAC later)."*

`Role` (`models.py:43-46`): `OWNER = "owner"`, `ADMIN = "admin"`, `MEMBER = "member"`.

| Field | Definition |
|---|---|
| `tenant` | `ForeignKey(Tenant, CASCADE, related_name="memberships")` |
| `user` | `ForeignKey(AUTH_USER_MODEL, CASCADE, related_name="memberships")` |
| `role` | `CharField(max_length=10, choices=Role.choices, default=Role.OWNER)` |
| `created_at` | `DateTimeField(auto_now_add=True)` |

`Meta.unique_together = ("tenant", "user")` (`models.py:53-54`). `__str__` → `f"{self.user} @ {self.tenant} ({self.role})"`. **`role` is stored but never enforced** — no view in this app branches on it.

#### `TenantConfig` — `models.py:60-124`
*"Per-tenant agent + voice + telephony + KB config (replaces global settings dicts)."* `tenant = OneToOneField(Tenant, CASCADE, related_name="config")`.

**Agent** (`models.py:65-73`):
| Field | Definition |
|---|---|
| `agent_name` | `CharField(max_length=120, default="Hailey")` |
| `business_name` | `CharField(max_length=160, blank=True)` |
| `agent_prompt` | `TextField(blank=True)` |
| `welcome_greeting` | `CharField(max_length=500, blank=True)` |
| `recording_disclosure` | `CharField(max_length=300, blank=True)` — *"when set, spoken BEFORE the greeting on every call … per-tenant so each business can meet its own jurisdiction's consent wording requirements"* |

**Voice** (`models.py:75-78`):
| Field | Definition |
|---|---|
| `tts_voice` | `CharField(max_length=80, default="en-US-Journey-O")` — Twilio ConversationRelay voice id |
| `telnyx_tts_voice` | `CharField(max_length=80, blank=True, default="Telnyx.NaturalHD.astra")` |

**Telephony** (`models.py:80-84`) — *"per-tenant Twilio — encrypted at rest"*:
| Field | Definition |
|---|---|
| `twilio_account_sid` | `EncryptedTextField(blank=True, default="")` |
| `twilio_auth_token` | `EncryptedTextField(blank=True, default="")` |
| `twilio_from_number` | `CharField(max_length=32, blank=True)` |
| `transfer_number` | `CharField(max_length=32, blank=True)` |

**Scheduling** (`models.py:86-102`) — *"fall back to settings.SCHEDULING when blank"*:
| Field | Definition | Fallback |
|---|---|---|
| `timezone` | `CharField(max_length=64, default="America/New_York")` | — |
| `open_hour` / `close_hour` | `PositiveSmallIntegerField(null=True, blank=True)` | `settings.SCHEDULING` |
| `workdays` | `JSONField(default=list, blank=True)` | *"Mon=0..Sun=6. Empty list = use settings.SCHEDULING's default (Mon-Fri)"* |
| `min_lead_days` | `PositiveSmallIntegerField(null=True, blank=True)` | `SCHED_MIN_LEAD_DAYS` |
| `max_booking_window_days` | `PositiveSmallIntegerField(null=True, blank=True)` | *"a sane global default (90)"* |
| `slot_step_minutes` | `PositiveSmallIntegerField(null=True, blank=True)` | — |
| `buffer_minutes` | `PositiveSmallIntegerField(null=True, blank=True)` | *"Minimum notice before a slot is offered at all (on top of min_lead_days' whole-day rule)"* |
| `event_durations` | `JSONField(default=dict, blank=True)` | *"{event_type: minutes} overriding crm.services.scheduling's per-type defaults"* |
| `holidays` | `JSONField(default=list, blank=True)` | *"[\"YYYY-MM-DD\", ...] fully blocked regardless of workdays/hours"* |

**Knowledge base** (`models.py:104-106`): `kb_website_url = URLField(blank=True)`; `kb_last_ingested = DateTimeField(null=True, blank=True)`.

**Google** (`models.py:108-111`): `google_client_id = CharField(max_length=255, blank=True)`; `google_client_secret = EncryptedTextField(blank=True, default="")`. Comment: *"per-tenant; falls back to settings.GOOGLE_OAUTH env. The tenant pastes their own Google Cloud OAuth client here from the Settings page."*

`updated_at = DateTimeField(auto_now=True)` (`models.py:113`).

Methods: `__str__` → `f"Config<{self.tenant.name}>"`; `twilio_configured` property → `bool(sid and token and from_number)` (`models.py:118-120`); `google_configured` property → `bool(client_id and client_secret)` (`models.py:122-124`) — note the latter is defined but **unused**: `_google_status` calls `google_calendar.is_configured(tenant)` instead, which additionally requires the redirect URI.

#### `KnowledgeSource` — `models.py:127-146`
*"A per-tenant KB source (website URL, PDF, DOCX, markdown). Drives ingestion."*

`Kind` (`models.py:130-134`): `WEBSITE = "website"`, `PDF = "pdf"`, `DOCX = "docx"`, `MARKDOWN = "markdown"`. (`.txt` uploads are stored as `markdown` — `voice/extract.py:195-196`.)

| Field | Definition |
|---|---|
| `tenant` | `ForeignKey(Tenant, CASCADE, related_name="kb_sources")` |
| `kind` | `CharField(max_length=10, choices=Kind.choices)` |
| `url` | `URLField(blank=True)` |
| `file` | `FileField(upload_to="kb/", blank=True, null=True)` |
| `title` | `CharField(max_length=255, blank=True)` |
| `chunks` | `PositiveIntegerField(default=0)` |
| `status` | `CharField(max_length=40, default="pending")` — `# pending/ingested/error` (free text, no `choices`) |
| `created_at` | `DateTimeField(auto_now_add=True)` |

`__str__` → `f"{self.get_kind_display()}: {self.url or self.file}"`.

#### `TenantPhoneNumber` — `models.py:149-155`
*"Maps an inbound Twilio number (E.164) → tenant, for inbound call routing."*

| Field | Definition |
|---|---|
| `tenant` | `ForeignKey(Tenant, CASCADE, related_name="phone_numbers")` |
| `e164` | `CharField(max_length=32, unique=True, db_index=True)` |

`__str__` → `f"{self.e164} → {self.tenant.name}"`. **No REST surface** — admin-only (`admin.py:48-51`).

#### `PLAN_LIMITS` — `models.py:159-163`
*"Plan presets → monthly limits (None = unlimited). Used at signup + enforcement."*
```python
PLAN_LIMITS = {
    "free":    {"call_minutes": 60,    "sms": 50},
    "starter": {"call_minutes": 1000,  "sms": 2000},
    "pro":     {"call_minutes": 10000, "sms": 20000},
}
```

#### `Subscription` — `models.py:166-201`
*"A tenant's plan + monthly usage limits (Part P4)."*

`Plan` (`models.py:169-172`): `FREE = "free"`, `STARTER = "starter"`, `PRO = "pro"`.
`Status` (`models.py:174-178`): `TRIALING = "trialing"`, `ACTIVE = "active"`, `PAST_DUE = "past_due"`, `CANCELED = "canceled"`.

| Field | Definition |
|---|---|
| `tenant` | `OneToOneField(Tenant, CASCADE, related_name="subscription")` |
| `plan` | `CharField(max_length=20, choices=Plan.choices, default=Plan.FREE)` |
| `status` | `CharField(max_length=20, choices=Status.choices, default=Status.TRIALING)` |
| `monthly_call_minutes` | `PositiveIntegerField(null=True, blank=True, default=60)` — `# null = unlimited` |
| `monthly_sms` | `PositiveIntegerField(null=True, blank=True, default=50)` — null = unlimited |
| `current_period_start` / `current_period_end` | `DateTimeField(null=True, blank=True)` |
| `stripe_customer_id` | `CharField(max_length=80, blank=True)` — *"kept for when Stripe is wired — Part P4b"* |
| `stripe_subscription_id` | `CharField(max_length=80, blank=True)` |
| `created_at` / `updated_at` | `auto_now_add` / `auto_now` |

Methods: `__str__` → `f"{self.tenant.name} · {self.get_plan_display()}"`; `apply_plan(self, plan: str)` (`models.py:197-201`) sets `self.plan` and both limits from `PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])` — an unknown plan silently degrades to free limits, and **it does not call `save()`** (caller's responsibility). No REST endpoint calls it; plan changes are admin-only today.

#### `UsageRecord` — `models.py:204-227`
*"A metered usage event for billing/analytics (Part P4)."*

`Kind` (`models.py:207-213`): `CALL = "call"`, `CALL_MINUTES = "call_minutes"`, `SMS = "sms"`, `EMAIL = "email"`, `LLM_TOKENS = "llm_tokens"`, `EMBEDDING_TOKENS = "embedding_tokens"`.

| Field | Definition |
|---|---|
| `tenant` | `ForeignKey(Tenant, CASCADE, related_name="usage")` |
| `kind` | `CharField(max_length=20, choices=Kind.choices)` |
| `quantity` | `FloatField(default=0)` |
| `call_log` | `ForeignKey("crm.CallLog", on_delete=SET_NULL, null=True, blank=True, related_name="usage")` |
| `created_at` | `DateTimeField(auto_now_add=True)` |

`Meta.indexes = [models.Index(fields=["tenant", "kind", "created_at"])]` (`models.py:223-224`) — exactly matches `month_total`'s filter. `__str__` → `f"{self.tenant_id} {self.kind} {self.quantity}"`. `SET_NULL` on `call_log` means purging a call preserves its billing record.

#### `AuditLog` — `models.py:230-249`
*"Append-only record of security-relevant actions (Part P4)."*

| Field | Definition |
|---|---|
| `tenant` | `ForeignKey(Tenant, on_delete=SET_NULL, null=True, blank=True, related_name="audit_logs")` |
| `actor` | `ForeignKey(AUTH_USER_MODEL, on_delete=SET_NULL, null=True, blank=True)` (no `related_name`) |
| `action` | `CharField(max_length=60, db_index=True)` |
| `target_type` | `CharField(max_length=40, blank=True)` |
| `target_id` | `CharField(max_length=40, blank=True)` |
| `ip` | `GenericIPAddressField(null=True, blank=True)` |
| `metadata` | `JSONField(default=dict, blank=True)` |
| `created_at` | `DateTimeField(auto_now_add=True, db_index=True)` |

`Meta.ordering = ["-created_at"]`. `__str__` → `f"{self.action} by {self.actor_id} @ {self.created_at:%Y-%m-%d %H:%M}"`. Both FKs are `SET_NULL`, so **deleting a tenant or user preserves the audit trail** (orphaned but intact) — that's the append-only guarantee at the schema level. `action` and `created_at` are indexed, matching `audit_feed`'s filters; `tenant__slug` is not, so that filter joins.

#### `PlatformSetting` — `models.py:252-265`
*"Singleton platform-wide config (admin-set). Holds the GLOBAL OpenAI key."*

| Field | Definition |
|---|---|
| `openai_api_key` | `EncryptedTextField(blank=True, default="")` |
| `openai_model` | `CharField(max_length=60, default="gpt-4o-mini")` |
| `embed_model` | `CharField(max_length=60, default="text-embedding-3-small")` |
| `updated_at` | `DateTimeField(auto_now=True)` |

`__str__` → `"Platform settings"`. `@classmethod load(cls)` (`models.py:262-265`) → `cls.objects.get_or_create(pk=1)[0]` — the singleton pattern. Nothing enforces `pk=1` at the DB level; the convention is `load()`-only access.

#### `VoiceSample` — `models.py:268-290`
*"A pre-recorded real-carrier audio sample for one curated TTS voice (Settings voice preview). Global, not per-tenant — generated once via `generate_voice_samples` by placing a short real Twilio/Telnyx call and recording it, so the preview is byte-identical to what callers actually hear (not an approximation from an unrelated TTS engine)."*

`Provider` (`models.py:274-276`): `TWILIO = "twilio"`, `TELNYX = "telnyx"`.

| Field | Definition |
|---|---|
| `provider` | `CharField(max_length=16, choices=Provider.choices)` |
| `voice_id` | `CharField(max_length=80)` |
| `audio_file` | `FileField(upload_to="voice_samples/", blank=True)` |
| `sample_text` | `TextField(blank=True)` |
| `generated_at` | `DateTimeField(auto_now=True)` |

`Meta.constraints = [models.UniqueConstraint(fields=["provider", "voice_id"], name="uniq_voice_sample")]` (`models.py:284-287`) — one sample per provider+voice, which is why `voice_sample`'s `.first()` is unambiguous. `__str__` → `f"VoiceSample<{self.provider}:{self.voice_id}>"`.

---

### 12. `tenants/voices.py` and `tenants/utils.py`

#### `voices.py` — the curated catalog
Docstring (`voices.py:1-8`): *"Twilio and Telnyx expose different voice catalogs, so each provider gets its own curated list. The active provider (settings.VOICE[\"PROVIDER\"], per-tenant override) decides which list the Settings UI shows and which TenantConfig field (tts_voice / telnyx_tts_voice) is edited."*

`VOICES` (`voices.py:10-18`) — 7 Twilio ConversationRelay voices:

| id | label |
|---|---|
| `en-US-Journey-O` | Journey (US, warm female) |
| `en-US-Journey-D` | Journey (US, male) |
| `en-US-Aria` | Aria (US, female) |
| `en-US-Guy` | Guy (US, male) |
| `en-US-Jenny` | Jenny (US, female) |
| `en-GB-Sonia` | Sonia (UK, female) |
| `en-AU-Natasha` | Natasha (AU, female) |

`VALID_IDS = {v["id"] for v in VOICES}` (`voices.py:20`).

`TELNYX_VOICES` (`voices.py:28-32`) — 3 entries:

| id | label |
|---|---|
| `Telnyx.Natural.abbie` | Abbie (Natural) |
| `Telnyx.NaturalHD.astra` | Astra (NaturalHD) |
| `Telnyx.NaturalHD.andersen_johan` | Andersen Johan (NaturalHD) |

`TELNYX_VALID_IDS = {v["id"] for v in TELNYX_VOICES}` (`voices.py:34`).

The Telnyx list carries an explicit safety warning (`voices.py:22-27`): *"Telnyx does not publish a single definitive voice-id list the way Twilio does — these are the ids confirmed against Telnyx's own docs/release notes at the time this was written. Before relying on this list in production, check the tenant's Telnyx portal / developers.telnyx.com/docs/voice for the current full catalog and extend it — an invalid id here breaks the call (it's interpolated straight into the TeXML `voice` attribute), so don't add ids that aren't confirmed to exist."* This is exactly why `AgentConfigSerializer.validate_telnyx_tts_voice` allowlists rather than accepting free text.

Cross-check of defaults: `TenantConfig.tts_voice` defaults to `en-US-Journey-O` ∈ `VALID_IDS` ✓; `telnyx_tts_voice` defaults to `Telnyx.NaturalHD.astra` ∈ `TELNYX_VALID_IDS` ✓. Note `settings.TELNYX["TTS_VOICE"]` defaults to `Telnyx.Natural.abbie` (`config/settings.py:271`) — a different id than the model default, so the env fallback and the per-tenant default are not the same voice.

#### `utils.py`
Covered in §2 above: `tenant_for_user` (`utils.py:7-15`), `require_tenant` (`utils.py:18-27`), `tenant_by_slug` (`utils.py:30-31`).

---

### Appendix — `tenants/admin.py` (Django admin, not REST)

Registers ten models with two inlines on `Tenant`.

- `MembershipInline` (`admin.py:17-19`) — `TabularInline`, `extra = 0`.
- `ConfigInline` (`admin.py:22-26`) — `StackedInline`, `extra = 0`, `exclude = ("twilio_auth_token",)` with the comment *"Encrypted creds are write-only-ish; show masked status instead of raw values."* **Note the gap:** only `twilio_auth_token` is excluded — `twilio_account_sid` and `google_client_secret` are `EncryptedTextField`s that `from_db_value` decrypts, so they render **in plaintext** in this inline. The REST layer masks them; the admin does not.
- `TenantAdmin` (`admin.py:29-38`) — `list_display = ("name", "slug", "owner", "status", "twilio_ready", "created_at")`, `list_filter = ("status",)`, search over `name`, `slug`, `owner__username`, `owner__email`, `inlines = [ConfigInline, MembershipInline]`. `twilio_ready` is a `@admin.display(boolean=True, description="Twilio")` returning `bool(getattr(obj, "config", None) and obj.config.twilio_configured)`.
- `KnowledgeSourceAdmin` (`admin.py:41-45`) — list `("tenant", "kind", "title", "status", "chunks", "created_at")`, filter `("kind", "status")`.
- `TenantPhoneNumberAdmin` (`admin.py:48-51`) — the only surface for inbound-number → tenant mapping.
- `PlatformSettingAdmin` (`admin.py:54-60`) — list `("openai_model", "embed_model", "openai_key_set", "updated_at")`; `openai_key_set` is a boolean display of `bool(obj.openai_api_key)`. The key field itself is *not* excluded from the change form.
- `SubscriptionAdmin` (`admin.py:63-67`) — list includes `monthly_call_minutes`, `monthly_sms`, `current_period_end`; filters `("plan", "status")`. This is where plans are actually changed (no REST endpoint).
- `UsageRecordAdmin` (`admin.py:70-78`) — all fields `readonly_fields`, and `has_add_permission` returns `False` — **read-only ledger**.
- `VoiceSampleAdmin` (`admin.py:81-92`) — docstring: *"Ops visibility into which curated voices have a generated preview sample (see `python manage.py generate_voice_samples`)"*; `has_audio` boolean display.
- `AuditLogAdmin` (`admin.py:95-106`) — everything `readonly_fields`, `has_add_permission → False`, `has_change_permission → False` with the comment `# append-only`. Deletion is **not** blocked (`has_delete_permission` is not overridden), so a Django superuser can still delete audit rows.

---

## Backend — Voice & AI Agent Subsystem

> **Scope note:** the brief described `voice/extract.py` as "post-call structured extraction". It is not — `voice/extract.py` is **knowledge-source text extraction** (website/PDF/DOCX → text for RAG ingestion). Post-call extraction lives entirely in `voice/postcall.py`. Both are documented below under their real responsibilities.

### 1. The live call pipeline, end to end

The subsystem is a **self-hosted voice agent**: the carrier owns the audio, and this backend owns only text. There is no in-process STT/TTS, no audio buffer, no media-stream decoding — `voice/relay_server.py:8` states it plainly: *"Twilio voice handles STT + TTS; this server only does text ↔ LLM ↔ booking tools."* `voice/recording.py:5-8` restates the consequence: *"ConversationRelay only ever gives the relay text (carrier-side STT/TTS) — the relay process never sees raw audio"* — which is why recording must be requested from the carrier over REST rather than captured locally.

#### 1.1 Provider split

| Stage | Owner |
|---|---|
| PSTN dial / media / echo cancellation | Twilio or Telnyx (`VOICE_PROVIDER=twilio\|telnyx\|retell`, `config/settings.py:296`) |
| STT (speech → text) | Carrier. Telnyx pins Deepgram `nova-3` (`TELNYX_TRANSCRIPTION_PROVIDER=deepgram`, `TELNYX_SPEECH_MODEL=nova-3`, `config/settings.py:272-275`) |
| Transport | Carrier ⇄ relay WebSocket, JSON text frames (`wss://…/voice/relay`) |
| Reasoning + tools | This backend — OpenAI chat-completions, default `gpt-4o-mini` (`config/settings.py:298`) |
| TTS (text → speech) | Carrier. Twilio voice `en-US-Journey-O` (`VOICE_TTS_VOICE`, `config/settings.py:301`); Telnyx voice `Telnyx.Natural.abbie` (`TELNYX_TTS_VOICE`, `config/settings.py:271`) |
| Recording | Carrier REST → webhook → downloaded into our storage (`voice/recording.py`) |

#### 1.2 Outbound flow as coded

1. **Dial.** `crm/services/telephony.py:49` creates the Twilio call with `url=f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}"`. Before the CallLog row is written it snapshots the pre-call plan: `script_for_dial(lead, tenant=tenant)` (`crm/services/telephony.py:65`), persisted as `CallLog.script` with `retell_call_id=f"twilio:{sid}"`, `status="ongoing"` (`telephony.py:69-71`). Telnyx's twin is `crm/services/telephony_telnyx.py:84`.
2. **TwiML fetch.** Carrier GETs/POSTs `/voice/twiml` (`relay_server.py:153`). `_twiml()` (`relay_server.py:55`) builds `<Connect action="…/voice/action"><ConversationRelay url="wss://…/voice/relay" welcomeGreeting="…">` and passes `provider`, `direction`, `lead_id`, `tenant_id` as `<Parameter>` elements.
3. **Telnyx recording start.** Only here — `relay_server.py:180-187` — because this fetch carries the `v3:…` CallSid the recording API requires; the websocket's `setup` callSid is a UUID Telnyx rejects with **422 "Invalid Call Control ID"** (`recording.py:31-34`). Dispatched via Celery `start_telnyx_recording_task` with deterministic `task_id=f"start-recording:telnyx:{call_sid}"`.
4. **WebSocket setup.** `relay()` (`relay_server.py:296`) accepts, receives `{"type":"setup"}`, builds the session via `state.get_or_create(...)` from `customParameters`, then `agent.init_session` → `state.save` → `recording.start_recording`, each wrapped in `asyncio.to_thread` (the whole agent/tool layer is sync; the WS server is async).
5. **Turn loop.** `{"type":"prompt"}` arrives. If `last=false` it is an interim transcript: the most complete partial is buffered and `state.save` is called anyway as a **heartbeat** (`relay_server.py:329-336`) so a long uninterrupted utterance keeps protecting the call from the stale sweep. On `last=true`, `user_text = (text or partial).strip()` — the final falling back to the last interim so partial speech is never dropped (`relay_server.py:339`) — then `agent.respond(session, user_text)` in a thread, and the reply is emitted as `{"type":"text","token":reply,"last":True,"interruptible":True}` (`relay_server.py:347-349`).
6. **Armed hangup/transfer.** If a tool set `session.pending_end` during the turn, the relay sends `{"type":"end","handoffData": json}` **after** the goodbye was already sent, then breaks (`relay_server.py:354-361`).
7. **Carrier action.** The carrier hits `<Connect action>` → `/voice/action` (`relay_server.py:217`) → `_handoff_twiml` → `<Dial>{number}</Dial>` for a transfer, else `<Hangup/>`.
8. **Teardown.** `finally:` → `_finalize(session)` (`relay_server.py:385`) → `state.pop` + `postcall.save_call` + (Telnyx, non-test) `fetch_for_session_task.apply_async`.

#### 1.3 Inbound flow

There is no `lead_id` query param, so `_twiml` derives everything: `direction = "outbound" if lead_id else "inbound"` (`relay_server.py:69`); tenant from the **dialed** number via `_tenant_for_number(to_number)` → `TenantPhoneNumber.objects.filter(e164=to_number)` (`relay_server.py:45-52`); lead from the **caller's** number via `normalize_phone(from_number)` (`relay_server.py:79-91`), so a returning lead is greeted by name with history loaded. The resolved `lead_id` is returned alongside the XML (`relay_server.py:150`) purely so the recording can be tagged for CallLog reconciliation.

#### 1.4 Latency

Latency is not managed by streaming — `agent.respond` is a **blocking, non-streamed** `client.chat.completions.create` and the entire reply is handed to TTS as one `token` with `last: True`. What exists is *measurement* and *hop-bounding*:

- Per-turn LLM wall time is accumulated into `llm_meta["llm_latency_ms_total"]` (`agent.py:361-374`), turn count into `llm_meta["turns"]`.
- Per-tool latency: `latency_ms = int((time_mod.monotonic() - started) * 1000)` logged and appended to `session.tool_events` (`tools.py:1116-1124`).
- `_MAX_TOOL_HOPS = 5` (`agent.py:21`) caps tool round-trips per turn; exhausting it returns the fixed fallback *"Let me have someone from Jahid's team follow up with you. Thanks for your time!"* (`agent.py:405`).
- Empty-content guard: a blank `msg.content` becomes *"Sorry, I didn't catch that — could you say that again?"* rather than "send an empty token to TTS (which dead-airs the call)" (`agent.py:396-400`).
- Work that could stall teardown is pushed to Celery: recording polls take up to 60s and "must not hold the websocket-teardown thread" (`relay_server.py:396-402`).

#### 1.5 Barge-in / interruption

Three attributes are stamped onto the relay element from `settings.VOICE` (`relay_server.py:128-133`): `interruptible` (`VOICE_INTERRUPTIBLE`, default `any`), `welcomeGreetingInterruptible` (`VOICE_WELCOME_INTERRUPTIBLE`, default `any`), `interruptSensitivity` (`VOICE_INTERRUPT_SENSITIVITY`, default `high`, `high|medium|low`). **Telnyx does not get `interruptSensitivity`** — `relay_server.py:105-107` notes "It does not use Twilio's interruptSensitivity attribute" — and instead gets `language`, `transcriptionProvider`, plus a nested `<Language …speechModel="nova-3"…/>` element, because "speechModel is only configurable via a nested `<Language>` element (not a top-level attribute)" (`relay_server.py:116-118`).

The barge-in *correction* is the interesting half. The carrier stops TTS on its own; the relay receives `{"type":"interrupt","utteranceUntilInterrupt": "..."}` and calls `agent.apply_interrupt` (`relay_server.py:363-371`), which **rewrites history to match reality**: it walks `session.messages` backwards to the last assistant message that isn't a tool-call turn, and if the actually-spoken prefix differs from the full text, truncates the stored content to the spoken prefix (`agent.py:431-434`) — "so the model doesn't believe it finished a sentence the caller never received". The trailing transcript line is trimmed identically (`agent.py:437-438`), and `llm_meta["interruptions"]` is incremented. It no-ops when no plain assistant turn exists — e.g. a barge-in during the TwiML-driven welcome greeting, which is not part of `session.messages`.

---

### 2. `voice/tools.py` — the structured tool contract (the LLM's entire action surface)

#### 2.1 The contract

Every handler returns a `ToolResult`, never a bare string, "so the same contract works across voice modes (ConversationRelay text tools today, Retell function views, any future mode)" (`tools.py:36-42`).

- `STATUS_SUCCESS = "success"` (`:44`), `STATUS_CONFLICT = "conflict"` (`:45`), `STATUS_INVALID = "invalid_request"` (`:46`), `STATUS_TEMPORARY = "temporary_failure"` (`:47`).
- `@dataclass ToolResult` (`:51`): `status`, `code`, `user_message`, `data: dict`, `internal_details: str`.
- `ToolResult.to_llm_json()` (`:58`) serializes **only** `{status, code, user_message, data}` — `internal_details` is structurally excluded from what the model sees; it exists for logs only.
- Constructors: `_success(code, msg, **data)` (`:65`), `_conflict` (`:69`), `_invalid` (`:73`), `_temporary(code, msg, internal="", **data)` (`:77`).

Semantically: `code` is a stable machine slug; `user_message` is **directive text the LLM phrases its reply from**, not text spoken verbatim — it routinely contains instructions to the model ("Repeat the FULL date and time back… only call finalize_appointment after they explicitly say yes").

#### 2.2 Argument validation

`class _ToolArgs(BaseModel)` with `model_config = ConfigDict(extra="ignore")` (`:334-335`). The rationale (`:328-332`): *"The LLM's function-calling JSON is untrusted input (it's model output, not a fixed contract)… Extra keys are ignored rather than rejected: a stray field the model adds shouldn't fail an otherwise-fine call."* Every field defaults to `""` (or `"normal"` for urgency), so a missing arg degrades to the handler's own missing-field path rather than a validation error. Per-tool models `:338-412`; registry `_ARG_SCHEMAS` `:415-432`.

#### 2.3 Dispatch — `run_tool(session, name, args, tool_call_id="") -> str` (`tools.py:1063`)

Called from `agent.respond` (`agent.py:390`). Order of operations:

1. **Idempotency replay** (`:1071-1074`): if `tool_call_id` is already in `session.executed_tool_calls`, log and return the cached payload — *"so a repeated finalize/mark_dnc/send can never double its side effect."*
2. **Unknown tool** → `_invalid("unknown_tool", f"Unknown tool {name}.")` (`:1083`).
3. **Schema validation** → on `ValidationError`, logs the raw args and returns `_invalid("malformed_arguments", "I didn't quite catch that — could you repeat the day and time?")` (`:1090-1095`).
4. **Execute**, with a str→ToolResult safety net (`:1100-1101`).
5. **Exception ladder** (`:1102-1114`): `scheduling.BookingError` → `_conflict(exc.code, …)`; `(ConnectionError, TimeoutError)` → `_temporary("network_error", …)`; bare `Exception` → `_temporary("internal_error", …)` with `internal=str(exc)`.
6. **Trace + log** (`:1116-1124`), then `_remember(result.to_llm_json())`.

#### 2.4 Every tool

**1. `check_availability`** — schema `tools.py:86-98`, handler `_check_availability` `:524`.
```json
{"type":"object","properties":{
  "date":{"type":"string","description":"Date as YYYY-MM-DD."},
  "time":{"type":"string","description":"Time like '2:00 PM'. Omit to list the whole day."}},
 "required":["date"]}
```
Policy is *"Ask-first, then 2-alternatives… We never dump a long list of slots"* (`:526-528`). `date` runs through `validate_date_string(date, tenant=tenant)` → `_invalid("invalid_date", …)`. All lookups splat `_preference_kwargs(session)`. Returns:
- date+time free → `_success("slot_available", "{when} is AVAILABLE. Confirm it in one short sentence, then hold it.", slot=f"{date}T{hm}:00", timezone=tz)`
- taken, alternatives exist → `_conflict("slot_conflict", …offer ONLY these two closest times…, alternatives=[iso,…])`
- taken, nothing soon → `_conflict("no_availability", …)`
- date but no time → `_invalid("missing_time", …)` (+ 2-slot fallback string)
- neither → `_invalid("missing_datetime", "No day or time chosen yet… do not read a list.")`

**2. `update_scheduling_preferences`** — schema `:102-123`, handler `_update_scheduling_preferences` `:601`. Args (all optional, no `required`): `exclude_weekday`, `exclude_date`, `prefer_weekday`, `preferred_period`, `earliest_time`, `latest_time`, `caller_timezone`. Weekday names → ints via `_weekday_from_name` (`:595`); times normalized with `_norm_time`; `caller_timezone` accepted **only if `is_valid_zone()`**, and stamps `session.caller_timezone_source = "stated"` (`:630-636`). Returns `_success("preferences_updated", "Noted: {…}. Every availability check will now respect this.", noted=[…])` or `_invalid("no_preference", …)` when nothing recognizable was passed.

**3. `clear_scheduling_preference`** — schema `:126-140` (`field`, required), handler `:645`. Resettable set: `excluded_weekdays`, `excluded_dates`, `preferred_weekdays`, `preferred_period`, `earliest_time`, `latest_time`, plus `"all"`. `"all"` also resets `session.hesitation_count = 0` — *"topic reset — the nudge cap starts fresh too"* (`:656`). Returns `_success("preferences_cleared")` / `_success("preference_cleared", field=field)` / `_invalid("unknown_field", …)`.

**4. `note_hesitation`** — schema `:144-150`, **no args** (`{"type":"object","properties":{}}`), handler `:667`. `_NUDGE_CAP = 2` (`:664`) — *"'one gentle nudge, then grace' — the 2nd hesitation trips the hard stop"*. First call → `_success("hesitation_noted", "…You may give ONE soft, benefit-based nudge…", hesitation_count=n)`. At/over cap → `_success("nudge_cap_reached", "STOP proposing times or nudging further… Back off gracefully: offer a callback…, or create_human_followup, and let them go without pressure.", hesitation_count=n)`. Rationale (`:668-670`): *"the prompt already says one nudge then grace, but nothing stops a drifting model from nudging twice."*

**5. `hold_appointment_slot`** — schema `:156-168` (`date`, `time`, both required), handler `:686`. Soft-hold only. Guards: `_invalid("no_lead", …)`; `validate_date_string` → `_invalid("invalid_date", …)`; `_compose_start_iso` empty → `_invalid("missing_datetime", …)`. Calls `booking.hold_appointment_slot(lead=, start=, event_type=, tz=)` (`crm/services/booking.py:64`; `HOLD_TTL_MINUTES = 10`). Errors: `BookingError` → `_conflict(exc.code, …)`; other → `_temporary("hold_failed", …, internal=str(exc))`. Success sets `session.slot_hold_id` and returns `_success("slot_held", "HELD (not booked yet) for {when}. Repeat the FULL date and time back to the caller word for word and ask them to confirm — only call finalize_appointment after they explicitly say yes.", hold_id=, start=, timezone=)`. The confirmation gate is enforced *in the return text* so "the model can't skip straight to booking" (`:688-689`).

**6. `finalize_appointment`** — schema `:174-185` (`name`, `email`, `summary`; **no required**), handler `:727`. *"the ONLY way an Appointment is ever created from a live call"* (`:728-729`). Requires a live `SlotHold` with `status=SlotHoldStatus.ACTIVE` → else `_invalid("no_active_hold", …)` (two variants). Splits the name via `_split_name`, normalizes email via `normalize_email`. Calls `booking.finalize_appointment(hold, first_name=, last_name=, email=, summary=, is_test=)`. Errors: `BookingError` → `_conflict(exc.code, …)`; other → `_temporary("booking_failed", …)`. On success: sets `session.appointment_id`, clears `slot_hold_id`, resets `hesitation_count = 0` (*"they committed"*), writes `audit.log("appointment.book", …, via="voice_tool")`. **Test mode short-circuits notification**: `_success("booked", "… (test appointment saved; no real text/email is sent in test mode).", appointment_id=)`; live mode calls `notify_booking(appt, kind="confirmation")` then returns `_success("booked", "BOOKED for {when}. Tell the customer it's confirmed and they'll get a text and email.", appointment_id=)`.

**7. `reschedule_appointment`** — schema `:190-201` (`date`, `time`, required), handler `:790`. Finds `lead.appointments.filter(status="booked", start_time__gte=djtz.now()).order_by("start_time").first()` → else `_invalid("no_upcoming_appointment", "…Offer to book a NEW one instead…")`. `scheduling.reschedule_booking(appt, start, tz)`; on `BookingError` re-offers exactly two alternatives (same policy as `check_availability`) → `_conflict(exc.code, …, alternatives=[…])`. Success: `audit.log("appointment.reschedule", …)`, `notify_booking(appt, kind="confirmation", email_kind="reschedule_confirm")` unless test, → `_success("rescheduled", …, appointment_id=)`.

**8. `send_notification`** — schema `:206-212` (`summary`, required), handler `:846`. Deliberately inert: stashes `session.summary = str(summary)[:5000]` and returns `_success("noted", "Noted.")`. The comment records the bug it fixed (`:847-849`): *"Previously each call created a NEW 'notification' CallLog — the agent calls this repeatedly per call, which spammed duplicate rows on the lead."*

**9. `lookup_info`** — schema `:218-227` (`query`, required), handler `:855`. → `rag.context_for(query, tenant=_session_tenant(session))`. Miss → `_success("not_found", "No approved info found. Say you'll have Jahid or the team confirm the details; do not guess.")`. Hit → `_success("found", "Answer ONLY from the approved info below; do not add anything…\n\n" + ctx)`. Note both outcomes are `success` — a miss is not an error, it's a directive.

**10. `lookup_current_info`** — schema `:232-241` (`query`, required), handler `:868`. Search-router **stub**. `crm/services/web_search.search()` returns `None` while `WEB_SEARCH_API_KEY` is unset, yielding `_success("no_live_access", "You don't have live access to that information right now. Say so honestly and offer to have Jahid's team follow up… never guess at current facts.")`. With a provider wired: `_success("found", "Answer ONLY from the result below…")`.

**11. `mark_dnc`** — schema `:246-254` (`reason`, optional), handler `:887`. Calls `revoke_all(lead, source="voice-call", note=reason[:500])` — *"flips is_dnc + all consents + writes Consent audit rows"* — then `audit.log("lead.dnc", …)` and arms `session.pending_end = {"reason": "hangup"}`. Returns `_success("dnc_recorded", "…Acknowledge briefly and politely; the call will end after your reply. Do not try to continue the sales conversation.")`. No lead → `_invalid("no_lead", …)`.

**12. `end_call`** — schema `:258-266` (`reason`, optional), handler `:907`. Sets `session.pending_end = {"reason": "hangup"}` → `_success("ending", "The call will end after your next reply — say a brief, warm goodbye now.")`. Cannot fail.

**13. `transfer_call`** — schema `:270-277`, **no args**, handler `:915`. Number = `cfg.transfer_number` else `settings.TRANSFER_NUMBER_DEFAULT` (`config/settings.py:231`, default `+12672410849`). **No number → `_temporary("no_transfer_number", "No one is available to transfer to right now — do NOT say you are transferring them. Offer a callback or an appointment instead.")`** — the coded half of spec P1.9 *"never claims it transferred unless the backend confirms"*; the schema description repeats the same rule to the model. Success arms `session.pending_end = {"reason":"transfer","to":number}` → `_success("transfer_armed", …, to=number)`.

**14. `schedule_callback`** — schema `:282-293` (`date`, `time`, required), handler `:939`. Validates the date, composes the start, interprets it in the **business** timezone, then writes `lead.callback_datetime`, `lead.status = "callback"`, `lead.next_action = f"callback requested for {when_dt:%Y-%m-%d %H:%M} {tz}"`, `audit.log("lead.callback", …)`. → `_success("callback_scheduled", …, callback_at=iso)`. Guards: `_invalid("no_lead")`, `_invalid("invalid_date")`, `_invalid("missing_datetime")`.

**15. `cancel_appointment`** — schema `:298-305` (`reason`, optional), handler `:976`. Cancels the next upcoming booked appointment via `scheduling.cancel_booking(appt)`, clears `session.appointment_id` if it matches, `audit.log("appointment.cancel", …)`. → `_success("cancelled", "CANCELLED the appointment that was set for {when}…offer to rebook…", appointment_id=)`. Guards: `_invalid("no_lead")`, `_invalid("no_upcoming_appointment")`.

**16. `create_human_followup`** — schema `:310-324` (`summary` required, `urgency` optional), handler `:1007`. `urgency` is clamped server-side to `high|normal|low`, defaulting to `normal` (`:1020-1022`). Creates `Task(tenant=, user=getattr(tenant,"owner",None), title=f"[{urgency.upper()}] Follow up: {lead.full_name or lead.phone}", notes=…[:4000])`, sets `lead.next_action = "human follow-up requested"`, `audit.log("lead.human_followup", …)`. → `_success("followup_created", …, task_id=)`. Guards: `_invalid("no_lead")`, `_invalid("missing_summary")`.

#### 2.5 Remaining functions in `tools.py`

- `_session_tenant(session)` `:437` — `tenancy.resolve_tenant(session.tenant_id)`. Used by nearly every handler.
- `get_lead(session)` `:443` — resolve by `lead_id` (tenant-scoped) → else by `normalize_phone(session.phone)` → else **create**. The consent rule (`:461-464`): *"Consent on creation (Part P2.8): calling us is NOT consent to be marketed to."* An unknown inbound caller gets `lead_source="manual"`, `voice_consent=False`; only the browser sandbox self-consents (`lead_source="test"`, `voice_consent=is_test`). Called by `agent.init_session` and most handlers.
- `_tz_event(lead)` `:477` — `(scheduling.business_timezone(tenant), _event_type_for_lead(lead))`. Prevents *"a far-tz caller's '11 AM' from booking a middle-of-the-night appointment."*
- `_speak_when(dt, tz, lead=None, session=None)` `:486` — `"Friday Jul 17 at 11:00 AM Eastern Time"` + caller-local equivalent. Always a named zone via `spoken_zone_name`, *"never a bare offset or a DST-ambiguous abbreviation like 'EST' (Part P1.1)"*. Precedence: `session.caller_timezone` (stated this call) **over** `lead.timezone` (area-code-inferred, "can be wrong").
- `_preference_kwargs(session)` `:510` — the six-key dict splatted into `scheduling.get_slots`.
- `_spoken(slots)` `:590` — `"; ".join(...)` / `"no open slots soon"`. **Currently unreferenced** by any handler (`_offer` superseded it).
- `_weekday_from_name(name)` `:595` — Monday=0 … Sunday=6, else `None`.
- Local closures inside `_check_availability`: `_two_nearest(on_date=None)` `:546`, `_offer(slots)` `:555`.
- Imports reused wholesale from the REST function views (`:20-28`): `_compose_start_iso`, `_day_slots`, `_event_type_for_lead`, `_fmt_time`, `_norm_time`, `_pretty_date`, `_split_name` — *"Pure reuse… (no HTTP self-call)"*.

---

### 3. `voice/agent.py` — the brain

| Function | Line | Behavior |
|---|---|---|
| `_default_prompt()` | `:25` | `@lru_cache(maxsize=1)` read of `_PROMPT_PATH` = `BASE_DIR/knowledge/agent_prompt_realestate.md` (`:20`). Fallback string: `"You are Hailey, a friendly real estate scheduling assistant for Jahid Khan."` |
| `_base_prompt(tenant=None)` | `:32` | `TenantConfig.agent_prompt` if set, else the bundled default. |
| `_client()` | `:40` | `OpenAI(api_key=tenancy.openai_key())`; raises `RuntimeError("OPENAI_API_KEY is not configured")`. |
| `_tz_for(tenant)` | `:49` | `cfg.timezone` → `settings.TIME_ZONE` → `"America/New_York"`. |
| `_substitutions(lead, tenant)` | `:54` | Values for `{{…}}`: `name`, `first_name` (→ `"there"`), `service_interest` (→ `"your inquiry"`), `email`, `phone`, `business_name` (→ `"our team"`), `agent_name` (→ `"Hailey"`), `transfer_number_default`, `transfer_number_fallback`. |
| `_render(template, subs)` | `:73` | `re.sub(r"\{\{\s*([a-z_]+)\s*\}\}", …)` — *"leave unknown ones blank rather than literal."* |
| `_next_slots_line(lead, tenant, tz)` | `:80` | Real `scheduling.get_slots(..., limit=3)` over 14 days → *"- The next real openings are: …"*; on any failure, the safe line *"- Call check_availability to find real openings before proposing a time."* |
| `_date_context(lead, tenant)` | `:99` | The anti-hallucination block. Emits 14 literal `Weekday YYYY-MM-DD` rows tagged `(today)`/`(tomorrow)`, *"Use ONLY these exact weekday↔date pairs. NEVER work out a day of the week yourself"*, a `"next <weekday>" = the SECOND matching row` rule, and an explicit ban: *"NEVER output a literal placeholder like {{tomorrow_date}}"*. When `lead.timezone` differs from the business tz it prepends the caller's local "now" so *"'today'/'tomorrow' from the caller's mouth is not resolved a day off."* |
| `_script_context(script)` | `:144` | Renders the pre-call plan: opening, `goals[:6]`, `questions[:8]`, `objections[:6]` (dict → `If they say "{trigger}": {response}`), `talking_points[:6]`. |
| `_kb_facts(tenant, limit_chars=3200)` | `:170` | **Inlines `KnowledgeChunk.objects.filter(tenant=tenant, source="faq.md")` directly, bypassing similarity scoring.** Rationale (`:171-179`): a broad query can fall below `min_score`; compliance guardrails and "noisy website crawl text (SPA sites yield near-empty chunks)" are deliberately excluded. |
| `_history_context(lead)` | `:198` | Returning-caller memory: last call's summary/disposition (`[:400]`) + next `status="booked"` appointment, with *"(they can reschedule it — use the reschedule_appointment tool)"*. |
| `_direction_context(direction)` | `:230` | See below. |
| `system_prompt(lead, tenant=None, script=None, direction="outbound")` | `:252` | Assembly (see below). |
| `_resolve_call_script(session, lead)` | `:292` | `CallLog.filter(retell_call_id=f"{prefix}:{sid}").only("script")` → else `lead.call_script` → else `{}`. Never raises. |
| `init_session(session)` | `:312` | Resolves tenant + lead + script, sets `session.script`, builds the prompt, seeds `session.messages = [{"role":"system","content":prompt}]`, and stamps `llm_meta["prompt_version"] = sha256(prompt)[:12]`. |
| `_meter_tokens(session, resp)` | `:329` | Skips test sessions/no-tenant; `usage.record(tenant, "llm_tokens", resp.usage.total_tokens)`. Silently swallows all errors. |
| `respond(session, user_text)` | `:347` | The turn loop. |
| `apply_interrupt(session, utterance_until_interrupt)` | `:410` | Barge-in history rewrite (§1.5). |

**Direction-awareness** (`:230-249`) is a first-class prompt section, motivated by a real failure: *"Without this the model can slip into receptionist mode ('how can I help you today?') on a call WE placed."* Inbound → `"## THIS IS AN INBOUND CALL — the customer called US."` + INCOMING CALL FLOW. Outbound (the default for any non-`"inbound"` value) → `"## THIS IS AN OUTBOUND CALL — YOU placed this call…"` with a hard ban on "how can I help you?", an instruction to lead, and a scripted anti-stall line for generic caller responses ("hello", "yeah", "okay"). Direction flows: `_twiml` derives it (`relay_server.py:69`) → `<Parameter name="direction">` → `state.get_or_create(direction=…)` → `init_session` (`agent.py:322`) → `postcall` trace.

**Prompt assembly order** (`system_prompt`, `:252-289`): rendered base → `_direction_context` → `_date_context` → "Known caller context" (name/phone/email/service interest, or "no caller record yet") → `_history_context` → `_script_context` → `_kb_facts` under *"## Approved facts about the business — state these DIRECTLY and warmly when asked"* → two trailing rules: speak in short spoken sentences / never invent availability, and answer facts from Approved facts → `lookup_info` → *"Give NO legal, tax, mortgage, valuation, or price advice."*

**Prompt versioning:** `hashlib.sha256(prompt.encode()).hexdigest()[:12]` (`agent.py:326`), stored in `llm_meta["prompt_version"]`, copied to `CallLog.prompt_version` and into `CallLog.trace["llm"]` — *"tie the call to the exact prompt text that was live"* (`agent.py:324`). Note the hash covers the **fully rendered** prompt, so date context and KB facts make it change per call.

**Turn handling** (`respond`, `:347-407`): lazy `init_session`; append user to both `session.messages` and `session.transcript`; loop ≤ `_MAX_TOOL_HOPS`; `client.chat.completions.create(model=tenancy.openai_model(), messages=session.messages, tools=tools.OPENAI_TOOLS, temperature=0.5)`. On `msg.tool_calls`: append the assistant turn with `tool_calls=[tc.model_dump() …]`, then for each call `json.loads(tc.function.arguments or "{}")` — **`JSONDecodeError` degrades to `args = {}`** (`:387-388`), not a crash — dispatch `tools.run_tool(session, tc.function.name, args, tool_call_id=tc.id)`, append `{"role":"tool","tool_call_id":tc.id,"content":result}`, and `continue`. Otherwise return the text.

---

### 4. `voice/state.py` — live-call state

**Backends** (`:90-107`): Redis when `settings.REDIS_URL` is set **and** `_redis.ping()` succeeds → `_USE_REDIS = True`, log *"Voice sessions backed by Redis"*; on any exception it logs *"REDIS_URL set but unreachable — falling back to in-memory sessions"* and uses the module-level `_SESSIONS: dict[str, Session]`. Redis makes the relay stateless across "multiple uvicorn workers / replicas behind a load balancer"; in-memory is single-process dev only.

**Key + TTL:** `_KEY = "voice:session:{}"` (`:92`) → `voice:session:{call_sid}`; written with `ex=settings.VOICE_SESSION_TTL` = `VOICE_SESSION_TTL`, default **3600s** (`config/settings.py:106`).

**`Session` dataclass (`:24-87`) — every key:**

- Identity: `call_sid`, `lead_id`, `tenant_id`, `phone`, `provider` (`twilio/telnyx/retell` — "used to match the CallLog row"), `direction` (default `"outbound"`), `is_test`.
- Conversation: `messages` (OpenAI list), `transcript` (`[(role, text)]`), `script`, `summary` (from `send_notification`), `appointment_id`, `ended`, `last_activity`.
- Scheduling prefs (P1.2/P1.3): `caller_timezone`, `caller_timezone_source` (`"stated"|"inferred"|"default"|""`), `excluded_weekdays` (ints 0-6, Mon=0), `excluded_dates` (`["YYYY-MM-DD"]`), `preferred_weekdays`, `preferred_period`, `earliest_time`/`latest_time` (`"HH:MM"` 24h, business-tz), `candidate_slots` (declared `:49`; **never written by any handler**), `slot_hold_id`.
- Call control: `pending_end` — `{"reason":"hangup"}` or `{"reason":"transfer","to":"+1…"}`; `executed_tool_calls` — `tool_call_id → serialized result`, *"so it can never double-book / double-text / double-DNC."*
- Trace: `tool_events`, `llm_meta`.
- `hesitation_count` — bumped by `note_hesitation`, reset by `finalize_appointment` and `clear_scheduling_preference("all")`.

**Serialization:** `to_json()` `:79` = `json.dumps(asdict(self))`. `from_json(raw)` `:83` re-tuples the transcript — *"JSON turns transcript tuples into lists — normalize back to tuples."*

**API:** `get_or_create(call_sid, **kw)` `:110` (Redis: GET → hydrate or create+save; memory: dict lookup, stamping `last_activity` on create). `save(session)` `:126` — *"Always stamps last_activity, so every save() call site — setup, each prompt (interim AND final), interrupt — doubles as the call's heartbeat."* `pop(call_sid)` `:135` — GET+DELETE (Redis) or `dict.pop`.

**Stale sweep support:** `_session_summary(data)` `:144` reduces a session to `{"exact_key": f"{provider}:{call_sid}", "lead_id": int|None, "last_activity": float}`. The comment (`:154-162`) documents why `exact_key` alone is insufficient: *"Telnyx exposes two different ids for one outbound call (the `v3:…` TeXML CallSid the CallLog row is keyed by, vs. the UUID the websocket `setup` message carries)… so this key legitimately won't match for Telnyx outbound calls; lead_id below is the fallback."* `active_sessions()` `:166` returns non-`ended` sessions (Redis `scan_iter` over `voice:session:*`, guarded by try/except; else the dict).

**Consumer:** `crm/services/scheduler.py:95-123`. `STALE_CALL_MINUTES = 3`, `LIVE_SESSION_MAX_SILENCE_SECONDS = 300` (`scheduler.py:28-29`). It selects `CallLog.objects.filter(status="ongoing", transcript="", created_at__lt=cutoff)` and skips a row if (1) `retell_call_id` is in `live_exact_keys`, or (2) the lead's newest heartbeat is < 300s old; otherwise `mark_no_answer(call, now)`. Visibility "requires running inside the relay process (default) or Redis-backed sessions when using `manage.py run_scheduler` as a separate process."

---

### 5. `voice/rag.py` + `voice/ingest.py` + `voice/extract.py` — knowledge

**Model & metric.** *"OpenAI embeddings + pure-Python cosine similarity over KnowledgeChunk rows. No external vector DB — fine for a small, curated KB"* (`rag.py:1-3`). Embedding model: `tenancy.embed_model()` → `PlatformSetting.embed_model` → `KB["EMBED_MODEL"]` = `KB_EMBED_MODEL`, default **`text-embedding-3-small`** (`config/settings.py:315`).

| Function | Line | Notes |
|---|---|---|
| `rag._client()` | `:14` | OpenAI client from `tenancy.openai_key()`. |
| `rag.embed(texts)` | `:25` | `embeddings.create(model=tenancy.embed_model(), input=texts)`; `[]` for empty input. |
| `rag.embed_one(text)` | `:35` | `embed([text])[0]`. |
| `rag.chunk_text(text, max_chars=600, overlap=80)` | `:44` | Paragraph-first packing to ~600 chars with an 80-char tail carried forward; a single over-long paragraph is hard-sliced in a `while` loop. Then a junk filter/dedupe on a whitespace-normalized lowercase key: `MIN_CHUNK_CHARS = 40` (`:41`) and exact dupes dropped, order preserved. |
| `rag.html_to_text(html)` | `:80` | Extracts `<title>` as `# …`, `meta[name=description]`, `og:description`, `og:title`, and JSON-LD (`name`, `description`, `address`, `telephone`, `areaServed`) — *"often the ONLY real content a JS-rendered (SPA) page ships in its raw HTML"*. Decomposes `script/style/noscript/header/footer/nav/svg`; rewrites `h1/h2/h3` to `## …` so "chunk boundaries keep their section context". |
| `rag._cosine(a, b)` | `:132` | Pure Python; returns `0.0` on empty/length-mismatch/zero-norm. |
| `rag.search(query, k=None, min_score=None, tenant=None)` | `:141` | **Loads every chunk** (`rows = list(qs)`, tenant-filtered) into memory, embeds the query, scores all, sorts descending, takes `[:k]`, then filters `s >= min_score`. Defaults `k = settings.KB["TOP_K"]` = **4** (`KB_TOP_K`) and `min_score = settings.KB["MIN_SCORE"]` = **0.25** (`KB_MIN_SCORE`). A failed query embedding logs and returns `[]`. |
| `rag.context_for(query, tenant=None)` | `:165` | `"\n\n---\n".join(f"[{r.source}] {r.text}")`, `""` on no hits. |

**Prompt injection — two distinct paths:**
1. **Retrieval at call time:** `lookup_info` → `rag.context_for` → wrapped in *"Answer ONLY from the approved info below"* (`tools.py:855-865`). `script.generate_call_script` uses the same path pre-call (`script.py:124`).
2. **Static inlining:** `agent._kb_facts` bypasses retrieval entirely, pasting `source="faq.md"` chunks (≤3200 chars) straight into the system prompt — the code's stated reason (`agent.py:276-277`): *"gpt-4o-mini is unreliable at proactively calling lookup_info, and a broad RAG query can fall below min-score."*

**`voice/ingest.py`:**
- `_gather_default_files()` `:21` — chunks bundled `knowledge/*.md` from `KB["FILES"] = ["faq.md", "compliance.md"]` (`config/settings.py:317`), emitting `(fname, fname, chunk)`.
- `_gather_for_tenant(tenant, include_default_files=False)` `:33` — collects `KnowledgeSource` rows plus `TenantConfig.kb_website_url` as an implicit website source if not already listed. Websites → `extract.crawl_website(src.url, max_pages=KB["MAX_CRAWL_PAGES"])` (default **25**), chunking each page under its own URL as `source`; a zero-chunk crawl sets the actionable status `"error: little text — JS-rendered site? Add a PDF/FAQ instead"`. Files → `extract.extract_source(...)` → `rag.chunk_text`. Per-source failures are caught and recorded as `src.status = f"error: {exc}"[:40]`, never aborting the run.
- `rebuild_knowledge(tenant, include_default_files=False)` `:90` — cross-source dedupe on normalized text ("multiple URLs of the same site often serve identical text (e.g. a bot-protection interstitial on every page)"), embeds in **batches of 64** (`:110-111`), then inside `transaction.atomic()` deletes **only that tenant's** chunks and `bulk_create`s the new ones. Two ordering invariants are called out (`:113-115`): *"Per-tenant replace (NOT global) — fixes the cross-tenant delete leak"* and *"Embeddings are computed above, BEFORE this block, so an embed failure never deletes."* Updates `cfg.kb_last_ingested`; returns `{"created": n, "sources": n}`. Callers: `crm/management/commands/ingest_knowledge.py:38`, `tenants/kb_views.py:99` ("Rebuild" button).

**`voice/extract.py`** — source text extraction (`ExtractError` `:17`; `MAX_FILE_BYTES = 10 * 1024 * 1024` `:13` enforced by `tenants/kb_views.py:55`; `ALLOWED_EXTENSIONS` `:14`):
- `validate_file_magic(fileobj, kind)` `:31` — `_MAGIC` (`:23-28`): pdf `%PDF` @0, docx `PK\x03\x04` @0, markdown/txt none. *"Raises ExtractError for mismatches so a renamed .exe cannot be processed."* Text kinds get a heuristic instead: >10% NUL bytes in the first 512 → `"appears to be binary data"`. Always `seek(0)`. Called by `tenants/kb_views.py:59`.
- `extract_pdf(fileobj)` `:60` — `pypdf.PdfReader`; prefixes each page `## p.{i}`; raises `"PDF contains no extractable text (scanned/image-only?)"` if empty.
- `extract_docx(fileobj)` `:75` — `python-docx` paragraphs **plus table cells** joined `" | "`.
- `extract_text_file(fileobj)` `:92` — `utf-8` decode with `errors="replace"`.
- `extract_website(url)` `:99` — **`is_safe_public_url` first**, then `requests.get(timeout=20, UA="Mozilla/5.0")` → `rag.html_to_text`.
- `crawl_website(start_url, max_pages=25)` `:116` — BFS `deque`, same-host only (`p.netloc == host`), re-guards **every** dequeued URL (`:142`), skips non-`html` `Content-Type`, strips fragments/trailing slash, skips `_SKIP_SUFFIXES` (`:112-113`), tolerates per-page failures.
- `extract_source(*, kind, fileobj=None, url="")` `:171` — dispatch by `KnowledgeSource.kind`.
- `kind_for_filename(name)` `:186` — note `.txt` maps to `"markdown"` (`:196`), not `"txt"`.

---

### 6. `voice/postcall.py` — post-call extraction, trace, disposition

`save_call(session)` (`:13`), called only from `relay_server._finalize` (`:392`):

1. **Tenant-scoped lead load** (`:15-25`); returns early with no lead.
2. `transcript = "\n".join(f"{role}: {text}" …)`; `booked = session.appointment_id is not None`.
3. `disposition = _derive_disposition(session, lead, booked)`.
4. `summary = _ai_summary(session, transcript)`.
5. **Trace JSON → `CallLog.trace`** (`:44-55`), exactly:
```python
{
  "tool_events": [ {"tool","status","code","latency_ms","ts"}, … ],
  "llm": {"model","prompt_version","turns","llm_latency_ms_total","interruptions"},
  "preferences": {"excluded_weekdays","excluded_dates","preferred_period","caller_timezone"},
  "pending_end": {"reason", ...},
  "direction": "inbound"|"outbound",
}
```
   Purpose (`state.py:64-66`): *"support can see per-call what ran, what failed, and how slow it was without reading raw server logs"*; the `preferences` snapshot is what "the evaluator needs (e.g. excluded-day compliance)" (`postcall.py:41-42`).
6. **CallLog reconciliation — tiered, not create-or-update** (`:68-80`): exact `retell_call_id == f"{prefix}:{session.call_sid}"`, else *the most recent still-open row for this lead+provider* (`.exclude(status__in=["ended","failed"])`). The reason (`:33-37`): *"Telnyx exposes TWO ids — the REST dial returns `call_control_id` (v3:…) while the ConversationRelay `setup` gives a different `CallSid` — so an exact id match alone would spawn a duplicate."* The fallback row "also carries the pre-call script + the real created_at → duration". `defaults` sets `tenant, lead, provider, call_type="qualify", status="ended", disposition, transcript, summary, trace, prompt_version`.
7. **Duration + metering** (`:82-91`): `duration_seconds` from `created_at → now`, `ended_at = now`, `usage.record(tenant, "call_minutes", round(seconds/60.0, 2), call_log=)`.
8. **Scoring with authority carve-outs** (`:93-107`): `score_lead(disposition=disposition, collected={})` sets `urgency_score`; but `lead.status` is **not** overwritten when it is `"dnc"` or `"callback"`, nor is `next_action` — *"Statuses that a TOOL set mid-call as the caller's explicit choice… are authoritative… (previously a mid-call 'stop calling me' got its status flipped back to a sales status right here)."* Also `lead.next_retry_at = None` — "the call connected — cancel any pending no-answer retry".
9. `_post_call_sms(...)`, then (non-test) `db_transaction.on_commit(lambda: analyze_call_task.delay(call_log.id))` for call-quality evaluation (P2.5).

**`_derive_disposition(session, lead, booked)`** (`:123`) — strict precedence, replacing what was *"previously hardcoded to BOOKED-or-QUALIFIED_MANUAL, which made disposition-based routing impossible"*:

| Condition | Disposition |
|---|---|
| `booked` | `Disposition.BOOKED` |
| `lead.is_dnc` | `Disposition.DO_NOT_CONTACT` |
| `session.pending_end["reason"] == "transfer"` | `Disposition.TRANSFERRED` |
| `lead.status == "callback" and lead.callback_datetime` | `Disposition.CALLBACK` |
| otherwise | `Disposition.QUALIFIED_MANUAL` |

**`_post_call_sms(lead, session, summary, disposition)`** (`:148`) — skipped for tests and when `not any(role == "user" …)` ("nobody spoke — the no-answer flow covers this"). Routing: `BOOKED → Message.Kind.POST_CALL`, `CALLBACK → CALLBACK_CONFIRM`, `QUALIFIED_MANUAL → FOLLOWUP`, **everything else → no message**: *"a wrong number must never get a sales recap, and a DNC request gets silence, not a goodbye text."* Context: `first_name`, `summary` (via `_short`), and `when`/`event_type`/`meet_link` from the Appointment, or `when` from `lead.callback_datetime` in the business tz.

**Other:** `_short(text, limit=240)` `:138` — trims at a `". "` boundary if past char 40, else ellipsis. `_summary(session)` `:204` — first assistant line, `[:500]`, "cheap, no extra LLM call". `_ai_summary(session, transcript)` `:210` — the real structured extraction: skips transcripts under 80 chars; one `chat.completions.create(model=tenancy.openai_model(), temperature=0.2)` over `transcript[:12000]` with the fixed system instruction *"…as a CRM note. 3-5 short sentences covering: (1) what the caller wanted, (2) key details/answers collected, (3) the outcome (booked/rescheduled/callback/no interest), (4) any follow-ups for the team. Plain text only."*, result `[:2000]`. Three-level fallback: LLM → `session.summary` (the agent's own `send_notification` recap) → `_summary(session)`.

---

### 7. `voice/recording.py` — fetch / store / checksum / expiry

**Reconciliation principle** (`:12-16`): *"We never trust the carrier's own call-id fields for reconciliation… Instead we stamp OUR OWN identifiers (provider, call_sid, lead_id) onto the recording_status_callback URL when we start the recording."*

| Function | Line | Behavior |
|---|---|---|
| `start_recording(session)` | `:26` | **Twilio only.** Telnyx is started at TwiML-fetch time because the ws `setup` callSid is a UUID rejected with `422 "Invalid Call Control ID" (confirmed live)`. Never raises. |
| `_mark_pending(provider, call_sid, lead_id)` | `:44` | `recording_status = "pending"` — *"the frontend renders the processing spinner ONLY for this status, never guesses."* |
| `_callback_url(provider, session)` | `:53` | `{PUBLIC_BASE_URL}/api/webhooks/recording/{provider}?call_sid=…&lead_id=…` — the **Django** base, not the relay's. |
| `_start_twilio_recording(session)` | `:63` | `Client(...).calls(sid).recordings.create(recording_channels="dual", recording_status_callback=…, recording_status_callback_event=["completed"])`. |
| `start_telnyx_recording(call_sid, lead_id=None)` | `:80` | `POST https://api.telnyx.com/v2/texml/Accounts/{ACCOUNT_SID}/Calls/{call_sid}/Recordings.json`, Bearer `TELNYX_API_KEY`, `RecordingChannels=dual`. `{account_sid}` is the **Telnyx ACCOUNT sid**, *"confirmed by decoding a live TeXML fetch request; the TeXML app/connection id silently fails here"*. Callback → the **relay's** base, *"the one tunnel guaranteed live"*. |
| `find_call_log(provider, call_sid, lead_id=None)` | `:119` | `retell_call_id == f"{provider}:{call_sid}"` → else newest `lead_id + provider` row. Unlike `save_call`'s matcher it **must match already-`ended` rows** — "the recording callback typically lands seconds after hangup". |
| `fetch_telnyx_recording(call_sid, lead_id=None, timeout_s=60)` | `:133` | Polls the Recordings list every 3s to a deadline, reading `recording_urls.mp3` or `media_url`. **The CallLog is re-resolved inside the loop** because "for inbound calls the row is only created by save_call at hangup, which can land AFTER the recording-ready callback". Timeout with a pending row → `recording_status = "failed"`. |
| `fetch_for_session(call_sid, lead_id=None)` | `:180` | Derives the real `v3:…` sid from `CallLog.retell_call_id`, then delegates. Takes primitives because "task args must be JSON-serializable". |
| `store_recording(call_log, download_url, auth=None, headers=None)` | `:235` | See below. |
| `purge_expired_recordings(retention_days=None)` | `:282` | See below. |

**Celery wrappers** (`:214-232`): `start_telnyx_recording_task`, `fetch_telnyx_recording_task`, `fetch_for_session_task` (all `bind=True, max_retries=3, default_retry_delay=10`), `purge_expired_recordings_task` (beat-scheduled daily, `config/celery.py:25`). The comment is explicit that the durability win is *"the broker redelivering the task to another worker after a crash, not exception-triggered retry"*, since the wrapped functions never raise, and that deterministic `task_id`s give visibility, "not full duplicate-suppression".

**`store_recording` hardening (P1.10):**
- **Idempotent:** `if call_log.recording_file: … return True` — one file even when "the callback AND the post-hangup poll racing".
- **Content-type sanity:** rejects anything not `audio/*` or `application/octet-stream` — stops "an HTML error page as a 'recording'".
- **Size cap:** `RECORDING_MAX_MB` (default **100**, `config/settings.py:126`) → `raise ValueError(f"recording too large …")`.
- **Empty guard:** `"empty recording body"`.
- **Checksum:** `call_log.recording_sha256 = hashlib.sha256(resp.content).hexdigest()` "for later integrity checks (e.g. after a storage migration)".
- Saves as `f"{call_log.pk}.mp3"`, `recording_status = "ready"`. Any failure → `recording_status = "failed"`, return `False`, **never raises** — "webhook handlers must still 200 so the carrier doesn't retry forever".

**Expiry:** `purge_expired_recordings` uses `RECORDING_RETENTION_DAYS` (default **90**, `config/settings.py:127`), selects `recording_status="ready", created_at__lt=cutoff` excluding empty files, and deletes **only the audio** — `recording_status = "expired"` "so the UI explains why playback is gone" while the CallLog's transcript/summary/metadata survive. Returns the purge count.

**Auth quirk both paths encode:** Telnyx mp3 URLs are pre-signed S3 URLs; adding a Bearer header makes S3 reject with **400** — `recording.py:166-167` and `api/views.py:374-376` both pass no headers. Twilio instead needs basic auth: `store_recording(call_log, recording_url + ".mp3", auth=(account_sid, auth_token))` (`api/views.py:365`).

---

### 8. `voice/tenancy.py` + `voice/url_guard.py`

**`tenancy.py`** — *"The OpenAI key is PLATFORM-level (one key, PlatformSetting) with an env fallback. Voice/prompt/Twilio config is PER-TENANT (TenantConfig)… Every lookup degrades gracefully to the legacy global settings.* so single-tenant dev keeps working"* (`:4-8`).

| Function | Line | Resolution chain |
|---|---|---|
| `resolve_tenant(tenant_id)` | `:17` | `Tenant.objects.filter(id=tenant_id).first()`; `None` for a falsy id. |
| `config_for(tenant)` | `:26` | `tenant.config` or `None`. |
| `_platform()` | `:35` | `PlatformSetting.load()`, swallowing errors → `None`. |
| `openai_key()` | `:44` | `PlatformSetting.openai_api_key` → `VOICE["OPENAI_API_KEY"]` (`OPENAI_API_KEY`). |
| `openai_model()` | `:51` | `PlatformSetting.openai_model` → `VOICE["OPENAI_MODEL"]` → `"gpt-4o-mini"`. |
| `embed_model()` | `:58` | `PlatformSetting.embed_model` → `KB["EMBED_MODEL"]` → `"text-embedding-3-small"`. |
| `tts_voice(tenant)` | `:67` | `cfg.tts_voice` → `VOICE["TTS_VOICE"]`. |
| `greeting(tenant, lead)` | `:74` | See below. |
| `twilio_creds(tenant)` | `:95` | `cfg.twilio_configured` → per-tenant triple, else `settings.TWILIO`. |
| `telnyx_creds(tenant)` | `:104` | Per-tenant only if **both** `telnyx_api_key` and `telnyx_from_number` are set; read via `getattr` "so this works whether or not TenantConfig defines them". |
| `telnyx_voice(tenant)` | `:121` | `cfg.telnyx_tts_voice` → `TELNYX["TTS_VOICE"]`. |

`greeting` (`:74-92`) enforces a compliance ordering: a configured `recording_disclosure` is normalized (period appended if missing terminal punctuation) and prepended **before** any greeting — *"disclosure that comes after pleasantries isn't disclosure"* (`:77`). Then `cfg.welcome_greeting` with `{name}` substitution, else the default `"{disclosure}Hi{name}, this is {agent} calling on behalf of {biz}. Is now a good time for a quick chat?"` (`agent` → `"Hailey"`, `biz` → `"Jahid Khan with Coldwell Banker"`).

**Tenant resolution in the voice path** — three entry points, all converging on `tenancy.resolve_tenant`:
1. **Outbound:** `tenant_id` query param → `<Parameter name="tenant_id">` → `session.tenant_id`.
2. **Inbound:** `_tenant_for_number(To)` → `TenantPhoneNumber` (`relay_server.py:45`).
3. **Fallback:** `getattr(lead, "tenant", None)` (`relay_server.py:73-74`, `:91`).

Tenant scoping is then re-applied defensively at each layer rather than trusted from the session: `tools.get_lead` filters `Lead.objects.filter(...)` by tenant on both the id and phone paths (`tools.py:447-458`); `postcall.save_call` re-filters the lead by the session's tenant (`postcall.py:19-23`); `rag.search` filters `KnowledgeChunk` by tenant (`rag.py:150`); `ingest.rebuild_knowledge` deletes per-tenant only (`ingest.py:117`).

**`url_guard.py` — SSRF.** `is_safe_public_url(url) -> (bool, reason)` (`:13`), guarding *"user-supplied KB website URLs"* against "127.0.0.1, 169.254.169.254 cloud metadata, 10/172.16/192.168 ranges" (`:5-6`). Rejections, in order: unparseable URL; `scheme not in ("http","https")`; missing host; DNS failure (`socket.getaddrinfo(host, port or 443/80)`); unparseable address. Then — and this is the load-bearing part — it iterates **every** resolved address ("Resolve every address the host maps to; reject if ANY is non-public") and rejects on `ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified`. Call sites: `extract.extract_website` (`extract.py:100`), `extract.crawl_website` on the seed **and again on every dequeued link** (`extract.py:128`, `:142`), and `tenants/kb_views.py:66` at submit time.

Related output-side guarding elsewhere in the voice path: `_handoff_twiml` sanitizes the transfer number with `re.sub(r"[^+0-9]", "", …)` because *"the number came through JSON on a carrier round-trip, so sanitize rather than trusting it into markup"* (`relay_server.py:209-211`), and defaults to `<Hangup/>` on anything unparseable — *"a broken handoff payload must never leave the caller in dead air on an open line"* (`:198-199`). `_twiml` strips quotes from the greeting (`relay_server.py:93`); `sample_twiml` strips `&<>"` from the spoken text (`relay_server.py:278-279`).

---

### 9. Remaining functions in `voice/relay_server.py` and `voice/script.py`

**`relay_server.py`**

| Function / route | Line | Notes |
|---|---|---|
| `_start_scheduler()` (`@app.on_event("startup")`) | `:29` | *"The relay is the long-lived process, so it hosts the DB-driven scheduler (no-answer retries, 30-min reminders, Google Sheet polling)."* Gated by `SCHEDULER_ENABLED` (`"1"/"true"/"yes"`, default on). |
| `_wss_url()` | `:40` | `VOICE["PUBLIC_BASE"]` → `https→wss` / `http→ws` + `/voice/relay`. |
| `_tenant_for_number(to_number)` | `:45` | Inbound tenant routing. |
| `_twiml(lead_id, tenant_id, to_number="", provider="twilio", from_number="")` | `:55` | Returns `(xml, lead_id)`. One builder for TwiML **and** TeXML — *"the `<Connect><ConversationRelay>` element and its WebSocket text protocol are the same; only the voice ids and a couple of attributes differ."* |
| `twiml(request)` `/voice/twiml` | `:153` | Reads `To`/`From`/`CallSid` from query params, falling back to the form body; dispatches Telnyx recording start. |
| `health()` `/voice/health` | `:191` | `{"status":"ok","wss": _wss_url()}`. |
| `_handoff_twiml(handoff_raw)` | `:196` | `<Dial>` for `reason == "transfer"` with a valid sanitized number, else `<Hangup/>`. |
| `action(request)` `/voice/action` | `:217` | Reads `HandoffData` (query → form). |
| `recording_callback(request)` `/voice/recording-callback` | `:231` | *"We ignore the callback's own payload shape and just pull the recording via the verified Recordings.json path, keyed by our own query params."* Lives on the relay because "its tunnel is the one guaranteed to be publicly reachable". |
| `_start_sample_recording(call_sid)` | `:250` | `RecordingChannels: "single"` for voice samples — fired at TeXML-fetch time, "the one moment we KNOW the call is genuinely answered". |
| `sample_twiml(request)` `/voice/sample-twiml` | `:271` | `<Say voice=…>` + `<Pause length="1"/>` + `<Hangup/>`; the Django twin is `api.views.sample_twiml`. |
| `relay(ws)` `/voice/relay` | `:296` | The WS loop (§1.2). Handles `setup`, `prompt`, `interrupt`, `error`/`close`; catches `WebSocketDisconnect` silently; `finally` → `_finalize`. A `prompt` before `setup` logs `"prompt before setup — ignoring (no session)"` and continues. |
| `_finalize(session)` | `:385` | `ended` guard → `state.pop` → `postcall.save_call` (exception-wrapped) → Telnyx non-test recording backstop. |

**`script.py`** — pre-call plan, injected via `agent.init_session` → `system_prompt(script=…)` → `_script_context`. `SCRIPT_KEYS = ("opening","goals","questions","objections","talking_points")` (`:21`; declarative, unreferenced). Model: `_model()` `:31` → `settings.SCRIPT_MODEL` (`SCRIPT_MODEL`, default `""`) else `tenancy.openai_model()`. `_client()` `:35`. `_lead_brief(lead)` `:44` — name, service interest, source, message`[:400]`, target locations, property type, budget, timeline, financing. `_as_list(v)` `:67` — *"Only real arrays count — a stray string must not be iterated char-by-char."* `_normalize(data)` `:72` — caps `goals[:6]`, `questions[:10]`, `objections[:6]`, `talking_points[:6]`; coerces bare-string objections to `{"trigger":"", "response": …}`. `_fallback_script(lead)` `:94` — the hardcoded generic plan. `generate_call_script(lead, tenant=None)` `:117` — RAG-grounds on the lead's service interest, calls with `temperature=0.4` and `response_format={"type":"json_object"}`, system prompt `_SYS` (`:23`) demanding *"NO legal, tax, mortgage, valuation, or price advice. Output STRICT JSON only."*; accepts the result only if `questions` or `goals` are non-empty, else falls back. `script_for_dial(lead, tenant=None)` `:154` — returns `lead.call_script` if a reviewed draft exists, else generates and persists it "so the dashboard reflects it". Callers: `crm/services/telephony.py:65`, `telephony_telnyx.py:84`, `retell.py:92`.

---

### 10. Configuration reference (from `config/settings.py`, `VOICE_SETUP.md`, `TELNYX_SETUP.md`)

| Env var | Default | Purpose |
|---|---|---|
| `VOICE_PROVIDER` | `twilio` | `twilio \| telnyx \| retell` |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | — / `gpt-4o-mini` | Agent brain (PlatformSetting overrides) |
| `SCRIPT_MODEL` | `""` | Pre-call script model; falls back to `OPENAI_MODEL` |
| `VOICE_PUBLIC_BASE` | `""` | Relay (:8001) public base; `wss://` derived |
| `PUBLIC_BASE_URL` | — | Django (:8000) base — recording webhooks |
| `VOICE_TTS_VOICE` | `en-US-Journey-O` | Twilio ConversationRelay voice |
| `VOICE_INTERRUPTIBLE` / `VOICE_WELCOME_INTERRUPTIBLE` | `any` / `any` | Barge-in (`none\|dtmf\|speech\|any`) |
| `VOICE_INTERRUPT_SENSITIVITY` | `high` | `high\|medium\|low` — **Twilio only** |
| `VOICE_SESSION_TTL` | `3600` | Redis session TTL (seconds) |
| `TELNYX_API_KEY` / `TELNYX_FROM_NUMBER` / `TELNYX_TEXML_APP_ID` / `TELNYX_PUBLIC_KEY` | `""` | Dial + Ed25519 webhook verification |
| `TELNYX_ACCOUNT_SID` | `""` | **Distinct from TEXML_APP_ID** — Recordings sub-resource path param |
| `TELNYX_TTS_VOICE` / `TELNYX_TRANSCRIPTION_PROVIDER` / `TELNYX_SPEECH_MODEL` / `TELNYX_LANGUAGE` | `Telnyx.Natural.abbie` / `deepgram` / `nova-3` / `en` | Carrier STT/TTS |
| `KB_EMBED_MODEL` / `KB_TOP_K` / `KB_MIN_SCORE` / `KB_MAX_CRAWL_PAGES` | `text-embedding-3-small` / `4` / `0.25` / `25` | RAG |
| `RECORDING_MAX_MB` / `RECORDING_RETENTION_DAYS` | `100` / `90` | Recording cap + expiry |
| `TRANSFER_NUMBER_DEFAULT` / `TRANSFER_NUMBER_FALLBACK` | `+12672410849` / `+17182061340` | `transfer_call` + prompt substitutions |
| `SCHEDULER_ENABLED` | `true` | Relay-hosted background scheduler |
| `REDIS_URL` | — | Session backend; unset/unreachable → in-memory |

**Run topology** (`VOICE_SETUP.md:29-39`, `TELNYX_SETUP.md:98-108`): `manage.py runserver` (:8000) + `uvicorn voice.relay_server:app --port 8001` + a Celery worker + `ngrok http 8001` (→ `VOICE_PUBLIC_BASE`) and, for Telnyx, a second `ngrok http 8000` (→ `PUBLIC_BASE_URL`, and the TeXML app's webhook). Health: `GET {VOICE_PUBLIC_BASE}/voice/health`. **Retell is legacy** — `RETELL_SETUP.md` documents the older HTTP-function architecture (`check_availability_cal`, `book_appointment_cal`, `appointment_booking`, `send_notification` posting to `/api/functions/*` with a `Bearer RETELL_FUNCTION_TOKEN` header, plus `/api/webhooks/retell` on `call_analyzed`). `VOICE_SETUP.md:54-62` maps the migration: Retell custom functions → OpenAI tools in `voice/tools.py`; dynamic variables → `agent.system_prompt()`; post-call webhook → `postcall.save_call()`. The prompt file `knowledge/agent_prompt_realestate.md` is shared by both.

---

## Backend — Services, Jobs & Integrations

This section documents `backend/crm/services/`, `backend/crm/utils/`, `backend/crm/tasks.py`, `backend/crm/emails.py`, `backend/crm/admin.py`, and `backend/crm/management/commands/`. Every public and private function is covered with its signature, `file.py:LINE` anchor, internal mechanics, and call sites.

---

### 0. Layer map

| Concern | Module | Entry point |
|---|---|---|
| Availability & booking math | `crm/services/scheduling.py` | `get_slots`, `is_free`, `create_booking` |
| Booking transaction / confirmation gate | `crm/services/booking.py` | `book_for_lead`, `hold_appointment_slot`, `finalize_appointment` |
| Provider selection + dialing | `crm/services/retell.py` → `telephony.py` / `telephony_telnyx.py` | `trigger_outbound_call` |
| SMS / email send | `crm/services/twilio_sms.py`, `crm/services/email_send.py` | `send_sms`, `send_email` |
| Copy | `templates_sms/messages.py`, `crm/emails.py` | `render` |
| Job queue | `crm/tasks.py` (Celery) + `crm/services/scheduler.py` (loop) | `run_pending`, `@shared_task`s |
| Calendar | `crm/services/google_calendar.py` | `sync_events`, `create_meet_event` |
| Call QA | `crm/services/call_evaluator.py` | `evaluate_call`, `analyze_call` |
| Compliance | `crm/utils/consent.py`, `hours.py` | `can_call`, `can_sms`, `can_email` |

The invariant that shapes the whole layer: **`trigger_outbound_call` is the single dialing entry point** (`retell.py:47`), and **`can_call` is the single compliance chokepoint** (`consent.py:10`) — every dialer (admin action, intake, sheet sync, scheduler retry, `test_call`, `/calls/start`) funnels through both.

---

### 1. `crm/services/scheduling.py` — the native calendar (413 lines)

Replaces Cal.com. Availability is computed from a working-hours config minus booked `Appointment`s and `TimeOff` blocks. No external API.

#### 1.1 Config resolution

**`_cfg(tenant=None) -> dict`** — `scheduling.py:46`
Merges `settings.SCHEDULING` with per-tenant overrides. Copies the settings dict (`scheduling.py:51`), then `setdefault`s two keys that **do not exist in `settings.SCHEDULING` at all** (`config/settings.py:235-244`) and so are only ever tenant-supplied or defaulted here:
- `MAX_BOOKING_WINDOW_DAYS` → `90` (`scheduling.py:52`)
- `HOLIDAYS` → `[]` (`scheduling.py:53`)

Then overlays `tenant.config` (`TenantConfig`, Part P1.4) field-by-field, each guarded by an `is not None` / truthiness check so an unset tenant field falls through to the env value (`scheduling.py:56-71`):

| `TenantConfig` field | Overrides cfg key | env fallback |
|---|---|---|
| `open_hour` | `OPEN_HOUR` | `SCHED_OPEN_HOUR` (9) |
| `close_hour` | `CLOSE_HOUR` | `SCHED_CLOSE_HOUR` (18) |
| `workdays` | `WORKDAYS` | `[0,1,2,3,4]` |
| `min_lead_days` | `MIN_LEAD_DAYS` | `SCHED_MIN_LEAD_DAYS` (2) |
| `max_booking_window_days` | `MAX_BOOKING_WINDOW_DAYS` | (90, hardcoded) |
| `slot_step_minutes` | `SLOT_STEP_MINUTES` | `SCHED_SLOT_STEP_MINUTES` (30) |
| `buffer_minutes` | `LEAD_TIME_BUFFER_MINUTES` | `SCHED_BUFFER_MINUTES` (120) |
| `holidays` | `HOLIDAYS` | `[]` |

Note the deliberate rename: `TenantConfig.buffer_minutes` → `LEAD_TIME_BUFFER_MINUTES` (`scheduling.py:69`). Called by `min_start`, `duration_minutes`, `_working_window`, `get_slots`, `is_free`, `create_booking`, and externally by `datetime_resolver.validate_date_string` (`datetime_resolver.py:114`).

**`business_timezone(tenant=None) -> str`** — `scheduling.py:75`
`tenant.config.timezone` if truthy, else `settings.TIME_ZONE`. This is the canonical zone: **all** availability math and stored `Appointment.timezone` use it; a lead's own timezone is display-only. Called by `datetime_resolver.resolve_caller_timezone` (`datetime_resolver.py:83`), `datetime_resolver.resolve_business_timezone` (`:88`), `voice/tools.py:483,531,809,959,990`, `voice/postcall.py:194`.

**`min_start(tenant=None) -> datetime`** — `scheduling.py:85`
The day-after-tomorrow rule. Takes `MIN_LEAD_DAYS` (default 2), resolves the business zone, snaps `dj_tz.now()` to **local midnight** (`scheduling.py:90`), adds `days`. Evaluated in the business timezone, not UTC — so "day after tomorrow" means the business's calendar day.

**`duration_minutes(event_type, tenant=None) -> int`** — `scheduling.py:94`
Three-tier lookup: `tenant.config.event_durations[event_type]` → `_DURATIONS` → `_cfg(tenant)["DEFAULT_SLOT_MINUTES"]` (30).

`_DURATIONS` (`scheduling.py:35-43`), keyed by `EventType` (`crm/models.py:90`):

| `EventType` | value | minutes |
|---|---|---|
| `BUYER` | `buyer_consultation` | 45 |
| `SELLER` | `seller_valuation` | 45 |
| `RENTAL` | `rental_consultation` | 30 |
| `INVESTOR` | `investor_consultation` | 45 |
| `MORTGAGE` | `mortgage_callback` | 20 |
| `FORECLOSURE` | `foreclosure_callback` | 20 |
| `GENERAL` | `general_consultation` | 30 |

Called by `_booked_intervals`, `get_slots`, `is_free`, `create_booking`, `reschedule_booking`, `google_calendar._event_body` (`google_calendar.py:313`), `google_calendar.patch_event_time` (`:376`), `api/views.py:1486`.

**`_resolve_tz(tz) -> ZoneInfo`** — `scheduling.py:103`
`ZoneInfo(tz or settings.TIME_ZONE)`, bare-`except` falling back to `ZoneInfo(settings.TIME_ZONE)`. Never raises — a garbage tz degrades to server default rather than 500ing a live call.

#### 1.2 The busy-interval model

**`_working_window(day_local, cfg=None) -> tuple | None`** — `scheduling.py:110`
Returns `(open_dt, close_dt)` for a local day, or `None` for a non-working day. Checks `day_local.weekday() not in cfg["WORKDAYS"]` (Mon=0) → `None`; else `.replace(hour=OPEN_HOUR, minute=0, second=0, microsecond=0)` and the same for `CLOSE_HOUR`. Hours are whole-hour only — there is no minute granularity in the open/close config.

**`_booked_intervals(start_utc, end_utc, tenant=None, exclude_pk=None) -> list[(dt, dt)]`** — `scheduling.py:123`
The core query (`scheduling.py:129-132`):
```python
Appointment.objects.filter(
    status="booked", is_test=False,
    start_time__lt=end_utc, start_time__gte=start_utc - timedelta(hours=4),
).only("start_time", "event_type")
```
Three things matter here:
- **`is_test=False` is where test appointments are excluded.** A `is_test=True` booking is persisted (so the test flow feels real) but is invisible to every availability path. This single filter is the fix for the divergence described in `booking.py:5-8` — test bookings used to block real slots.
- **The `- timedelta(hours=4)` lookback** is the overlap trick: the DB only indexes `start_time`, not end time, so an appointment that *starts* before the window but *runs into* it must be caught by widening the start-time floor. 4 h is a safe bound over the 45-min max duration.
- Filtering happens on start time; the **actual** interval end is computed in Python per row via `duration_minutes(appt.event_type, tenant=tenant)` (`scheduling.py:141`), because duration is a function of event type and tenant config, not a column.

`tenant` scoping (`:134`) prevents cross-tenant slot blocking. `exclude_pk` (`:136`) drops one row — used by reschedule so an appointment never conflicts with itself.

**`_timeoff_intervals(start_utc, end_utc, tenant=None)`** — `scheduling.py:146`
`TimeOff.objects.filter(start__lt=end_utc, end__gt=start_utc)`. `TimeOff` stores both `start` and `end` (`crm/models.py:581-582`), so this is a true two-sided overlap query with no lookback hack needed. Day-offs **block** availability (`crm/models.py:573`). Tenant-scoped.

**`_busy_intervals(start_utc, end_utc, tenant=None, exclude_pk=None)`** — `scheduling.py:155`
Concatenates booked + time-off. Note `exclude_pk` threads only into `_booked_intervals` — you cannot exclude a `TimeOff`.

**`_overlaps(s, e, intervals) -> bool`** — `scheduling.py:164`
`any(s < ie and e > is_ for (is_, ie) in intervals)` — standard half-open interval overlap. Back-to-back appointments (one ends exactly when the next starts) do **not** overlap.

#### 1.3 Caller preferences

**`_PERIOD_BOUNDS`** — `scheduling.py:168-172`: `morning` = `(0, 12)`, `afternoon` = `(12, 17)`, `evening` = `(17, 24)` (hour ranges, half-open).

**`_slot_allowed_by_preferences(local_dt, *, excluded_weekdays=None, excluded_dates=None, preferred_weekdays=None, preferred_period=None, earliest_time=None, latest_time=None) -> bool`** — `scheduling.py:175`
Evaluates a slot's **local (business-tz)** start against the `Session` preference fields from `voice/state.py:43-44` (Part P1.2). Every param is optional; unset imposes no restriction. Order: excluded weekday (`:182`) → excluded ISO date (`:184`) → preferred weekday whitelist (`:186`) → period bounds (`:188`) → `earliest_time`/`latest_time` parsed as `"HH:MM"` and compared as `(hour, minute)` tuples (`:192-205`). The time parses are wrapped in `except (ValueError, TypeError): pass` — a malformed time string silently imposes no constraint rather than rejecting everything.

#### 1.4 The availability algorithm

**`get_slots(event_type, tz, start_dt, end_dt, limit=3, tenant=None, *, excluded_weekdays=None, excluded_dates=None, preferred_weekdays=None, preferred_period=None, earliest_time=None, latest_time=None) -> list[datetime]`** — `scheduling.py:209`

Returns up to `limit` free tz-aware starts **in the lead's `tz`**. Step by step:

1. **Resolve params** (`:222-228`): `cfg = _cfg(tenant)`; `zone = _resolve_tz(tz)`; `dur = duration_minutes(...)`; `step = cfg["SLOT_STEP_MINUTES"]` **defaulting to `dur`** (`:225`) — so when no step is configured, slots are laid end-to-end at the event's own duration; `buffer_min = cfg["LEAD_TIME_BUFFER_MINUTES"]` (120); `holidays = set(cfg["HOLIDAYS"])`.
2. **Compute the two hard bounds** (`:228-231`):
   - `window_cap = min_start(tenant) + MAX_BOOKING_WINDOW_DAYS` — note the cap is measured **from `min_start`, not from now**.
   - `earliest = max(start_dt, now + buffer_min, min_start(tenant))` — a three-way max, so the strictest of caller request, lead-time buffer, and the day-after-tomorrow policy wins.
   - `end_dt = min(end_dt, window_cap)`.
3. **Fetch busy intervals once** (`:232`): `booked = _busy_intervals(start_dt, end_dt, tenant=tenant)` — a single query pair for the whole scan, not per-day.
4. **Day loop** (`:238`): `day` starts at `earliest` converted to `zone` and snapped to local midnight (`:235`); loop while `day <= end_local` **and** `len(slots) < limit` — it stops the instant it has enough slots.
   - Holiday check by ISO date string (`:239`) → skip the day.
   - `_working_window(day, cfg)` → `None` (weekend/non-workday) → skip.
5. **Slot loop** (`:246`): `cursor = open_dt`; continue while `cursor + dur <= close_dt` — the *whole* appointment must fit inside the window, so a 45-min event never gets offered at 17:30 against an 18:00 close. Each cursor is accepted only if **all three** hold (`:249-255`):
   - `cursor >= earliest` (compared in UTC),
   - `not _overlaps(cursor_utc, cursor_utc + dur, booked)`,
   - `_slot_allowed_by_preferences(cursor, ...)` — evaluated on the **local** datetime, which is why "not Mondays" means the caller's Monday.
   - Advance by `step`, not by `dur` — so with `SLOT_STEP_MINUTES=30` and a 45-min event, candidate starts are 9:00, 9:30, 10:00… and offered slots can overlap each other until one is taken.

**Timezone handling.** Three zones coexist. Day boundaries, working hours, holidays and preferences are evaluated in the **local `zone`**; all overlap math and comparisons are done after `.astimezone(ZoneInfo("UTC"))` (`:247-250`); storage is UTC. The returned datetimes are the local `cursor` objects — tz-aware in `zone`.

**DST caveat:** `_working_window` uses `.replace(hour=...)` on an already-zone-aware midnight (`scheduling.py:118-119`). On a DST transition day this keeps midnight's UTC offset rather than re-normalizing, so open/close can land an hour off on those two days a year.

**`is_free(event_type, start, tz, tenant=None, exclude_pk=None) -> bool`** — `scheduling.py:262`
Validates one specific requested start. Gate order, all returning `False`:
1. `_parse_dt` returns `None` (`:269`).
2. Earlier than `now + LEAD_TIME_BUFFER_MINUTES` (`:277`).
3. Earlier than `min_start(tenant)` (`:279`) — the day-after-tomorrow policy.
4. Later than `min_start + MAX_BOOKING_WINDOW_DAYS` (`:281-283`).
5. Local date is in `HOLIDAYS` (`:286`).
6. `_working_window(local, cfg)` is `None` (`:288`).
7. Not `open_dt <= local and local + dur <= close_dt` (`:292`) — same "must fit entirely" rule.
8. Finally, overlap against `_busy_intervals(s_utc - 4h, e_utc, tenant, exclude_pk)` (`:295`).

Callers: `booking.hold_appointment_slot` (`booking.py:78`), `reschedule_booking` (`scheduling.py:366`), `api/views.py:613`, `voice/tools.py:561`.

#### 1.5 Writes

**`create_booking(*, lead, start, event_type, tz, notes="", is_test=False) -> Appointment`** — `scheduling.py:299`
See §2 for the transaction. Pre-transaction policy checks raise `BookingError` with codes `invalid_start_time` (`:312`), `too_soon` (`:319`), `too_far_out` (`:323`). Tenant is derived from `lead.tenant` (`:314`), never passed in. Writes `timezone=tz or settings.TIME_ZONE` (`:346`) and `status="booked"`.

**`reschedule_booking(appt, new_start, tz)`** — `scheduling.py:353`
Cheap `is_free(..., exclude_pk=appt.pk)` pre-check (`:366`) → `BookingError("slot not available", code="slot_conflict")`. Then the same `atomic` + `select_for_update` + re-check pattern, with `.exclude(pk=appt.pk)` on the lock query (`:377`) and `exclude_pk=appt.pk` on the re-check (`:384`) so the appointment never blocks its own move. Saves `start_time`, `timezone`, `status` (a cancelled appointment is resurrected to `"booked"`, `:389`). Callers: `api/views.py:1307`, `voice/tools.py:811`.

**`cancel_booking(appt)`** — `scheduling.py:394`
`status = "cancelled"` + save. Frees the slot implicitly because `_booked_intervals` filters `status="booked"`. Callers: `api/views.py:1326`, `voice/tools.py:992`.

**`_parse_dt(value, tz) -> datetime | None`** — `scheduling.py:401`
Accepts a `datetime` as-is; parses a string with `datetime.fromisoformat(value.replace("Z", "+00:00"))` (`:406`) — the `Z` swap because `fromisoformat` on older Pythons rejects military-zulu suffix. Returns `None` on `ValueError` or any non-datetime/non-string. **Naive datetimes are localized to `_resolve_tz(tz)`** (`:411-412`) — i.e. a naive "3pm" means 3pm in the passed zone, never UTC. Called externally by `booking.hold_appointment_slot` (`booking.py:74`).

**`BookingError(message, code="booking_error")`** — `scheduling.py:22-31`
Carries a machine-readable `.code` alongside the message so REST views and voice tools build a stable contract instead of string-matching. Codes in use: `booking_error`, `invalid_start_time`, `too_soon`, `too_far_out`, `slot_conflict`, plus `booking.py`'s `hold_already_used`, `hold_inactive`, `hold_expired`.

---

### 2. `crm/services/booking.py` — the booking transaction & confirmation gate (123 lines)

The single source of truth for "book a slot for a lead". Both the live-voice path (`voice/tools._finalize_appointment`) and the REST path (`api/views.fn_book_appointment`) go through it so the persist-contact → create → mark-booked sequence can't diverge (`booking.py:3-8`).

**`HOLD_TTL_MINUTES = 10`** — `booking.py:25`

**`book_for_lead(*, lead, start, event_type, tz, first_name=None, last_name=None, email=None, summary=None, is_test=False)`** — `booking.py:28`
Three phases:
1. **Persist confirmed contact details** (`:37-51`) — builds an `update_fields` list incrementally so only what was actually confirmed is written. Note the asymmetry: `first_name`/`last_name` use `is not None` (an explicit empty string clears them), while `email`/`summary` use truthiness (`:43,46`) — an empty email never wipes an existing one. `updated_at` is appended only if something changed (`:50`).
2. **Book** (`:53-56`) — `notes` is prefixed `"[test] "` when `is_test`, then falls back `summary or lead.message or ""`. Delegates to `scheduling.create_booking`.
3. **Mark booked** (`:58-60`) — `lead.status = "booked"`, `lead.disposition = Disposition.BOOKED`.

Callers: `booking.finalize_appointment` (`:115`), `api/views.py:688`.

#### 2.1 Double-book prevention

The actual guard lives in `scheduling.create_booking:325-339`:

```python
with transaction.atomic():
    lock_qs = Appointment.objects.select_for_update().filter(
        status="booked", is_test=False,
        start_time__lt=end_utc, start_time__gte=start_utc - timedelta(hours=4),
    )
    if tenant is not None:
        lock_qs = lock_qs.filter(tenant=tenant)
    list(lock_qs)  # materialize to take the row locks

    if _overlaps(start_utc, end_utc,
                 _busy_intervals(start_utc - timedelta(hours=4), end_utc, tenant=tenant)):
        raise BookingError("slot already booked", code="slot_conflict")

    return Appointment.objects.create(...)
```

Mechanics:
- `list(lock_qs)` (`:334`) is load-bearing — a Django queryset is lazy, so without materializing it `select_for_update` never issues `SELECT … FOR UPDATE` and no locks are taken.
- The lock window is the **same** predicate as `_booked_intervals` (including the 4-hour lookback and `is_test=False`), so the rows locked are exactly the rows the re-check will read.
- **Ordering:** lock → re-check → insert. Two concurrent bookings for the same slot serialize: the second blocks on the first's row locks until commit, then its re-check sees the newly inserted row and raises `slot_conflict`.
- **Known limitation, stated in the code** (`:327`): `select_for_update` is a no-op on SQLite; the guard is only enforced on Postgres in production. There is also no `SELECT FOR UPDATE` on a gap/range — locking existing rows cannot prevent two inserts into an empty slot on a weaker isolation level. The comment scopes the claim honestly to "concurrent bookings serialize."

#### 2.2 The hold / finalize gate (Part P1.3)

**`hold_appointment_slot(*, lead, start, event_type, tz) -> SlotHold`** — `booking.py:64`
A *soft* hold. It does **not** write an `Appointment` — that only happens in finalize, after the caller has heard and confirmed the read-back.
1. `scheduling._parse_dt(start, tz)` → `None` raises `invalid_start_time` (`:74-76`).
2. `scheduling.is_free(...)` → `False` raises `slot_conflict` (`:78-79`). Cheap early rejection only.
3. **One active hold per lead** (`:81-82`): `SlotHold.objects.filter(lead=lead, status=ACTIVE).update(status=CANCELLED)`. A caller changing their mind mid-call cancels the earlier hold instead of accumulating them, so an abandoned choice never keeps blocking.
4. Creates the `SlotHold` (`:86-92`) with `start_time` normalized to UTC, `timezone=tz`, `expires_at = now + HOLD_TTL_MINUTES`, `status=ACTIVE`, and:
   ```python
   idempotency_key=f"hold:{lead.id}:{start_dt.isoformat()}:{djtz.now().timestamp()}"
   ```
   The field is `unique=True, db_index=True` (`crm/models.py:383`). Because the key embeds `now().timestamp()`, it is unique-per-call rather than a true idempotency key — it makes each hold row distinct, it does not dedupe a repeated hold request for the same time.

Caller: `voice/tools.py:708`.

**`finalize_appointment(hold, *, first_name=None, last_name=None, email=None, summary=None, is_test=False)`** — `booking.py:95`
Converts an active, unexpired hold into a real `Appointment`. Three state gates before any DB write:

| Condition | Line | Error code |
|---|---|---|
| `hold.status == FINALIZED` | `:104` | `hold_already_used` |
| `hold.status != ACTIVE` (expired/cancelled) | `:106` | `hold_inactive` |
| `hold.expires_at < now` | `:109` | `hold_expired` — also flips `status = EXPIRED` and saves before raising |

Then delegates to `book_for_lead` (`:115`), and only on success marks `hold.status = FINALIZED` and links `hold.appointment = appt` (`:120-122`).

**The idempotency story, precisely as the code states it** (`booking.py:98-103`, `crm/models.py:374-376`): the hold is *not* the conflict guard. Two overlapping calls can hold the same slot; only one finalize wins, and it wins because `create_booking`'s `select_for_update` re-check rejects the loser. The hold's job is narrower and different — it guarantees no `Appointment` is ever created without a confirmed read-back, and the `FINALIZED` status check makes a *replayed* finalize (double-fired tool call) a clean `hold_already_used` rather than a second booking.

---

### 3. Telephony — how an outbound call is actually placed

#### 3.1 Provider abstraction & selection — `crm/services/retell.py:47`

**`trigger_outbound_call(lead, call_type="qualify") -> dict`** — `retell.py:47`
Despite living in `retell.py`, this is *the* dispatcher for all dialing. It branches on `settings.VOICE["PROVIDER"]` (`config/settings.py:296`, env `VOICE_PROVIDER`, default `"twilio"`, values `twilio | telnyx | retell`):

```python
if settings.VOICE["PROVIDER"] == "twilio":   # retell.py:53
    from crm.services.telephony import start_outbound_call
    return start_outbound_call(lead, call_type=call_type)
if settings.VOICE["PROVIDER"] == "telnyx":   # retell.py:58
    from crm.services.telephony_telnyx import start_outbound_call
    return start_outbound_call(lead, call_type=call_type)
# else: fall through to the legacy Retell path
```
Imports are function-local so the project loads without any provider's SDK installed. All three paths return the same shape: `{started: bool, reason: str, call_id?: str}`.

Callers: `crm/admin.py:130` (save with "Call immediately"), `crm/admin.py:177` (`action_call_now`), `api/views.py:203` (intake), `api/views.py:223` (`/calls/start`), `api/views.py:1086` (dashboard re-engage), `crm/services/scheduler.py:151` (due retries), `crm/tasks.py:227` (`retry_call_task`), `crm/services/sheets_sync.py:122` (`auto_call`), `crm/management/commands/test_call.py:59`.

**`_client()`** — `retell.py:18` — lazy `from retell import Retell`; raises `RuntimeError("RETELL_API_KEY is not configured")` if `settings.RETELL["API_KEY"]` is empty.

**`build_dynamic_variables(lead) -> dict`** — `retell.py:27`
The context injected into the Retell agent before the call. All values are strings. Keys: `first_name` (defaulting to `"there"`), `last_name`, `service_interest` (display label), `message`, `lead_id`, `source_page`, `property_id`, `transfer_number_default` (`settings.TRANSFER_NUMBER_DEFAULT`, `+12672410849`), `transfer_number_fallback` (`settings.TRANSFER_NUMBER_FALLBACK`, `+17182061340`), plus four aliases for the single-prompt agent's `{{name}}`/`{{phone}}`/`{{email}}`/`{{summary}}` template vars (`retell.py:39-43`).

**Retell dial path** (`retell.py:63-110`):
1. `can_call(lead)` gate → `{"started": False, "reason": reason}` (`:63-66`). *(Note: the Retell branch is the only one that does **not** apply the tenant call-minute quota gate.)*
2. `client.call.create_phone_call(...)` (`:70-79`) with `from_number=settings.RETELL["FROM_NUMBER"]`, `to_number=lead.phone`, `override_agent_id=settings.RETELL["AGENT_ID"] or None`, `retell_llm_dynamic_variables=build_dynamic_variables(lead)`, and `metadata={"lead_id", "call_type", "tenant_id"}`.
3. On exception: log, write a `CallLog(status="failed", summary=f"Retell error: {exc}")`, return `started: False` (`:80-87`).
4. Snapshot the call script via `voice.script.script_for_dial(lead, tenant=...)`, wrapped in try/except → `{}` (`:90-95`).
5. `CallLog.objects.create(retell_call_id=call_id, provider="retell", status=getattr(call, "call_status", "registered"), script=call_script)` (`:96-104`).
6. `lead.status = "calling"`; `lead.call_attempts += 1` (`:105-107`).

#### 3.2 Twilio — `crm/services/telephony.py:23`

**`start_outbound_call(lead, call_type="qualify") -> dict`** — `telephony.py:23`
Dials a Twilio call that connects to our own ConversationRelay agent. Sequence:
1. **`can_call(lead)`** (`:25-28`).
2. **Quota gate (Part P4)** (`:36-40`): `tenants.usage.within_call_quota(tenant)` → blocked once the monthly call-minute limit is hit.
3. **Per-tenant creds** (`:42`): `voice.tenancy.twilio_creds(tenant)` → `(account_sid, auth_token, from_number)`, falling back to global settings when the tenant isn't configured (`voice/tenancy.py:95-99`).
4. **Config check** (`:43-45`): needs `settings.VOICE["PUBLIC_BASE"]` (env `VOICE_PUBLIC_BASE`) and a from-number.
5. **The API call** (`:49-53`):
   ```python
   _client(account_sid, auth_token).calls.create(
       to=lead.phone,
       from_=from_number,
       url=f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}",
   )
   ```
   Twilio then **fetches TwiML from that URL**, which returns a `<ConversationRelay>` verb connecting the call to `wss://.../voice/relay`. The `lead_id` (and optional `&tenant_id=`) query params are how the relay knows who it's talking to — there is no other channel.
6. On exception: `CallLog(status="failed", summary=f"Twilio error: {exc}")` (`:54-60`).
7. `CallLog.objects.create(retell_call_id=f"twilio:{sid}", provider="twilio", status="ongoing", script=call_script)` (`:69-71`) — note the **`{provider}:{sid}` composite key** convention, which the stale-call sweep matches against (`scheduler.py:81`).
8. `usage.record(tenant, "call", 1, call_log=call_log)` (`:72`) and `audit.log("call.started", ..., call_sid=sid)` (`:75`).
9. `lead.status = "calling"`; `call_attempts += 1` (`:77-79`).

**`_client(account_sid, auth_token)`** — `telephony.py:15` — lazy `from twilio.rest import Client`; `RuntimeError` if either credential is missing.

#### 3.3 Telnyx — `crm/services/telephony_telnyx.py:25`

A drop-in alternative: same compliance gate, same relay WebSocket, same OpenAI brain — only the carrier and dial mechanism differ (`telephony_telnyx.py:3-5`). Documented as ~50% cheaper than Twilio (`config/settings.py:259`).

**`_TEXML_CALLS_URL = "https://api.telnyx.com/v2/texml/calls/{app_id}"`** — `telephony_telnyx.py:22`, where `{app_id}` is the **TeXML Application ID** (Telnyx's `connection_id` for TeXML calls) — explicitly *not* the account SID (`config/settings.py:263-266`).

**`start_outbound_call(lead, call_type="qualify") -> dict`** — `telephony_telnyx.py:25`
1. `can_call(lead)` (`:27-30`), then `usage.within_call_quota(tenant)` (`:37-42`).
2. `voice.tenancy.telnyx_creds(tenant)` → `(api_key, from_number, app_id)` (`:44`). Missing any of those or `VOICE_PUBLIC_BASE` → `{"started": False, "reason": "Telnyx not configured (TELNYX_API_KEY/FROM_NUMBER/TEXML_APP_ID or VOICE_PUBLIC_BASE)"}` (`:46-48`).
3. **The webhook URL** (`:51`): `texml_url = f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}&provider=telnyx"` — note the extra `&provider=telnyx` param that the Twilio path omits; the TwiML view uses it to emit provider-appropriate markup.
4. **The API call** (`:53-58`) — raw `requests.post`, no SDK:
   ```python
   requests.post(
       _TEXML_CALLS_URL.format(app_id=app_id),
       headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
       json={"From": from_number, "To": lead.phone, "Url": texml_url},
       timeout=15,
   )
   ```
   Full flow (`telephony_telnyx.py:7-9`): gate → POST → Telnyx fetches TeXML from `Url` → `<ConversationRelay>` connects the call to `wss://.../voice/relay` (Telnyx does STT/TTS, we exchange text).
5. **Call-id extraction** (`:70-71`): the response wraps under `"data"`, and the id field name varies by API surface, so it tries `call_sid` → `call_control_id` → `sid`.
6. **Missing-id handling** (`:72-80`) — a deliberate design decision worth noting: with no id we could never reconcile the post-call transcript or hangup back to the row, so instead of creating an unmatchable `"ongoing"` `CallLog` it writes `status="failed", summary="Telnyx error: response missing call id"` and returns `started: False`.
7. `CallLog(retell_call_id=f"telnyx:{call_id}", provider="telnyx", status="ongoing")` (`:88-90`), `usage.record`, `audit.log`, lead → `"calling"`, `call_attempts += 1`.

**Provider comparison:**

| | Retell (`retell.py:63`) | Twilio (`telephony.py:23`) | Telnyx (`telephony_telnyx.py:25`) |
|---|---|---|---|
| Client | `retell` SDK | `twilio.rest` SDK | raw `requests.post` |
| API | `call.create_phone_call` | `calls.create` | `POST /v2/texml/calls/{app_id}` |
| Auth | `RETELL_API_KEY` (global) | per-tenant `twilio_creds` | per-tenant `telnyx_creds`, `Bearer` |
| Webhook URL | n/a (Retell hosts the agent) | `{base}/voice/twiml?lead_id=…` | `{base}/voice/twiml?lead_id=…&provider=telnyx` |
| Brain | Retell's agent + dynamic vars | our relay + OpenAI | our relay + OpenAI |
| `CallLog.retell_call_id` | bare `call_id` | `twilio:{sid}` | `telnyx:{call_id}` |
| Quota gate | ✗ | ✓ | ✓ |
| `usage.record` / `audit.log` | ✗ | ✓ | ✓ |

---

### 4. Messaging — SMS & email send paths

#### 4.1 `crm/services/twilio_sms.py` (93 lines)

Twilio when configured, else **Telnyx** via `POST /v2/messages`. Consent is checked *by the caller* (`crm/tasks.send_sms_task`), not here.

**`_client()`** — `twilio_sms.py:21` — lazy Twilio `Client` from `settings.TWILIO["ACCOUNT_SID"]`/`["AUTH_TOKEN"]`; `RuntimeError` if unset.
**`_twilio_configured() -> bool`** — `twilio_sms.py:31` — requires all of `ACCOUNT_SID`, `AUTH_TOKEN`, `FROM_NUMBER`.
**`_telnyx_configured() -> bool`** — `twilio_sms.py:36` — requires `settings.TELNYX["API_KEY"]` and `["FROM_NUMBER"]`.

**`_send_via_telnyx(to, body) -> str`** — `twilio_sms.py:41`
`requests.post("https://api.telnyx.com/v2/messages", headers={"Authorization": f"Bearer {API_KEY}"}, json={"from": FROM_NUMBER, "to": to, "text": body}, timeout=15)`; returns `data.id`. Module docstring flags the operational trap (`twilio_sms.py:7-10`): sending from a Telnyx number requires a **Messaging Profile** assigned to that number in the portal — without it the call fails and the `Message` row records `"failed"` (voice calls are unaffected).

**`send_sms(lead, *, kind, body, appointment=None) -> Message`** — `twilio_sms.py:56`
**Records the `Message` row first, at `status="queued"`, before attempting the send** (`:58-67`) — so a crash mid-send still leaves an audit trail. Then:
- **Twilio branch** (`:69-82`): builds `callback_kwargs`; `status_callback` is only attached when `settings.PUBLIC_BASE_URL` starts with `https://` (`:74`) — Twilio rejects non-HTTPS callbacks:
  ```python
  callback_kwargs["status_callback"] = f"{base}/api/webhooks/sms-status/twilio"
  ```
  Twilio reports delivered/undelivered there (Part P1.12), keyed by the `MessageSid` stored as `msg.provider_sid` (`:82`).
- **Telnyx branch** (`:83-84`): `provider_sid` = the Telnyx message id. **No status callback** — Telnyx delivery status is not wired up.
- **Neither** (`:86`): `RuntimeError("No SMS provider configured (Twilio or Telnyx)")`.
- On success `status = "sent"`; on any exception `status = "failed"` and the error is **appended into the body** as `f"{body}\n\n[error: {exc}]"` (`:91`) — the failure reason is stored on the row itself.

#### 4.2 `crm/services/email_send.py` (46 lines)

**`send_email(lead, *, kind, subject, body, appointment=None) -> Message`** — `email_send.py:16`
Mirrors `send_sms`. Records `Message(channel=EMAIL, status="queued")` first (`:18-27`), with a kind guard: `kind if kind in dict(Message.Kind.choices) else Message.Kind.CONFIRMATION` (`:23`) — necessary because email uses pseudo-kinds like `"reschedule_confirm"`/`"cancelled"` that aren't `Message.Kind` members. Then:
- No `lead.email` → `status="failed"`, body appended `"[no email on file]"`, early return (`:28-32`).
- `EmailMessage(subject, body, from_email=settings.DEFAULT_FROM_EMAIL, to=[lead.email]).send(fail_silently=False)` (`:34-39`) — deliberately not silent so the exception path records the failure. Transport is Django's configured `EMAIL_BACKEND` (console in dev, SMTP in prod).
- Failure → `status="failed"` + `"[error: {exc}]"` appended to body (`:41-44`).

Callers: `crm/tasks.send_email_task` (`tasks.py:89`), `api/views.py:1164`.

#### 4.3 Templates

**`templates_sms/messages.py`** — SMS copy. `_SIGNOFF = "Reply STOP to opt out."` (`:9`) is appended by **every** template for TCPA compliance; `_BRAND = "Jahid Khan, Coldwell Banker American Homes"` (`:10`). Renderers: `_confirmation` (`:13`), `_call_followup` (`:20`), `_reminder_24h` (`:27`), `_reminder_2h` (`:34`), `_reminder_30m` (`:38`), `_no_answer` (`:42`), `_post_call` (`:49`, conditionally appends summary/when/meet_link), `_callback_confirm` (`:61`). `_RENDERERS` (`:71-80`) maps all 8 `Message.Kind` values (`MANUAL` excluded — it carries a caller-supplied body). **`render(kind, ctx) -> str`** (`:83`) merges `ctx` over a `safe` defaults dict (`first_name="there"`, `event_type="consultation"`, empty `when`/`reschedule_url`/`booking_url`/`summary`/`meet_link`, `next_step="we'll follow up shortly"`) so a missing key never `KeyError`s mid-call; unknown kind → `ValueError`.

**`crm/emails.py`** — email copy, plain-text. `_BRAND = "Jahid Khan · Coldwell Banker American Homes"` (`:7`); `_SIGN` (`:8`) adds `"Serving Queens, Long Island & the greater New York area."`. **`_meet_block(ctx)`** (`:11`) emits the `"Join by Google Meet:"` line only when `ctx["meet_link"]` is truthy. Renderers return **`(subject, body)`**: `_confirmation` (`:17`), `_reschedule_confirm` (`:30`), `_cancelled` (`:41`), `_reminder_24h` (`:51`), `_reminder_30m` (`:60`), `_no_answer` (`:71`), `_followup` (`:82`). Only `_confirmation`, `_reschedule_confirm` and `_reminder_30m` include the Meet block.

`_RENDERERS` (`crm/emails.py:91-101`) is keyed by a **mix of `Message.Kind` members and bare strings**: `Message.Kind.CONFIRMATION`, `"reschedule_confirm"`, `"cancelled"`, `Message.Kind.REMINDER_24H`, `"reminder_30m"`, `Message.Kind.REMINDER_30M`, `"no_answer"`, `Message.Kind.NO_ANSWER`, `Message.Kind.FOLLOWUP`. Because `Message.Kind` is a `TextChoices`, `Message.Kind.REMINDER_30M == "reminder_30m"` and `Message.Kind.NO_ANSWER == "no_answer"` — so those pairs are the **same dict key** registered twice (harmless, second write wins with the identical value). `"reschedule_confirm"` and `"cancelled"` are genuine email-only pseudo-kinds. `Message.Kind.REMINDER_2H` and `POST_CALL`/`CALLBACK_CONFIRM` have SMS templates but **no email renderer** — calling `send_email_task` with them raises `ValueError` (`:117`). `render(kind, ctx)` (`:104`) uses the same safe-defaults merge.

---

### 5. The job queue — `scheduler.py` + `tasks.py` + `run_scheduler.py`

There are **two** execution substrates, and they run the same work:

1. **Celery** (`crm/tasks.py`, `config/celery.py`) — the production path. `CELERY_ENABLED` (`config/settings.py:334`) defaults `False`; `CELERY_TASK_ALWAYS_EAGER = not CELERY_ENABLED` (`:351`) makes every `.delay()` run synchronously in dev. **Production refuses to boot without it** (`:343-350`): `ImproperlyConfigured("CELERY_ENABLED must be true in production…")`, because eager mode means SMS/email/Google Calendar network calls block the live-call websocket or an HTTP request thread.
2. **The DB-driven scheduler loop** (`crm/services/scheduler.py`) — "no Celery/Redis required" (`scheduler.py:2`). Runs as a daemon thread inside the relay server and/or via `manage.py run_scheduler`.

These are reconciled by `run_scheduler_tick_task` (`tasks.py:189`): Celery beat calls `scheduler.run_pending()` on the durable queue, and the relay sets `SCHEDULER_ENABLED=False` so the thread doesn't double-run the tick (`tasks.py:194-195`). A worker restart doesn't lose a tick the way a killed thread would.

#### 5.1 Celery beat schedule — `config/celery.py:15-28`

| Beat entry | Task | Schedule |
|---|---|---|
| `run-scheduler-tick` | `crm.tasks.run_scheduler_tick_task` | `60.0` s |
| `sync-sheets` | `crm.tasks.sync_sheets_task` | `300.0` s |
| `purge-expired-recordings` | `voice.recording.purge_expired_recordings_task` | `24 * 3600.0` s |

Requires `celery -A config beat` alongside the worker(s).

#### 5.2 Scheduler constants — `scheduler.py:28-38`

| Constant | Value | Meaning |
|---|---|---|
| `STALE_CALL_MINUTES` | `3` | dial happened, relay never connected → treat as no-answer |
| `LIVE_SESSION_MAX_SILENCE_SECONDS` | `300` | a live session must heartbeat this often or it stops protecting its call |
| `RETRY_DELAY` | `timedelta(hours=2)` | gap between scheduler-driven retries |
| `RETRY_MAX` | `2` | retries **after** the first attempt → 3 dials max |
| `REMINDER_WINDOW_MIN` | `30` | reminder lead time |
| `SHEETS_EVERY_TICKS` | `5` | ~every 5 min at a 60 s tick |
| `_tick_count` | `0` | module-global pass counter |

#### 5.3 The four jobs

**`run_pending(now=None) -> dict`** — `scheduler.py:209`
One pass. **Never raises.** Increments `_tick_count`, then runs three jobs, each wrapped in its own `try/except` writing `results[name] = "error"` on failure (`:220-224`) — one failing job never blocks the others. Sheets runs conditionally: `if _tick_count % SHEETS_EVERY_TICKS == 1` (`:225`) — the `== 1` (not `== 0`) is deliberate so the **first** tick syncs too, then every 5th. Returns per-job results for tests/CLI.

**Job 1 — `_sweep_stale_calls(now)`** — `scheduler.py:71`
The most subtle job. Provider webhooks are the final authority on call status — a hangup webhook already flips `CallLog.status` away from `"ongoing"` (`api/views.telnyx_webhook`, which itself calls `mark_no_answer` at `api/views.py:329-331`) — so this sweep only sees rows no webhook has resolved. The ambiguity it must resolve: an `ongoing`, empty-transcript row that's genuinely in progress (transcript is only written at hangup) vs. one never answered. A live relay session is the disambiguating signal, checked **two ways** (`scheduler.py:80-90`):
1. **Exact call-id match** — `CallLog.retell_call_id == "{provider}:{call_sid}"` (`:102`, `:114`). Precise, immune to two overlapping calls sharing one lead.
2. **`lead_id` fallback, bounded by heartbeat freshness** (`:104-107`, `:116-118`) — `now_epoch - heartbeat < LIVE_SESSION_MAX_SILENCE_SECONDS`. Required because **Telnyx's outbound dial-time call id differs from its relay-websocket id**, so exact-id matching alone would silently stop protecting live Telnyx outbound calls. Bounding by `last_activity` (stamped by every `state.save()` — `voice/state.py:130`) rather than mere registry presence prevents a crashed/orphaned session from blocking the sweep forever.

Query: `CallLog.objects.filter(status="ongoing", transcript="", created_at__lt=now - STALE_CALL_MINUTES)` (`:111`). If `voice.state.active_sessions()` throws, the sweep **returns 0 rather than sweeping** (`:97-100`) — failing closed, since without session visibility it would mark live calls as no-answer. Session visibility requires running inside the relay process or Redis-backed sessions (`:90-91`).

**`mark_no_answer(call, now=None)`** — `scheduler.py:43`
Shared by the sweep and the Telnyx hangup webhook. Sets `call.status = "no_answer"`, `call.disposition = Disposition.NO_ANSWER`, `call.ended_at = now` (`:48-52`). Then, guarded by `if lead and not lead.is_dnc and lead.status != "booked"` (`:55`) — a booked lead is never regressed:
- `call_attempts` was already incremented at dial time, so `1` = first try. `if (lead.call_attempts or 1) <= RETRY_MAX` (`:60`) → `next_retry_at = now + RETRY_DELAY` and `next_action = f"auto-retry at {…:%H:%M} (didn't pick up)"`.
- Else → `next_retry_at = None`, `next_action = "max call attempts reached — follow up by SMS/email"`, and `_no_answer_followup(lead)` (`:66`).

**`_no_answer_followup(lead)`** — `scheduler.py:126` — best-effort: `send_sms_task.delay(lead.id, Message.Kind.NO_ANSWER, ctx)` + `send_email_task.delay(lead.id, "no_answer", ctx)`, whole body in try/except.

**Job 2 — `_run_due_retries(now)`** — `scheduler.py:139`
`Lead.objects.filter(next_retry_at__lte=now, is_dnc=False, voice_consent=True, is_archived=False)` (`:144`). Iterates `due[:10]` — a **safety cap per tick** (`:146`). For each: **clears `next_retry_at` first** (`:147-149`), *then* dials — so a crash during the dial can't leave a lead in a re-dial loop. `trigger_outbound_call(lead, call_type="follow-up")` re-checks consent/DNC via its own `can_call` gate. Per-lead try/except.

**Job 3 — `_send_30min_reminders(now)`** — `scheduler.py:159`
`Appointment.objects.filter(status="booked", is_test=False, start_time__gt=now, start_time__lte=now + REMINDER_WINDOW_MIN)` (`:165-168`) — test appointments excluded here too. **Idempotency guard** (`:173`): `if Message.objects.filter(appointment=appt, kind=Message.Kind.REMINDER_30M).exists(): continue` — one 30 m reminder per appointment, ever, enforced by the existence of the `Message` row rather than a flag. Formats `when` in the **appointment's** timezone (`:176-180`, fallback `"America/New_York"`, `%I:%M %p` with `lstrip("0")`), builds ctx with `first_name`/`event_type`/`when`/`manage_url`/`reschedule_url`/`meet_link`, and dispatches `send_email_task.delay(..., "reminder_30m", ctx, appt.id)` + `send_sms_task.delay(..., Message.Kind.REMINDER_30M, ctx, appt.id)`.

**Job 4 — `_sync_sheets()`** — `scheduler.py:197` — calls `sheets_sync.sync_all()`, logs when `created` is non-zero.

#### 5.4 The runner

**`start_background(interval_seconds=60)`** — `scheduler.py:238`
Idempotent daemon-thread starter used by the relay server. Guards with a module-level `_started` flag under `_lock = threading.Lock()` (`:234-235`, `:241-245`) so a double call can't spawn two loops. The inner `_loop` (`:246`) wraps `run_pending()` in its own try/except — "belt & braces — `run_pending` shouldn't raise" (`:251`) — then `time.sleep(interval_seconds)`. Thread is `name="crm-scheduler", daemon=True` (`:255`).

**`manage.py run_scheduler`** — `crm/management/commands/run_scheduler.py:14`
The production alternative to the relay-embedded thread. Args: `--once` (single pass, cron-friendly) and `--interval` (default `60`). `handle` (`:21`): with `--once` runs one `scheduler.run_pending()`, prints `f"scheduler pass: {results}"`, returns; otherwise loops forever printing `f"pass: {results}"` each `interval` seconds. No signal handling — Ctrl+C only.

#### 5.5 `crm/tasks.py` — every task

| Task | Line | Trigger | Does |
|---|---|---|---|
| `send_sms_task(lead_id, kind, ctx, appointment_id=None)` | `:33` | `.delay()` from scheduler jobs, `notify_booking_task`, `postcall`, `api/views` | consent + quiet-hours + dedupe + quota gated SMS |
| `send_email_task(lead_id, kind, ctx, appointment_id=None)` | `:74` | same | consent-gated email |
| `notify_booking_task(appointment_id, *, kind, email_kind)` | `:95` | via `notify_booking` on-commit | Google push + SMS + email for a booking event |
| `sync_sheets_task()` | `:172` | beat, every 300 s | `sheets_sync.sync_all()` |
| `analyze_call_task(call_log_id)` | `:180` | `voice/postcall.py:117` on-commit | `call_evaluator.analyze_call` |
| `run_scheduler_tick_task()` | `:189` | beat, every 60 s | `scheduler.run_pending()` |
| `retry_call_task(lead_id, attempt)` | `:212` | `schedule_retry` with countdown | no-answer re-dial / SMS fallback |

**`send_sms_task`** — `tasks.py:33`
Four gates in order:
1. Lead exists (`:41-43`).
2. **`can_sms(lead, respect_quiet_hours=(kind in _QUIET_HOURS_KINDS))`** (`:44`). `_QUIET_HOURS_KINDS` (`:23-26`) = `{POST_CALL, FOLLOWUP, NO_ANSWER, CALLBACK_CONFIRM}` — marketing-adjacent kinds respect the lead-local calling window; **confirmations and reminders deliberately do not**, because "a reminder 30 minutes before an appointment the caller chose must not be silenced" (`:20-22`).
3. **Idempotency (Part P1.12)** (`:49-58`): any non-`failed` `Message` with the same `(lead, kind, appointment_id, channel=SMS)` created within `_SMS_DEDUP_WINDOW_MINUTES = 10` (`:30`) → no-op. Covers a double-fired `save_call` or a redelivered task "without a broker-level dedup story" (`:28-29`). `.exclude(status="failed")` means a failed send can be retried.
4. **Quota**: `tenants.usage.within_sms_quota(tenant)` (`:63`).

Then `body = render(kind, ctx)` (`templates_sms.messages.render`), `send_sms(...)`, `usage.record(tenant, "sms", 1)`.

**`send_email_task`** — `tasks.py:74` — lead exists → `can_email(lead)` → `crm.emails.render(kind, ctx)` → `email_send.send_email` → `usage.record(tenant, "email", 1)`. Notably **no dedupe window and no quiet hours** — email has neither.

**`notify_booking_task`** — `tasks.py:95`
The single hook for Google Calendar two-way sync + booking messaging. Takes an **id, not the ORM object**, per Celery convention (args must be serializable; a worker may be a different process) (`:104-105`).
1. **Google push, skipped for `is_test`** (`:117-128`): `account_for_tenant(appointment.tenant)`; if `google_event_id` exists **and** `email_kind == "reschedule_confirm"` → `patch_event_time`; elif no `google_event_id` → `create_meet_event`. Whole block try/excepted — best-effort, never blocks messaging.
2. **Ordering is load-bearing** (`:107-109`): the calendar push runs **before** the messages are rendered so `meet_link` reflects what was just created — "the two steps must stay in this order within one task, not two independently-scheduled ones."
3. Formats `when` in the appointment's timezone with `"%A %b %d, %I:%M %p"` then `.replace(" 0", " ")` to strip zero-padding (`:130-139`).
4. `sms_kind = kind if kind in dict(Message.Kind.choices) else Message.Kind.CONFIRMATION` (`:150`) — SMS needs a real `Message.Kind`, while email may take a pseudo-kind, hence `send_email_task.delay(lead.id, email_kind or kind, ...)` (`:152`).

**`notify_booking(appointment, *, kind="confirmation", email_kind=None)`** — `tasks.py:155`
Not a task — a dispatcher. Wraps the `.delay()` in `transaction.on_commit` (`:167-169`) so the worker never reads an appointment the transaction hasn't committed yet (fires immediately if no transaction is open). Every existing call site keeps working unchanged; only the sync-vs-async dispatch point moved here. **Test-writer note in the docstring** (`:160-164`): Django's `TestCase` wraps each test in a rolled-back transaction, so `on_commit` callbacks registered inside one never fire — use `captureOnCommitCallbacks` or call `notify_booking_task` directly.

Callers: `voice/tools.py:783` (confirmation), `voice/tools.py:838` (reschedule), `api/views.py:575`, `:759`, `:1219` (confirmation), `api/views.py:1313` (`email_kind="reschedule_confirm"`).

#### 5.6 Retry policy — two independent systems

This is the one place the two substrates genuinely differ, and both are live:

| | scheduler-driven | task-driven |
|---|---|---|
| Where | `scheduler.mark_no_answer` (`:43`) → `_run_due_retries` (`:139`) | `tasks.schedule_retry` (`:205`) → `retry_call_task` (`:212`) |
| Mechanism | `lead.next_retry_at` column, polled every tick | Celery `countdown` |
| Cadence | fixed `RETRY_DELAY = 2 hours` (`:33`) | `_RETRY_BACKOFF_SECONDS = {2: 12*60, 3: 24*60*60}` (`:202`) — attempt 2 → +12 min, attempt 3 → +24 h, unknown attempt → 12 min default (`:208`) |
| Cap | `RETRY_MAX = 2` → 3 dials max (`:34`, `:60`) | `if attempt > 3` → stop (`:223`) |
| Exhausted | `_no_answer_followup` → SMS + email (`:66`) | `send_sms_task.delay(lead_id, Message.Kind.NO_ANSWER, …)` (`:225`) |
| Triggered by | stale-call sweep, Telnyx hangup webhook (`api/views.py:331`) | `api/views.py:578` — `schedule_retry(lead.id, (lead.call_attempts or 1) + 1)` |

`retry_call_task` re-checks `lead.is_dnc` itself (`:221-222`) on top of the `can_call` gate inside `trigger_outbound_call`. The docstring describes the sequence as "immediate → +12m → +24h → SMS/email" (`:216`); `schedule_retry`'s docstring notes the countdown is ignored under `CELERY_ENABLED=False` (`:206-208`), so retries fire immediately in dev.

---

### 6. `crm/services/google_calendar.py` — two-way integration (402 lines)

**Module constants:** `SCOPES` (`:35-38`) = `calendar.events` (read/write, needed for Meet links) + `calendar.readonly` (calendar metadata / primary email). `_STATE_SALT = "crm.google_calendar.oauth"` (`:39`), `_STATE_MAX_AGE = 600` seconds (`:40`).

Two `os.environ.setdefault` calls at import (`:32-33`): `OAUTHLIB_RELAX_TOKEN_SCOPE=1` because "Google sometimes returns a superset of requested scopes (e.g. adds `openid`)" and oauthlib's strict equality check would raise; `OAUTHLIB_INSECURE_TRANSPORT=0` to keep HTTPS enforcement on.

**Exceptions** — both carry a machine-readable `.code`:
- `GoogleNotConfigured(message, code="google_not_configured")` — `:43` — credentials missing or client libs not installed.
- `GoogleSyncError(message, code="google_sync_error")` — `:54` — auth revoked, network, API error. Also raised with `code="reauth_required"` (`:183`).

#### 6.1 Config

**`_cfg(tenant=None) -> dict`** — `:63` — per-tenant first: if `tenant.config.google_configured`, returns `{CLIENT_ID: cfg.google_client_id, CLIENT_SECRET: cfg.google_client_secret, REDIRECT_URI: env["REDIRECT_URI"]}`. **The redirect URI always comes from env** even in the tenant branch (`:72`) — it's a server-level route. Else returns `settings.GOOGLE_OAUTH` (`config/settings.py:285-292`: `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI` defaulting to `http://localhost:8000/api/integrations/google/callback`).

**`redirect_uri() -> str`** — `:77` — the server-level URI to register in Google Cloud Console. Called by `tenants/config_views.py:158` to show it in the Settings UI.
**`is_configured(tenant=None) -> bool`** — `:82` — all of `CLIENT_ID`, `CLIENT_SECRET`, `REDIRECT_URI`. Called by `api/views.py:1559`, `:1574`, `tenants/config_views.py:155`.
**`_client_config(tenant=None) -> dict`** — `:87` — assembles the `{"web": {...}}` shape `google_auth_oauthlib` expects, with hardcoded `auth_uri`/`token_uri`.
**`_build_flow(state=None, tenant=None)`** — `:100` — `is_configured` check → `GoogleNotConfigured`; lazy `from google_auth_oauthlib.flow import Flow` with `ImportError` → `GoogleNotConfigured("google-auth-oauthlib is not installed (pip install google-auth-oauthlib).")`; sets `flow.redirect_uri`.

#### 6.2 OAuth flow

**`authorization_url(user, tenant=None) -> str`** — `:116`
`state = signing.dumps(user.id, salt=_STATE_SALT)` (`:118`) — a Django-signed token carrying the initiating user id, because **the OAuth redirect can't carry our JWT** (`:15-16`); this is how the callback ties back to a user. Then `flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent")` (`:120-124`) — `offline` requests a refresh token, and `prompt="consent"` **forces a refresh_token on every (re)connect** (which also handles the scope upgrade from the old read-only scope, `:17-18`). Caller: `api/views.py:1581`.

**`user_id_from_state(state) -> int`** — `:128` — `signing.loads(state, salt=_STATE_SALT, max_age=_STATE_MAX_AGE)`; the 600 s max-age bounds replay. Caller: `api/views.py:1606`.

**`exchange_code(*, code, state, tenant, user)`** — `:133`
`flow.fetch_token(code=code)` → `creds`. `GoogleAccount.objects.get_or_create(user=user, ...)` (`:141`), then:
- `access_token = creds.token or ""`.
- **`if creds.refresh_token:` only** (`:145-146`) — "Google only returns a refresh_token on first consent — keep the existing one otherwise." Overwriting unconditionally would blank the refresh token on every reconnect.
- `token_expiry` (`:147-148`): a conditional expression that makes naive expiries aware via `dj_tz.make_aware(creds.expiry, dj_tz.utc)`.
- `scopes = " ".join(creds.scopes or SCOPES)`, `last_error = ""`.
- **Best-effort email capture** (`:154-158`): `_primary_email(creds)` in a bare try/except — a failure here must not fail the connect.

Tokens are stored encrypted — `GoogleAccount` uses `EncryptedTextField` (`:13`). Caller: `api/views.py:1609`.

#### 6.3 Credentials & refresh

**`_credentials_for(account)`** — `:164`
Rebuilds `google.oauth2.credentials.Credentials` from the stored `GoogleAccount` (`:174-180`), pulling `client_id`/`client_secret` from `_cfg(account.tenant)`. Then:
```python
if not creds.valid:                          # :181
    if not creds.refresh_token:              # :182
        raise GoogleSyncError("No refresh token — reconnect the Google account.",
                              code="reauth_required")
    creds.refresh(Request())                 # :185
    account.access_token = creds.token or ""
    account.token_expiry = creds.expiry
    account.save(update_fields=["access_token", "token_expiry"])
```
**The refreshed token is written back** — a refresh isn't re-done on every call. Lazy imports with `ImportError` → `GoogleNotConfigured("google-auth is not installed.")` (`:169-170`).

**`_service(creds)`** — `:192` — `build("calendar", "v3", credentials=creds, cache_discovery=False)`.
**`_primary_email(creds) -> str`** — `:197` — `calendars().get(calendarId="primary")` → `.get("id", "")`; for Google Calendar the primary calendar's id *is* the account email.

#### 6.4 Read-only import sync

**`_parse_google_dt(node) -> (datetime|None, bool)`** — `:204`
Handles Google's two event-time shapes: `dateTime` (timed — ISO parsed with the `Z` → `+00:00` swap, made aware if naive) → `(dt, False)`; `date` (all-day, date only) → `(local-midnight-as-UTC, True)`; neither → `(None, False)`.

**`sync_events(account, *, days_past=7, days_future=60) -> int`** — `:220`
1. Guard: `if not account or not account.sync_enabled: return 0` (`:225`).
2. `_credentials_for(account)` (refreshing if needed) → `_service`.
3. **Paginated fetch** (`:236-267`): `events().list(calendarId="primary", timeMin, timeMax, singleEvents=True, orderBy="startTime", maxResults=250, pageToken=…)`. `singleEvents=True` expands recurring events into instances — essential, or a weekly recurrence would import as one row.
4. Per event: skip `status == "cancelled"` (`:243`); skip missing id (`:248`); accumulate `fetched_ids`; `GoogleCalendarEvent.objects.update_or_create(user=account.user, google_event_id=gid, defaults={...})` — an upsert keyed on `(user, google_event_id)` so a re-sync is idempotent. `summary` defaults to `"(no title)"` and is truncated to 500 chars, `location` likewise (`:256-257`).
5. **Tombstone pass** (`:270-275`): rows in the synced window whose id wasn't in `fetched_ids` are deleted — that's how deletions on Google propagate. Tenant- and user-scoped, and **bounded to the synced window** so events outside `[now-7d, now+60d]` aren't collateral.
6. Success → `last_synced = now`, `last_error = ""`.

**Error handling** (`:281-286`): `GoogleNotConfigured`/`GoogleSyncError` re-raise unchanged; **any other exception** (network/API/auth) is recorded to `account.last_error` (truncated to 255) and re-raised wrapped as `GoogleSyncError`. So the failure is both persisted for the UI *and* surfaced to the caller. Callers: `api/views.py:1613` (post-connect, `GoogleSyncError` swallowed), `api/views.py:1630` (manual sync).

**`disconnect(account)`** — `:289` — deletes all `GoogleCalendarEvent` for the user then the account row. Caller: `api/views.py:1644`.

#### 6.5 Write — bookings as events with Meet links

**`account_for_tenant(tenant)`** — `:298` — the account used to push bookings: the tenant **owner's** (`GoogleAccount.objects.filter(tenant=tenant, user=tenant.owner_id).first()`), else **any member's** (`:304-305`). `None` tenant → `None`.

**`_event_body(appointment) -> dict`** — `:308`
`end = start + duration_minutes(appointment.event_type)` (`:313`) — note this calls `duration_minutes` **without** a tenant, so a tenant-overridden `event_durations` is not reflected in the pushed event's end time. `attendees` includes the lead's email only if present (`:315-317`). `summary` = `f"{appointment.get_event_type_display()} — {lead.full_name or lead.phone}"`; `description` carries lead name, phone, notes, and `appointment.manage_url`; `reminders: {"useDefault": True}`.

**`create_meet_event(account, appointment) -> str`** — `:333`
Adds `conferenceData.createRequest` with a fresh `requestId = uuid4().hex` and `conferenceSolutionKey: {"type": "hangoutsMeet"}` (`:341-345`), then:
```python
_service(creds).events().insert(calendarId="primary", body=body,
                                conferenceDataVersion=1, sendUpdates="all").execute()
```
`conferenceDataVersion=1` is required or Google silently ignores the conference request; `sendUpdates="all"` makes Google email the attendees. Meet-link extraction is defensive (`:353-357`): `ev["hangoutLink"]`, falling back to scanning `conferenceData.entryPoints` for the first `entryPointType == "video"`, else `""`. Saves `google_event_id` + `meet_link` onto the appointment.
**Never raises** (`:362-364`) — logs and returns `""`. Best-effort by contract: a Google outage must not fail a booking.

**`patch_event_time(account, appointment) -> bool`** — `:367` — no-op `False` if no `google_event_id`; patches only `start`/`end` with `sendUpdates="all"`. Never raises → `False` on failure.
**`delete_event(account, appointment) -> bool`** — `:388` — deletes the event, **clears `appointment.google_event_id`** so a later push can re-create cleanly. Never raises → `False`.

All three writes are called from `notify_booking_task` (`tasks.py:121-126`); `delete_event` has no in-repo caller.

---

### 7. `crm/services/call_evaluator.py` — call-quality rules (193 lines)

The design contract (`:3-8`): **deterministic rules first**, each computed from the transcript + the decision trace (`CallLog.trace`, written by `voice/postcall.save_call`), and when a rule fails it **names the exact evidence** — "a flag is never an unsupported guess." The optional LLM layer runs second, as a Celery task, skipped cleanly with no OpenAI key, and **can only ADD color, never overwrite a deterministic result**.

**Helpers:** `_ZONE_WORDS` (`:34-35`) = `("eastern time", "central time", "mountain time", "pacific time", "arizona time", "alaska time", "hawaii time", " time")` — note the trailing catch-all `" time"`. `_assistant_turns(transcript) -> list[str]` (`:38`) splits lines, keeps those starting `assistant:` (case-insensitive), strips the prefix. `_event_index(events, tool_name) -> int | None` (`:44`) returns the index of the **first** event with matching `tool` **and** `status == "success"` — a failed tool call doesn't count.

**`evaluate_call(call_log) -> dict`** — `:51`
Pure function of the row: no network, no LLM. Returns `{"rules": {...}, "score": int, "flags": [...]}`. Reads `transcript`, `trace`, `events = trace["tool_events"]`, and `booked = _event_index(events, "finalize_appointment") is not None`. The inner `rule(name, weight, passed, evidence)` closure (`:62`) writes `rules[name] = {"passed", "evidence", "weight"}`.

**The seven rules:**

| Rule | Weight | Applies when | Passes when | Line |
|---|---|---|---|---|
| `hold_before_finalize` | **3** | a `finalize_appointment` event exists | a successful `hold_appointment_slot` exists at an **earlier index** | `:66-73` |
| `readback_gap` | **2** | `hold_before_finalize` passed | NOT `same_hop` | `:75-83` |
| `timezone_spoken` | **2** | `booked` | some assistant turn contains a `_ZONE_WORDS` entry | `:85-90` |
| `excluded_day_compliance` | **3** | caller stated exclusions AND `booked` AND `lead_id` | booked local weekday not in `excluded` | `:92-107` |
| `dnc_respected` | **3** | a successful `mark_dnc` event exists | no scheduling tool fired after it | `:109-123` |
| `tool_failure_rate` | **1** | any tools ran | `failures * 2 < len(events)` | `:125-130` |
| `reply_length` | **1** | the assistant spoke | `avg_words < 60` | `:132-136` |

Rule mechanics worth spelling out:
- **`hold_before_finalize`** — "an appointment that appeared without a hold means the confirmation gate was bypassed" (`:11-13`). Evidence on failure: `f"finalize at event #{fin_idx} with no earlier successful hold"`.
- **`readback_gap`** — the read-back test. `same_hop = (fin_ts - hold_ts) < 2 and gap_turns <= 1` (`:80`), where `gap_turns = trace["llm"]["turns"]`. The reasoning (`:77-78`): a read-back requires a model reply *between* the two tool calls — if they fired back-to-back inside one tool-hop loop, nothing was read back. Both conditions must hold to fail it (sub-2-second gap **and** ≤1 turn), so it's conservative.
- **`timezone_spoken`** — "so the caller knows which clock the appointment is on."
- **`excluded_day_compliance`** — reads `trace["preferences"]["excluded_weekdays"]`, fetches the lead's latest `status="booked"` appointment by `-created_at` (`:96-97`), converts `start_time` to `appt.timezone` (fallback `"America/New_York"`, with a bare-except falling back to the UTC weekday, `:100-103`), and checks `local_wd not in excluded`.
- **`dnc_respected`** — the worst possible failure: "continuing to sell after a DNC request." Looks for any of `hold_appointment_slot` / `finalize_appointment` / `check_availability` in `events[dnc_idx+1:]` (`:113-116`). The comment explains the design honestly (`:117-119`): "Transcript granularity: we can't timestamp individual turns, so the tool trail is the deterministic signal" — hence the docstring's "at most one assistant turn follows (the goodbye)" describes the intent while the implementation measures the tool trail.
- **`tool_failure_rate`** — only `status == "temporary_failure"` counts as a failure (`:127`). `failures * 2 < len(events)` is integer-safe for "fewer than half."
- **`reply_length`** — "this is a phone call, not an essay."

**Scoring** (`:138-141`):
```python
total_weight  = sum(r["weight"] for r in rules.values())
passed_weight = sum(r["weight"] for r in rules.values() if r["passed"])
score = round(100 * passed_weight / total_weight) if total_weight else 100
flags = [name for name, r in rules.items() if not r["passed"]]
```
A weighted pass **ratio**, 0-100. The critical property, stated at `:26-27`: **rules that don't apply are skipped entirely rather than counted as passes**, so they contribute to neither numerator nor denominator and scores stay comparable across calls with different shapes. A call where no rule applied scores `100`.

**`analyze_call(call_log_id)`** — `:145`
Returns `None` if the call is missing **or has no transcript** (`:152-153`). Runs `evaluate_call`, then `CallAnalysis.objects.update_or_create(call_log=call_log, defaults={tenant, rules, score, flags})` (`:156-160`) — an upsert, so re-analysis refreshes rather than duplicates (`CallAnalysis.call_log` is a `OneToOneField`, `crm/models.py:406`). Then the LLM layer in a try/except that logs `"…(deterministic result kept)"` (`:162-169`) and saves **only** `update_fields=["llm"]` — structurally guaranteeing it can't clobber `rules`/`score`/`flags`.

**`_llm_layer(call_log) -> dict`** — `:173`
Returns `{}` immediately if `voice.tenancy.openai_key()` is falsy (`:176-177`) — that's the clean skip. Otherwise `OpenAI(api_key=...).chat.completions.create(model=tenancy.openai_model(), temperature=0.2, ...)` with a system prompt that scopes it deliberately: *"Reply with 2-3 short bullet points on conversational quality (tone, pacing, missed cues). Do not judge factual accuracy — that is checked separately."* Transcript truncated to `[:8000]` chars, output to `[:2000]`. Returns `{"notes": …}`.

Dispatched by `analyze_call_task` (`tasks.py:180`), itself fired from `voice/postcall.py:117` via `db_transaction.on_commit(lambda: analyze_call_task.delay(call_log.id))`.

---

### 8. Supporting services & utils

#### 8.1 `crm/services/datetime_resolver.py` (118 lines)

The module premise (`:5-10`): three timezones are in play on every call — **business** (where appointments are booked), **caller** (what they mean by "my time"), and **UTC** (storage) — "and conflating them is the source of most scheduling bugs." Resolves the caller zone with explicit **provenance** instead of silently defaulting.

**`_SPOKEN_ZONE_NAMES`** — `:20-28` — `America/New_York`→`"Eastern Time"`, `America/Chicago`→`"Central Time"`, `America/Denver`→`"Mountain Time"`, `America/Phoenix`→`"Arizona Time"` (annotated `# no DST`), `America/Los_Angeles`→`"Pacific Time"`, `America/Anchorage`→`"Alaska Time"`, `Pacific/Honolulu`→`"Hawaii Time"`.

**`spoken_zone_name(tz, at=None) -> str`** — `:31` — table lookup, else `f"{at.astimezone(ZoneInfo(tz)).strftime('%Z')} Time"`, else the raw `tz`. The point (`:9-10`, `:32`): never a bare offset and never `"EST"`/`"EDT"` — "which is wrong for half the year." Caller: `voice/tools.py:493,497`.

**`is_valid_zone(tz) -> bool`** — `:44` — falsy → `False`; `ZoneInfo(tz)` under `except (ZoneInfoNotFoundError, ValueError, KeyError)`.

**`CallerTimezone`** — `:54` — a `@dataclass` with `tz`, `source` (`"stated" | "inferred" | "default"`), `confidence` (`"high" | "medium" | "low"`), and a `.spoken` property (`:61`) delegating to `spoken_zone_name`.

**`resolve_caller_timezone(*, stated="", lead=None) -> CallerTimezone`** — `:65`
Strict priority order, each tier documented with *why* its confidence is what it is (`:66-76`):
1. **Stated this call** → `high`. The model extracts the IANA zone from what the caller said ("I'm in Dhaka" → `Asia/Dhaka`); "this function just validates it's a real zone, it doesn't do the NLU itself."
2. **On file for the lead** → `medium`. Came from `validate.infer_timezone` at intake off the area code; "can be wrong (ported numbers, VOIP, area code doesn't match where the person actually lives)."
3. **Business timezone** → `low`. Explicitly: "this means we don't actually know the caller's timezone, not that we've confirmed it matches the business's."

**`resolve_business_timezone(tenant=None) -> str`** — `:87` — thin passthrough to `scheduling.business_timezone`.

**`validate_date_string(date_str, *, tenant=None, max_window_days=None) -> (bool, str)`** — `:91`
Rejects a tool-provided date **before it reaches any DB work**. Three checks → `(False, reason)`: not `YYYY-MM-DD` → `"not a valid YYYY-MM-DD date"` (`:105`); earlier than business-tz "today" → `"that date is in the past"` (`:111`); beyond `today + window` (default `_cfg(tenant)["MAX_BOOKING_WINDOW_DAYS"]`, 90) → `f"that date is more than {window} days out"` (`:116`). The reason string "is meant to be relayed back to the model so it re-derives the date from the injected calendar instead of the call silently proceeding on a hallucinated/miscalculated date" (`:94-96`). Callers: `voice/tools.py:540,697,950`.

#### 8.2 `crm/services/lead_score.py` (59 lines)

"Kept deliberately simple and rule-based so the team can tune thresholds without retraining anything" (`:4-6`).

`_HOT_TIMELINE` (`:11`) = `("asap", "immediately", "this week", "0-30", "within a month", "30 days", "ready now")`; `_WARM_TIMELINE` (`:12`) = `("1-3 month", "1-6 month", "few months", "soon", "this year")`.

**`_timeline_bucket(timeline) -> str`** — `:15` — lowercases, substring-matches hot then warm, else `"nurture"` if the string is non-empty, `"unknown"` if empty.

**`score_lead(*, disposition, collected) -> dict`** — `:24` — returns `{urgency_score, status, next_action}` built by `_r` (`:58`).
**Hard outcomes from disposition take precedence** (`:31-43`):

| Disposition | urgency | status | next_action |
|---|---|---|---|
| `DO_NOT_CONTACT` | `UNQUALIFIED` | `DNC` | `"suppress / stop automation"` |
| `WRONG_NUMBER`, `SPAM` | `UNQUALIFIED` | `CLOSED` | `"no action"` |
| `BOOKED` | `HOT` | `BOOKED` | `"appointment booked"` |
| `TRANSFERRED` | `HOT` | `TRANSFERRED` | `"human handling"` |
| `CALLBACK` | `WARM` | `CALLBACK` | `"scheduled callback"` |
| `NO_ANSWER` | `UNKNOWN` | `NEW` | `"retry sequence"` |

Otherwise infer from collected signals (`:45-55`): `bucket = _timeline_bucket(collected["timeline"])`; `wants_appt = str(collected["appointment_interest"]).lower() in ("yes", "true", "1")` — string-coerced so a real bool, `"yes"`, or `1` all work. Then hot-or-wants-appt → `(HOT, CONTACTED, "immediate transfer or booking")`; warm → `(WARM, CONTACTED, "book consultation / follow-up")`; nurture → `(NURTURE, NURTURE, "add to nurture campaign")`; else → `(UNKNOWN, CONTACTED, "manual review")`.

Callers: `voice/postcall.py:98` (with `collected={}`), `api/views.py:285`.

#### 8.3 `crm/utils/consent.py` (77 lines)

"These are the single chokepoint for compliance" (§3, §3.1, §17 TCPA).

**`can_call(lead) -> (bool, str)`** — `:10` — five gates in order: `is_dnc` → `"lead marked do-not-contact"`; `is_archived` (via `getattr` default `False`) → `"lead is archived"`; `not voice_consent` → `"no voice consent on record"`; **`SuppressedNumber.is_suppressed(lead.phone, tenant=…)`** → `"number is on the suppression list"` (`:18-23`) — the standalone suppression list (Part P1.11) "survives lead purge/re-import, so a purged DNC number can never be dialed again no matter how it re-enters the CRM"; then `is_within_calling_window(lead)`. Success → `(True, "ok")`.

**`can_sms(lead, respect_quiet_hours=False) -> (bool, str)`** — `:30` — `is_dnc` → `not sms_consent` → `not phone` → optionally the calling window, prefixed `f"quiet hours: {reason}"` (`:46`). The default is `False`, and the docstring explains the split (`:33-36`): quiet hours are for "marketing-adjacent kinds (recaps, follow-ups), not for appointment confirmations/reminders: a 30-minute reminder before an appointment the caller chose must not be silenced by the window." `crm/tasks._QUIET_HOURS_KINDS` is what actually decides.

**`can_email(lead) -> (bool, str)`** — `:50` — `is_dnc` → `not email_consent` → `not email`. No quiet hours.

**`revoke_all(lead, source="sms-stop", note="")`** — `:61` — the STOP / DNC handler. Flips `is_dnc=True` and **all three** consents to `False`, sets `status="dnc"` (`:65-72`), then writes **three** `Consent` audit rows — one per `Consent.Channel` (VOICE/SMS/EMAIL) with `action=REVOKED` and the given `source`/`note` (`:73-77`). Callers: `api/views.py:736` (`mark-dnc` function), `api/views.py:952` (SMS STOP webhook), `api/views.py:1098` (dashboard), `voice/tools.py:897` (`source="voice-call"`).

#### 8.4 `crm/utils/hours.py` (31 lines)

**`is_within_calling_window(lead) -> (bool, str)`** — `:14`
Timezone resolution chain (`:19`): `lead.timezone` → `infer_timezone(lead.phone)` → `settings.TIME_ZONE`, with a bare-except `ZoneInfo` fallback (`:21-23`). Window is **`[CALL_WINDOW_START_HOUR, CALL_WINDOW_END_HOUR)`** in the **lead's local tz** — `9` and `20` by default (`config/settings.py:16-17`, env-overridable). Returns rich reasons: `f"within window ({now_local:%H:%M} {tz_name})"` or `f"outside calling window ({now_local:%H:%M} {tz_name}, allowed {start}:00-{end}:00)"` — these strings surface directly in the admin's "Skipped {lead}: {reason}" message. Hour-granularity only (compares `now_local.hour`).

#### 8.5 `crm/utils/validate.py` (34 lines)

**`normalize_phone(raw, default_region="US") -> str | None`** — `:6` — `phonenumbers.parse` under `except NumberParseException` → `None`; **also `None` if `not is_valid_number(num)`** (`:14`) — parseable is not enough. Returns `PhoneNumberFormat.E164` (e.g. `+17182061340`).
**`infer_timezone(e164_phone) -> str | None`** — `:19` — `pn_timezone.time_zones_for_number`, **filtering the library's `"Etc/Unknown"` sentinel** (`:28-29`), returns the first remaining zone or `None`. Best-effort by area code.
**`normalize_email(raw) -> str`** — `:33` — `(raw or "").strip().lower()`. Never `None`.

Callers: `api/views.py:155,178,192,691,823,836,839`, `voice/tools.py:453,753`, `voice/relay_server.py:82`, `sheets_sync.py:91,110,113`, `test_call.py:40,50`, and `hours.py:19`.

#### 8.6 `crm/utils/dedupe.py` (25 lines)

**`phone_hash(e164_phone) -> str`** — `:8` — `sha256((e164_phone or "").encode()).hexdigest()`. Matches `Lead.save`'s auto-hash (`crm/models.py:206-207`) and `SuppressedNumber.phone_hash` (`crm/models.py:253`), where the raw number is deliberately not stored.
**`find_recent_duplicate(e164_phone, within_hours=24, tenant=None)`** — `:12` — most recent `Lead` with the same `phone_hash` created within the window, tenant-scoped, `.order_by("-created_at").first()`. Local import of `Lead` "to avoid an app-loading cycle" (`:18`). Caller: `api/views.py:160`.

#### 8.7 `crm/utils/log_redaction.py` (43 lines)

PII redaction for log output (Part P2.8). "Phone numbers routinely flow through log messages (dial attempts, SMS sends, webhook reconciliation) — this filter masks their middle digits BEFORE the record is emitted, so aggregated/shipped logs don't become an unintentional PII store" (`:3-7`). Wired at `config/settings.py:358`: `"redact_phones": {"()": "crm.utils.log_redaction.PhoneRedactionFilter"}`.

**`_PHONE_RE = re.compile(r"\+?\d[\d\-\s()]{5,}\d")`** — `:20` — with a comment recording a real bug caught in test output, not hypothetically (`:17-19`): **`.` is deliberately NOT a separator**, because our logs write E.164 (`+12025551234`) and including it "made long decimals (Celery task durations like `0.030000000000005s`) look like phone numbers."

**`_mask(match) -> str`** — `:23` — strips non-digits; `< 7` digits → returns the raw match untouched; else `f"{raw[:3]}{'*' * max(0, len(digits) - 4)}{digits[-2:]}"` — keeping the first/last two so "a specific number can still be correlated across log lines without being readable" (`:10-11`).

**`PhoneRedactionFilter(logging.Filter)`** — `:31`; **`filter(record) -> bool`** — `:34` — operates on `record.getMessage()` (the **fully-formatted** message, so `%s`-interpolated numbers are caught), and on a change sets `record.msg = redacted` and **`record.args = ()`** (`:39-40`) — required, or the handler would re-apply `%` formatting to the already-formatted string. Wrapped in `except Exception: pass` and **always returns `True`** (`:41-43`) — "a broken filter must never suppress the log line itself."

#### 8.8 `crm/services/web_search.py` (43 lines)

The seam, not an integration. Premise (`:3-9`): `lookup_info` answers from the tenant's own KB (`voice/rag.py`) and "must never guess at facts outside that KB," but some caller questions are legitimately about the outside world ("what are mortgage rates today").

**`is_configured() -> bool`** — `:18` — `bool(settings.WEB_SEARCH_API_KEY)`.
**`search(query) -> str | None`** — `:22` — not configured → `None`; else `_search_impl` under a blanket `except Exception` → logs and returns `None`. "Never raises — a broken search backend must degrade to 'no live access', not crash the call."
**`_search_impl(query)`** — `:35` — **intentionally unimplemented**: raises `NotImplementedError("WEB_SEARCH_API_KEY is set but no search provider is wired up yet — implement crm.services.web_search._search_impl for the chosen provider.")`. The rationale is precise (`:37-40`): wiring a provider behind this exact signature is a follow-up, and `is_configured()` "keeps that follow-up from ever being silently skipped once a key IS set."

Net current behavior: with no `WEB_SEARCH_API_KEY`, `search()` returns `None` "so the tool gives an honest 'no live access' answer instead of ever fabricating a result." With a key set but no provider, `_search_impl` raises → caught → still `None`. Caller: `voice/tools.py:873-875`.

#### 8.9 `crm/services/sheets_sync.py` (144 lines)

Google Sheet → leads (spec §13 intake). Auth is a **service-account JSON stored on the `SheetSource`**; share the sheet with the service account's `client_email` (Viewer is enough) (`:4-6`). `_SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]` (`:18`).

**`_AUTODETECT`** — `:20-29` — field → candidate header substrings, used when `column_map` is blank: `name`→`("name","full name","contact")`, `first_name`→`("first",)`, `last_name`→`("last",)`, `phone`→`("phone","mobile","cell","number")`, `email`→`("email","e-mail")`, `service`→`("service","interest","type")`, `message`→`("message","note","comment")`.

**`_service(source)`** — `:32` — `service_account.Credentials.from_service_account_info(json.loads(source.service_account_json), scopes=_SCOPES)` → `build("sheets", "v4", ..., cache_discovery=False)`.
**`_resolve_columns(headers, column_map) -> dict`** — `:41` — `{field: column_index}`. Explicit `column_map` wins and is matched case-insensitively on trimmed header names (`:45-50`); otherwise auto-detect takes the **first** header containing any needle (`:51-56`).
**`_cell(row, cols, field) -> str`** — `:59` — index-safe: missing field or short row → `""` (Sheets omits trailing empty cells, so short rows are normal).

**`sync_source(source) -> dict`** — `:66` — returns `{created, called, skipped}`.
1. `values().get(spreadsheetId=source.spreadsheet_id, range=source.worksheet)` (`:72-77`).
2. Fewer rows than `source.header_row` → stamp `last_synced` and return zeros (`:79-83`).
3. `headers = values[hr-1]`; `data_rows = values[hr:]`; resolve columns.
4. **`new_rows = data_rows[source.last_row:]`** (`:89`) — a **row-offset watermark**, not a per-row id. Cheap and index-free, but it means inserting a row above the watermark, or reordering, is missed.
5. Per row (`:90-123`): `normalize_phone` → falsy → `skipped`; `Lead.objects.filter(tenant=source.tenant, phone=phone).exists()` → `skipped` (dedupe is by exact phone, tenant-scoped, all-time — not the 24 h `dedupe.find_recent_duplicate` used by intake). Name splitting: `first` = explicit column or `name.split(" ")[0]`; `last` = explicit or the remaining words joined (`:100-101`). `service` is validated against `dict(ServiceInterest.choices)` and falls back to `source.default_service_interest` (`:102-103`). Creates the `Lead` with `lead_source="crm"`, `timezone=infer_timezone(phone) or ""`, `voice_consent=source.voice_consent`.
6. **`if source.auto_call:`** (`:119-123`) — `trigger_outbound_call(lead, call_type="qualify")`, counting `called` only when `.get("started")`.
7. **`source.last_row = len(data_rows)`** (`:125`) — the watermark advances to the full count regardless of how many rows were skipped, so skipped rows are never retried.

**`sync_all() -> dict`** — `:132` — every `SheetSource.objects.filter(enabled=True)`, each in its own try/except so one broken sheet doesn't stop the rest; accumulates `{created, called, skipped}`. Callers: `scheduler._sync_sheets` (`:201`), `tasks.sync_sheets_task` (`:177`), `manage.py sync_sheets`.

---

### 9. `crm/admin.py` — the CRM dashboard (294 lines)

"Django admin = the CRM dashboard (replaces Google Sheets)" (`:1-5`).

**`LeadAdminForm(forms.ModelForm)`** — `:26` — adds a **non-model** `call_immediately` `BooleanField` (`:28-32`), label `"Call immediately (trigger AI call on save)"`, help text `"On save, place an outbound Retell call now (subject to consent / hours / DNC)."`. `__init__` (`:38`) sets `initial = self.instance.pk is None` — **default ON for new leads, OFF when editing**, so re-saving an existing lead doesn't accidentally re-dial.

**Inlines:**
- `CallLogInline` (`:44`) — fully read-only (`readonly_fields = fields`), `can_delete=False`. Custom **`recording_link`** (`:51`): `recording_file` → `▶ recording`; else `recording_url` → `▶ recording (legacy)`; else `recording_status == "pending"` → `"processing…"`; else `"—"`.
- `AppointmentInline` (`:63`) — editable, with `calcom_booking_id` read-only (a legacy field from the pre-native-scheduling era).
- `MessageInline` (`:70`) — read-only, `can_delete=False`.
- `ConsentInline` (`:78`) — only `created_at` read-only, so consent rows can be added by hand.

**`@admin.register(Lead) LeadAdmin`** — `:85`
- `list_display` (`:88-99`): `full_name`, `tenant`, `phone`, `service_interest`, `status_badge`, `urgency_score`, `disposition`, `next_action`, `consent_flags`, `created_at`.
- `list_filter` (`:100`): `tenant`, `status`, `urgency_score`, `service_interest`, `is_dnc`, `lead_source`. `search_fields` (`:101`) includes `target_locations`.
- `readonly_fields` (`:102`): `phone_hash`, `call_attempts`, `created_at`, `updated_at`.
- `fieldsets` (`:106-123`): **Identity**, **Intent / source**, **Qualification**, **Consent**, **Workflow / scoring**, **AI call** (just `call_immediately`), **Timestamps**.
- **`save_model`** (`:125`) — the manual trigger: after `super().save_model`, if `call_immediately` was checked → `trigger_outbound_call(obj, call_type="qualify")`, then `message_user` with `f"📞 Call started for {obj}."` at `SUCCESS` or `f"Call not started: {result.get('reason', 'unknown')}"` at `WARNING`. The reason string comes straight from `can_call`/the provider.

**Custom displays:**
- **`full_name`** (`:139`, `@admin.display(description="Name")`) — `obj.full_name or "(no name)"`.
- **`status_badge`** (`:143`, description `"Status"`) — a colored pill via `format_html`; colors (`:145-149`): `new`→`#2563eb`, `calling`→`#9333ea`, `contacted`→`#0891b2`, `booked`/`transferred`→`#16a34a`, `callback`→`#ca8a04`, `nurture`→`#64748b`, `closed`→`#475569`, `dnc`→`#dc2626`, default `#475569`.
- **`consent_flags`** (`:157`, description `"Consent"`) — `is_dnc` short-circuits to a red bold `DNC`; else emoji per flag: `📞` voice, `💬` SMS, `✉` email; `"—"` if none.

**Custom action:**
- **`action_call_now`** (`:170`) — `@admin.action(description="Call now / Re-engage (trigger Retell)")`. Import is function-local "to avoid a hard import at module load if Retell isn't configured" (`:172`). Loops the queryset calling `trigger_outbound_call(lead, call_type="re-engage")`, tallying `ok`/`skipped`, emitting a `WARNING` per skip with its reason, then a `SUCCESS` summary `f"Started {ok} call(s)."` and — **only when nothing succeeded** (`:189`) — an `INFO` `f"{skipped} call(s) skipped."`.

**Other registered models:**

| Model | Admin | Notable |
|---|---|---|
| `CallLog` | `:193` | **entirely read-only** — `readonly_fields = [f.name for f in CallLog._meta.fields]` (`:198`) |
| `Appointment` | `:201` | list/filter by `tenant`/`status`/`event_type` |
| `Message` | `:208` | filter by `kind`/`channel`/`status` |
| `Consent` | `:215` | the TCPA audit trail |
| `SheetSource` | `:222` | `readonly_fields = ("last_row", "last_synced", "created_at")`; **action `action_sync_now`** (`:229`) — `@admin.action(description="Sync now (import new rows → optional AI call)")`, per-source try/except reporting `f"{source.name}: created {r['created']}, called {r['called']}, skipped {r['skipped']}."` or an `ERROR` |
| `KnowledgeChunk` | `:245` | **`has_add_permission → False`** (`:256`) — "built by `manage.py ingest_knowledge`"; custom **`short_text`** display (`:252`) truncating to 90 chars + `…` |
| `Task` | `:260` | `date_hierarchy = "start"` |
| `TimeOff` | `:268` | `date_hierarchy = "start"` |
| `GoogleAccount` | `:276` | tokens in `readonly_fields` (`:281-282`) — visible but not editable |
| `GoogleCalendarEvent` | `:285` | **`has_add_permission → False`** (`:292`) — "imported from Google Calendar" |

---

### 10. Management commands

**`run_scheduler.py:14`** — covered in §5.4.

**`sync_sheets.py:11`** — `help = "Import new rows from all enabled Google Sheet sources."` `handle` (`:14`) calls `sync_all()` and prints `f"Sheets sync done — created {…}, called {…}, skipped {…}."` in `self.style.SUCCESS`. No args. Docstring: "Run on a schedule (cron / Celery beat) for live sync."

**`ingest_knowledge.py:18`** — rebuilds a tenant's RAG knowledge base (Part P3): gathers `KnowledgeSource` rows (website URLs + uploaded PDF/DOCX/Markdown) plus optionally the bundled `knowledge/*.md`, chunks, embeds, stores as that tenant's `KnowledgeChunk` rows. Args (`:21-25`): `--tenant <slug>` (defaults to the first tenant — "dev convenience") and `--defaults` (also ingest the bundled files). `handle` (`:26`): resolves the tenant or `CommandError(f"No tenant with slug {…!r}.")` / `CommandError("No tenants exist. Create one (signup) first.")`; calls `voice.ingest.rebuild_knowledge(tenant, include_default_files=opts["defaults"])`, translating a `RuntimeError` (missing OpenAI key) into a `CommandError` (`:39-40`); prints `f"Ingested {result['created']} chunks from {result['sources']} source(s)."` Needs the platform OpenAI key (`PlatformSetting` or `VOICE_OPENAI_API_KEY`).

**`test_call.py:18`** — triggers a backend → provider outbound call end-to-end. Args (`:21-26`): `--tenant-slug` (**required**, "required to scope the call correctly"), `--phone`, `--lead-id`, `--name`. `handle` (`:28`):
1. Resolve tenant or `CommandError`.
2. `--lead-id` path: `Lead.objects.filter(id=…, tenant=tenant)` — **tenant-scoped**, so you can't cross-tenant dial by id.
3. `--phone` path: `normalize_phone` or `CommandError("Provide a valid --phone (E.164) or --lead-id.")`; reuse the newest matching lead for that tenant, else create one with `voice_consent=True`, `lead_source="manual"`, `timezone=infer_timezone(phone) or ""`, splitting `--name` via `.partition(" ")` (`:45`). For a **reused** lead it force-sets `voice_consent = True` (`:55-57`) — the command exists to test dialing, so it removes the consent gate as an obstacle.
4. `trigger_outbound_call(lead, call_type="qualify")` → `f"[OK] Call started - call_id={…}"` or `f"[SKIP] Not started - {reason}"`. Docstring notes it "exits gracefully with the reason (no call placed)" when creds are missing.

---

### 11. Cross-cutting observations from the read

These are factual notes about the code as written, useful when navigating it:

1. **Two live retry systems** with different cadences (`scheduler.RETRY_DELAY = 2h`, `RETRY_MAX = 2` vs. `tasks._RETRY_BACKOFF_SECONDS = {2: 12min, 3: 24h}`), reached by different triggers — the stale-call sweep / Telnyx hangup webhook use the former, `api/views.py:578` uses the latter. Both cap at 3 dials and both fall back to SMS/email.
2. **The Retell branch of `trigger_outbound_call`** (`retell.py:63-110`) is the only dial path without the `usage.within_call_quota` gate, `usage.record`, or `audit.log("call.started")` — the Twilio and Telnyx paths have all three.
3. **`google_calendar._event_body`** (`:313`) calls `scheduling.duration_minutes(appointment.event_type)` without a `tenant`, so a tenant's `event_durations` override isn't reflected in the pushed event's end time; `patch_event_time` (`:376`) does the same.
4. **`scheduling._working_window`** uses `.replace(hour=…)` on a zone-aware midnight (`:118-119`), which doesn't re-normalize the UTC offset across a DST transition.
5. **`crm/emails.py:91-101`** registers `_reminder_30m` and `_no_answer` under both a bare string and the equal `Message.Kind` member — the same dict key twice, harmless. `Message.Kind.REMINDER_2H`, `POST_CALL`, and `CALLBACK_CONFIRM` have SMS templates but no email renderer, so `send_email_task` with those kinds raises `ValueError` at `crm/emails.py:117`.
6. **`SlotHold.idempotency_key`** (`booking.py:89`) embeds `djtz.now().timestamp()`, making it unique-per-request rather than a dedupe key; replay protection for finalize comes from the `SlotHoldStatus.FINALIZED` check (`booking.py:104`), not the key.
7. **`select_for_update` is a no-op on SQLite** — the double-book guard is documented as enforced on Postgres only (`scheduling.py:327`).
8. **The `is_test=False` filter appears in exactly the right four places** — `_booked_intervals:130`, `create_booking`'s `lock_qs:329`, `reschedule_booking`'s `lock_qs:375`, and `_send_30min_reminders:166` — which is what makes test bookings visible but inert.

---

## Frontend — React Dashboard

The frontend is a Vite + React 18 + TypeScript SPA at `frontend/`, serving a multi-tenant AI-calling CRM dashboard plus two unauthenticated public screens (lead intake, self-serve appointment management). It talks to the Django backend purely over JSON/REST with a JWT bearer token.

---

### 1. Stack & build

#### Dependencies (`frontend/package.json`)

| Package | Version | Role |
|---|---|---|
| `@tanstack/react-query` | `^5.59.0` | All server state (queries, mutations, cache invalidation) |
| `axios` | `^1.7.7` | HTTP client + interceptors (`src/api/client.ts:20`) |
| `lucide-react` | `^0.460.0` | Icon set used across every screen |
| `react` | `^18.3.1` | — |
| `react-dom` | `^18.3.1` | — |
| `react-router-dom` | `^6.26.2` | Routing (`BrowserRouter`, nested layout route) |

devDependencies: `@types/react ^18.3.10`, `@types/react-dom ^18.3.0`, `@vitejs/plugin-react ^4.3.2`, `autoprefixer ^10.4.20`, `postcss ^8.4.47`, `tailwindcss ^3.4.13`, `typescript ^5.6.2`, `vite ^5.4.8`.

Package meta: `"name": "jahid-ai-calling-frontend"`, `"private": true`, `"version": "0.1.0"`, `"type": "module"`.

#### Scripts (`package.json:6-10`)

- `dev` → `vite` (port 5173)
- `build` → `tsc -b && vite build` (project-references type-check gate, then bundle to `dist/`)
- `preview` → `vite preview`

There is **no** `lint` or `test` script, and no test files exist under `frontend/src`.

#### Vite config (`vite.config.ts`)

```ts
export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
});
```

**There is no dev proxy.** `server.proxy` is not configured, so the browser calls the Django backend **cross-origin** at the absolute `VITE_API_BASE` URL and relies on backend CORS (the `frontend/README.md:21-22` notes the backend must allow `http://localhost:5173`). Also present in the directory: `vite.config.js`, `vite.config.d.ts`, `tsconfig.tsbuildinfo`, `tsconfig.node.tsbuildinfo` — build artifacts of `tsc -b`, not hand-authored sources.

#### Env vars (`frontend/.env.example`)

Exactly one variable exists; `grep import.meta.env` across `src` returns a single hit.

```
# Base URL of the Django backend API. No trailing slash.
VITE_API_BASE=http://localhost:8000/api
```

Resolved at `src/api/client.ts:18`:

```ts
const baseURL = import.meta.env.VITE_API_BASE ?? "http://localhost:8000/api";
```

`??` (not `||`), so an empty-string `VITE_API_BASE` would win over the fallback and produce relative-path requests. `src/vite-env.d.ts` contains only `/// <reference types="vite/client" />` — `ImportMetaEnv` is **not** augmented, so `VITE_API_BASE` is untyped (`any`).

#### TypeScript (`tsconfig.json`)

`target: ES2020`, `module: ESNext`, `moduleResolution: "bundler"`, `jsx: "react-jsx"`, `lib: ["ES2020","DOM","DOM.Iterable"]`, `strict: true`, `noEmit: true`, `isolatedModules: true`, `moduleDetection: "force"`, `useDefineForClassFields: true`, `allowImportingTsExtensions: true`, `resolveJsonModule: true`, `skipLibCheck: true`, `noFallthroughCasesInSwitch: true`. Notably **`noUnusedLocals: false` and `noUnusedParameters: false`** — dead code is not flagged by the build. `include: ["src"]`, with a project reference to `./tsconfig.node.json`.

#### Tailwind (`tailwind.config.js`) + PostCSS

`content: ["./index.html", "./src/**/*.{ts,tsx}"]`, no plugins. The theme is a bespoke **dark-only** design system (there is no light mode; `index.css:7` hard-sets `color-scheme: dark`):

- **Surfaces**: `base #0A0A0B` (page), `surface #131317` (cards), `raised #1A1A1F` (hover/nested), `overlay #1F1F26` (modals), `line #26262B`, `line-strong #34343B`.
- **Text**: `ink #E7E7EA`, `muted #9A9AA5`, `faint #6E6E78`.
- **Accent (azure)**: `accent.DEFAULT #3B82F6`, `accent.hover #2563EB`, `accent.soft #172554`, `accent.fg #FFFFFF`. A legacy `brand.{50,100,500,600,700,900}` scale is kept as an alias for lingering references.
- **Semantic**: `success #34D399`, `warning #FBBF24`, `danger #F87171`, `info #60A5FA`.
- **Font**: `sans: ["Inter","system-ui","Segoe UI","sans-serif"]` — Inter is loaded from Google Fonts in `index.html:6-10` (weights 400/500/600/700, with `preconnect`).
- **Shadows**: `card`, `pop`, `glow`. **Gradients**: `accent-grad`, `surface-grad`, `sidebar-grad`. **Keyframes**: `fade-in`, `shimmer`; animation `fade-in .18s ease-out`.

`postcss.config.js` wires `tailwindcss` + `autoprefixer`. `index.html:11` sets the title `Jahid Khan — AI Calling Dashboard` and mounts `#root` from `/src/main.tsx`.

#### App bootstrap (`src/main.tsx`)

Provider order (outermost → innermost): `React.StrictMode` → `QueryClientProvider` → `BrowserRouter` → `AuthProvider` → `ToastProvider` → `App`. The QueryClient default options (`main.tsx:11-13`):

```ts
new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } } });
```

---

### 2. Routing map (`src/App.tsx`)

| Path | Component | Guard | Chrome |
|---|---|---|---|
| `/apply` | `PublicLeadForm` | **Public** | Standalone (own `Shell`) |
| `/manage/:token` | `ManageAppointment` | **Public** | Standalone |
| `/login` | `Login` | **Public** | `AuthShell` |
| `/signup` | `Signup` | **Public** | `AuthShell` (imports `AuthShell`/`Field` from `Login.tsx`) |
| `/` | `Overview` | `RequireAuth` | `Layout` |
| `/leads` | `Leads` | `RequireAuth` | `Layout` |
| `/leads/:id` | `LeadDetail` | `RequireAuth` | `Layout` |
| `/appointments` | `Appointments` | `RequireAuth` | `Layout` |
| `/calendar` | `Calendar` | `RequireAuth` | `Layout` |
| `/test-agent` | `TestAgent` | `RequireAuth` | `Layout` |
| `/settings` | `Settings` | `RequireAuth` | `Layout` |
| `/admin` | `Admin` | `RequireAuth` **+ in-component `is_staff` check** | `Layout` |
| `*` | — | — | `<Navigate to="/" replace />` |

The eight dashboard routes are children of a single pathless layout route (`App.tsx:28-43`) whose element is `<RequireAuth><Layout /></RequireAuth>`, so the guard runs once and `Layout` renders `<Outlet />`.

`/admin` carries a **second** gate inside the page: `Admin.tsx:14-15` does `const { user } = useAuth(); if (!user?.is_staff) return <Navigate to="/" replace />;` — a non-staff authenticated user is bounced to Overview. (This is a conditional return placed before no hooks in `Admin`, so it is hook-safe.) The sidebar likewise only renders the "Platform admin" link when `user?.is_staff` (`Sidebar.tsx:36`).

Note the catch-all redirects *everything* unknown to `/`, which then re-triggers `RequireAuth` → `/login` for signed-out users.

---

### 3. `src/api/client.ts` (388 lines)

#### Base URL, instance, auth injection

- `baseURL` from `VITE_API_BASE` (`client.ts:18`), fallback `http://localhost:8000/api`.
- `export const http = axios.create({ baseURL, timeout: 20000 })` (`client.ts:20`) — a **20 s** timeout applies to every call, including blob downloads (`getCallRecording`) and long LLM operations (`rebuildKnowledge`, `generateLeadScript`, `testTurn`, `syncSheet`).
- **Token store** (`client.ts:23-38`) — `localStorage`, keys `ac_access` and `ac_refresh`:
  ```ts
  export const tokenStore = {
    get access() { return localStorage.getItem(ACCESS_KEY); },
    set(access: string, refresh?: string) { localStorage.setItem(ACCESS_KEY, access); if (refresh) localStorage.setItem(REFRESH_KEY, refresh); },
    clear() { localStorage.removeItem(ACCESS_KEY); localStorage.removeItem(REFRESH_KEY); },
  };
  ```
- **Request interceptor** (`client.ts:41-45`) — attaches `Authorization: Bearer ${t}` to **every** request when an access token exists, including the public `/leads/intake` and `/appointments/manage/*` calls.
- **Response interceptor** (`client.ts:48-60`) — on HTTP **401** it clears the token store and hard-navigates via `window.location.assign("/login")`, **unless** `window.location.pathname` starts with `/login`, `/signup`, or `/apply`. The error is always re-rejected (`Promise.reject(error)`) so per-call `onError` handlers still fire.

**Refresh tokens are stored but never used** — `REFRESH_KEY` is written by `tokenStore.set` and cleared, but no code path reads it and there is no refresh/retry interceptor. An expired access token therefore results in a hard bounce to `/login`, not a silent refresh.

#### Exported interfaces defined in `client.ts` (not `types.ts`)

- `LeadFilters` (`:62-68`) — `status?`, `service_interest?`, `urgency_score?`, `search?`, `page?: number`.
- `AuthResult` (`:70-74`) — `access`, `refresh`, `tenant: { name; slug }`.
- `Me` (`:75-79`) — `email`, `is_staff: boolean`, `tenant: { name; slug } | null`.
- `AgentSettings` (`:81-88`) — `agent_name`, `business_name`, `agent_prompt`, `welcome_greeting`, `tts_voice`, `telnyx_tts_voice`.
- `VoiceOption` (`:89-92`) — `id`, `label`.
- `VoiceCatalog` (`:93-97`) — `twilio: VoiceOption[]`, `telnyx: VoiceOption[]`, `active_provider: string`.
- `TelephonyStatus` (`:98-107`) — `configured`, `from_number`, `account_sid_masked`, `valid: boolean | null`, `provider`, `telnyx_configured`, `telnyx_from_number`, `public_base_configured`.
- `TelephonyInput` (`:108-113`) — `twilio_account_sid?`, `twilio_auth_token?`, `twilio_from_number?`, `transfer_number?`.
- `GoogleSettings` (`:115-122`) — `configured`, `client_id_masked`, `has_secret`, `redirect_uri`, `connected`, `connected_email`.
- `SheetSource` (`:124-138`) — `id`, `name`, `spreadsheet_id`, `worksheet`, `header_row`, `default_service_interest`, `auto_call`, `voice_consent`, `enabled`, `last_row`, `last_synced: string|null`, `has_credentials`, `created_at`.
- `SheetSourceInput` (`:139-147`) — `name?`, `spreadsheet_id`, `worksheet?`, `service_account_json`, `header_row?`, `auto_call?`, `voice_consent?`.
- `KnowledgeSource` (`:149-157`) — `id`, `kind`, `url`, `title`, `status`, `chunks`, `created_at`.
- `KnowledgePayload` (`:158-162`) — `sources: KnowledgeSource[]`, `chunk_count`, `last_ingested: string|null`.
- `UsageSummary` (`:164-171`) — `calls`, `call_minutes`, `sms`, `email`, `llm_tokens`, `embedding_tokens`.
- `AdminTenant` (`:172-186`) — `id`, `name`, `slug`, `status`, `owner_email`, `created_at`, `plan: string|null`, `sub_status: string|null`, `twilio_configured`, `kb_chunks`, `leads`, `usage: UsageSummary`, `limits: { call_minutes: number|null; sms: number|null }`.
- `AuditEntry` (`:187-196`) — `id`, `created_at`, `action`, `actor: string|null`, `tenant: string|null`, `target_type`, `target_id`, `ip: string|null`.
- `OpenAiKeyStatus` (`:197-202`) — `configured`, `model`, `embed_model`, `updated_at`.

#### The `api` object (`client.ts:204-388`) — every method

Every method unwraps with `.then((r) => r.data)` and does **no** try/catch — rejections propagate to React Query `onError` or page-level `catch`.

| Function | Method + endpoint | Params / body | Returns |
|---|---|---|---|
| `signup(email, password, business_name)` | `POST /auth/signup` | `{ email, password, business_name }` | `AuthResult` |
| `login(email, password)` | `POST /auth/login` | `{ username: email, password }` — **email is sent as `username`** | `{ access; refresh }` |
| `me()` | `GET /auth/me` | — | `Me` |
| `getAgentSettings()` | `GET /settings/agent` | — | `AgentSettings` |
| `saveAgentSettings(p)` | `PATCH /settings/agent` | `Partial<AgentSettings>` | `AgentSettings` |
| `getVoices()` | `GET /settings/voices` | — | `VoiceCatalog` |
| `getVoiceSample(provider, voiceId)` | `GET /settings/voices/{provider}/{encodeURIComponent(voiceId)}/sample` | `responseType: "blob"` | `Blob` |
| `getCallRecording(callId)` | `GET /calls/{callId}/recording` | `responseType: "blob"` | `Blob` |
| `getTelephony(validate = false)` | `GET /settings/telephony` | `params: validate ? { validate: 1 } : {}` | `TelephonyStatus` |
| `saveTelephony(p)` | `PATCH /settings/telephony` | `TelephonyInput` | `TelephonyStatus` |
| `getGoogleSettings()` | `GET /settings/google` | — | `GoogleSettings` |
| `saveGoogleSettings(p)` | `PATCH /settings/google` | `{ google_client_id?; google_client_secret? }` | `GoogleSettings` |
| `getSheets()` | `GET /settings/sheets` | — | `{ sources: SheetSource[] }` |
| `addSheet(p)` | `POST /settings/sheets` | `SheetSourceInput` | `{ sources; share_with?; hint? }` |
| `deleteSheet(id)` | `DELETE /settings/sheets/{id}` | — | `any` |
| `syncSheet(id)` | `POST /settings/sheets/{id}/sync` | `{}` | `{ created; called; skipped; sources }` |
| `getKnowledge()` | `GET /settings/knowledge` | — | `KnowledgePayload` |
| `addKnowledgeUrl(url)` | `POST /settings/knowledge` | **`FormData`** with `url` | `any` |
| `addKnowledgeFile(file)` | `POST /settings/knowledge` | **`FormData`** with `file` | `any` |
| `deleteKnowledge(id)` | `DELETE /settings/knowledge/{id}` | — | `any` |
| `rebuildKnowledge()` | `POST /settings/knowledge/rebuild` | `{}` | `KnowledgePayload & { created: number }` |
| `testStart(p)` | `POST /agent/test/start` | `{ name?; service_interest?; phone?; email? }` | `{ session_id; greeting }` |
| `testTurn(session_id, text)` | `POST /agent/test/turn` | `{ session_id, text }` | `{ reply }` |
| `testEnd(session_id)` | `POST /agent/test/end` | `{ session_id }` | `any` |
| `adminTenants()` | `GET /admin/tenants` | — | `AdminTenant[]` (unwraps `.data.tenants`) |
| `adminSuspend(id)` | `POST /admin/tenants/{id}/suspend` | *no body arg* | `{ id; status }` — toggles suspend/reactivate |
| `adminAudit()` | `GET /admin/audit` | — | `AuditEntry[]` (unwraps `.data.entries`) |
| `adminGetOpenAiKey()` | `GET /admin/openai-key` | — | `OpenAiKeyStatus` |
| `adminSetOpenAiKey(openai_api_key, openai_model?)` | `PUT /admin/openai-key` | `{ openai_api_key, openai_model }` | `OpenAiKeyStatus` |
| `getMetrics()` | `GET /metrics` | — | `Metrics` |
| `getLeads(filters = {})` | `GET /leads` | `params: LeadFilters` | `Paginated<LeadListItem>` |
| `getLead(id: number \| string)` | `GET /leads/{id}` | — | `LeadDetail` |
| `getAppointments(when?)` | `GET /appointments` | `params: { when }` — `"upcoming" \| "past"` | `Paginated<Appointment>` |
| `getCalendar(start?, end?)` | `GET /calendar` | `params: { start, end }` | `CalendarFeed` |
| `getAvailability(params = {})` | `GET /availability` | `{ days?; limit?; event_type? }` | `AvailabilitySlots` |
| `getTasks(start?, end?)` | `GET /tasks` | `params: { start, end }` | `Paginated<Task>` — **unused** |
| `createTask(p)` | `POST /tasks` | `Partial<Task>` | `Task` |
| `updateTask(id, p)` | `PATCH /tasks/{id}` | `Partial<Task>` | `Task` |
| `deleteTask(id)` | `DELETE /tasks/{id}` | — | `any` |
| `getTimeOff()` | `GET /timeoff` | — | `Paginated<TimeOff>` — **unused** |
| `createTimeOff(p)` | `POST /timeoff` | `Partial<TimeOff>` | `TimeOff` |
| `deleteTimeOff(id)` | `DELETE /timeoff/{id}` | — | `any` |
| `googleStatus()` | `GET /integrations/google/status` | — | `GoogleStatus` |
| `googleConnect()` | `POST /integrations/google/connect` | `{}` | `{ auth_url }` |
| `googleSync()` | `POST /integrations/google/sync` | `{}` | `{ ok; imported; last_synced }` |
| `googleDisconnect()` | `POST /integrations/google/disconnect` | `{}` | `{ ok; connected }` |
| `callLead(id)` | `POST /leads/{id}/call` | `{}` | **untyped `any`** — callers read `.started` / `.reason` |
| `markDnc(id, reason = "")` | `POST /leads/{id}/dnc` | `{ reason }` | `any` |
| `deleteLead(id)` | `DELETE /leads/{id}` | — | `any` — **archives (soft delete)** |
| `restoreLead(id)` | `POST /leads/{id}/restore` | `{}` | `any` |
| `getLeadScript(id)` | `GET /leads/{id}/script` | — | `{ script: CallScript; updated_at }` — **unused** |
| `generateLeadScript(id)` | `POST /leads/{id}/script/generate` | `{}` | `{ script; updated_at }` |
| `saveLeadScript(id, script)` | `PATCH /leads/{id}/script` | `{ script }` | `{ script; updated_at }` |
| `sendLeadMessage(id, payload)` | `POST /leads/{id}/message` | `{ channel: "sms"\|"email"; body: string; subject? }` | `Message` |
| `submitLead(payload)` | `POST /leads/intake` | `Record<string, unknown>` | `any` — **public** |
| `manageDetail(token)` | `GET /appointments/manage/{token}` | — | `any` — **public** |
| `manageVerify(token, id)` | `POST /appointments/manage/{token}/verify` | `{ email?; phone? }` | `any` — **public** |
| `manageSlots(token)` | `GET /appointments/manage/{token}/slots` | — | `{ timezone; slots: string[] }` — **public** |
| `manageReschedule(token, payload)` | `POST /appointments/manage/{token}/reschedule` | `Record<string, unknown>` | `any` — **public** |
| `manageCancel(token, id)` | `POST /appointments/manage/{token}/cancel` | `{ email?; phone? }` | `any` — **public** |

**Notes on the client**

1. **Dead code**: `getTasks`, `getTimeOff`, and `getLeadScript` are defined but called from nowhere in `src` — `Calendar.tsx` gets tasks/time-off through the unified `getCalendar` feed, and `LeadDetail.tsx` reads `lead.call_script` off the `getLead` payload. `noUnusedLocals: false` keeps the build quiet.
2. **Untyped returns**: `callLead`, `markDnc`, `deleteLead`, `restoreLead`, `deleteSheet`, `deleteKnowledge`, `addKnowledgeUrl/File`, `testEnd`, `submitLead`, and all five `manage*` functions have no response generic — `LeadDetail.tsx:61-62` reads `data.started` / `data.reason` off `any`, and `ManageAppointment.tsx:45` reads `r.verified` off `any`.
3. **Server error extraction** is done ad-hoc at each call site with a repeated cast: `(error as { response?: { data?: { error?: string } } })?.response?.data?.error` — see `LeadDetail.tsx:712-713`, `Settings.tsx:75`, `Settings.tsx:268-270`, `TestAgent.tsx:116`, `TestAgent.tsx:133`. `Signup.tsx:29-31` uses a different DRF-shaped cast (`Record<string, string[]>`, then `Object.values(detail)[0]?.[0]`).
4. `manageVerify`/`manageCancel` name their payload parameter `id` (an object `{ email?, phone? }`), not a numeric id.
5. `getVoiceSample` is the only endpoint applying `encodeURIComponent` to a path segment.

---

### 4. `src/types.ts` (194 lines) — backend contract mirror

Header comment: *"Mirrors the Django models / serializers (crm/models.py, crm/serializers.py)."* Note the file lives at **`src/types.ts`**, not `src/api/types.ts` — `client.ts:16` imports it as `"../types"`.

```ts
export type UrgencyScore = "hot" | "warm" | "nurture" | "unqualified" | "unknown";
```

**`LeadListItem`** (`:5-26`) — `id: number`, `full_name`, `first_name`, `last_name`, `phone`, `email`, `service_interest`, `service_interest_display`, `status`, `status_display`, `urgency_score: UrgencyScore`, `disposition`, `next_action`, `is_dnc: boolean`, `voice_consent: boolean`, `sms_consent: boolean`, `target_locations`, `call_attempts: number`, `is_archived: boolean`, `created_at`.

**`CallScriptObjection`** (`:28-31`) — `trigger`, `response`.

**`CallScript`** (`:32-38`) — all optional: `opening?: string`, `goals?: string[]`, `questions?: string[]`, `objections?: CallScriptObjection[]`, `talking_points?: string[]`.

**`CallLog`** (`:40-59`) — `id`, `retell_call_id`, `provider`, `call_type`, `status`, `disposition`, `disposition_display`, `summary`, `transcript`, `recording_url`, `has_recording: boolean`, `recording_status`, `direction`, `sentiment`, `duration_seconds: number|null`, `script?: CallScript`, `created_at`, `ended_at: string|null`.

**`Appointment`** (`:61-75`) — `id`, `lead: number`, `lead_name`, `lead_phone`, `event_type`, `event_type_display`, `start_time: string|null`, `timezone`, `status`, `notes`, `meet_link?`, `is_test?: boolean`, `created_at`.

**`Message`** (`:77-86`) — `id`, `channel`, `kind`, `kind_display`, `destination`, `body`, `status`, `created_at`.

**`LeadDetail extends LeadListItem`** (`:88-109`) — adds `message`, `lead_source`, `source_page`, `property_id`, `listing_url`, `property_type`, `budget_min: number|null`, `budget_max: number|null`, `timeline`, `financing_status`, `email_consent: boolean`, `callback_datetime: string|null`, `next_retry_at: string|null`, `timezone`, `call_script: CallScript`, `call_script_updated_at: string|null`, `updated_at`, `calls: CallLog[]`, `appointments: Appointment[]`, `messages: Message[]`.

**`Metrics`** (`:111-123`) — `total_leads`, `hot`, `warm`, `nurture`, `booked`, `contacted`, `calls_today`, `appointments_upcoming`, `conversion_pct`, `by_status: Record<string, number>`, `by_score: Record<string, number>`.

**`Paginated<T>`** (`:125-130`) — `count: number`, `next: string|null`, `previous: string|null`, `results: T[]` (DRF page shape).

**`Task`** (`:134-145`) — `id`, `title`, `notes`, `start: string|null`, `end: string|null`, `all_day: boolean`, `is_done: boolean`, `color`, `created_at`, `updated_at`.

**`TimeOff`** (`:147-154`) — `id`, `reason`, `start`, `end`, `all_day: boolean`, `created_at`.

**`CalendarKind`** (`:156`) — `"appointment" | "task" | "timeoff" | "google"`.

**`CalendarItem`** (`:158-171`) — `kind: CalendarKind`, `id: string` (composite), `ref_id: number` (the real per-kind PK used for mutations), `title`, `subtitle?`, `start: string|null`, `end: string|null`, `all_day: boolean`, `status: string`, `color?`, `lead?: number|null`, `url?`.

**`CalendarFeed`** (`:173-178`) — `start`, `end`, `timezone`, `items: CalendarItem[]`.

**`GoogleStatus`** (`:180-188`) — `configured`, `connected`, `email`, `sync_enabled`, `last_synced: string|null`, `last_error`, `event_count`.

**`AvailabilitySlots`** (`:190-194`) — `timezone`, `event_type`, `slots: string[]` (ISO instants).

Unused-by-the-UI fields worth flagging for the contract: `LeadListItem.disposition`/`call_attempts`, `LeadDetail.property_id`/`listing_url`/`callback_datetime`, `CallLog.duration_seconds`/`status`/`provider`/`retell_call_id`/`ended_at`/`script`, `Appointment.notes`/`is_test`, `Message.destination`, `Metrics.by_score`, `GoogleStatus.sync_enabled`, `SheetSource.header_row`/`default_service_interest`/`last_row`/`has_credentials`, `AdminTenant.sub_status`/`slug`/`created_at`, `UsageSummary.email`/`llm_tokens`/`embedding_tokens`, `OpenAiKeyStatus.embed_model`, `AuditEntry` is fully rendered.

---

### 5. `src/auth/`

#### `AuthContext.tsx` (60 lines)

State shape (`AuthContext.tsx:5-11`):

```ts
interface AuthState {
  user: Me | null;
  ready: boolean; // finished initial token check
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, business: string) => Promise<void>;
  logout: () => void;
}
```

- **Boot check** (`:20-30`): on mount, if `!tokenStore.access` → `setReady(true)` and stop. Otherwise `api.me().then(setUser).catch(() => tokenStore.clear()).finally(() => setReady(true))`. A failed `me()` clears the token but leaves `user` null → `RequireAuth` redirects.
- **`login`** (`:32-36`): `api.login(email, password)` → `tokenStore.set(access, refresh)` → `setUser(await api.me())`. Two round-trips; the token must be persisted first so the request interceptor can attach it to `me()`.
- **`signup`** (`:38-42`): `api.signup(...)` returns `{ access, refresh, tenant }` → `tokenStore.set(res.access, res.refresh)` → `setUser(await api.me())`. The `tenant` from `AuthResult` is discarded; the tenant shown in the UI comes from `me()`.
- **`logout`** (`:44-47`): `tokenStore.clear(); setUser(null);` — **no navigation and no React Query cache reset**, so the previous tenant's cached data stays in memory until the render swap (`RequireAuth` immediately redirects to `/login` on the next render since `user` is null).
- **Persistence**: `localStorage` only, via `tokenStore` (`client.ts:26-38`). Nothing is kept in `sessionStorage` or cookies.
- **`useAuth()`** (`:56-60`) throws `"useAuth must be used within AuthProvider"` outside the provider.

The context value object `{ user, ready, login, signup, logout }` is **not memoized** (`:50`), so every `AuthProvider` render produces a new identity for all consumers.

#### `RequireAuth.tsx` (22 lines)

```ts
if (!ready) return <div className="flex h-screen items-center justify-center"><Spinner /></div>;
if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname }} />;
return <>{children}</>;
```

Redirect behavior: `replace` (no back-button trap), and it stashes the attempted path in router state as `{ from: loc.pathname }`. **`Login.tsx` never reads `state.from`** — it unconditionally `nav("/")` after login (`Login.tsx:21`), so the deep-link-return is captured but not honored.

---

### 6. Pages

#### `Overview.tsx` (197 lines) — `/`

**What it does**: the landing dashboard — eight KPI tiles, a recent-leads list, and a pipeline bar chart.

**Queries** (both **poll on a 30 s `refetchInterval`**, `Overview.tsx:36-45`):
- `["metrics"]` → `api.getMetrics`
- `["leads", { page: 1 }]` → `api.getLeads({ page: 1 })` — key is a prefix-match for `["leads"]`, so archive/call mutations elsewhere invalidate it.

**Local state**: none. `STATUS_LABELS` (`:22-33`) maps raw status keys (`new`, `calling`, `contacted`, `booked`, `transferred`, `callback`, `no_answer`, `nurture`, `closed`, `dnc`) to display labels.

**States**: `metrics.isLoading` → 8 `KpiCardSkeleton`s in two 4-up grids (`:47-61`); `metrics.isError` → `ErrorState` with hint `"Is the backend running on :8000?"` and `onRetry={metrics.refetch}` (`:62-69`). The recent-leads panel has its own loading branch (6 inline `.skeleton` rows, `:129-140`) and `EmptyState` "No leads yet" (`:141-144`). Note `m = metrics.data!` (`:71`) — non-null assertion after the isLoading/isError guards.

**KPI row 1** (`:78-102`): Total leads (`m.total_leads`), Hot leads (`m.hot`, `text-danger`, Flame), Booked (`m.booked`, `text-success`), Conversion (`` `${m.conversion_pct}%` ``, `text-accent`, `hint="booked ÷ total"`).
**KPI row 2** (`:103-118`): Warm (`m.warm`, `text-warning`), Calls today (`m.calls_today`), Upcoming appts (`m.appointments_upcoming`), Contacted (`m.contacted`).

**Recent leads** (`:122-168`): `recent.data.results.slice(0, 6)`, each a `<Link to={/leads/${l.id}}>` showing `full_name`, then `service_interest_display · phone · timeAgo(created_at)`, with `ScoreBadge` + `StatusBadge`. Header has a "View all" link to `/leads`.

**Pipeline by status** (`:171-193`): `Object.entries(m.by_status).filter(([, v]) => v > 0)`, bars width-scaled by `(v / maxStatus) * 100` where `maxStatus = Math.max(1, ...values)` (`:73`) — i.e. bars are **relative to the largest bucket**, not to total. Empty → `"No data yet."`.

#### `Leads.tsx` (219 lines) — `/leads`

**What it does**: the searchable/filterable lead table with pagination and per-row archive.

**Local state**: `filters: LeadFilters` initialized `{ page: 1 }` (`:44`).

**Query**: `["leads", filters]` → `api.getLeads(filters)` with **`placeholderData: keepPreviousData`** (`:48-52`) so the table doesn't blank out while paging/filtering.

**Mutation**: `deleteMut` → `api.deleteLead(id)`; on success toasts `"Lead archived."` and invalidates `["leads"]` + `["metrics"]` (`:54-62`).

**Filters** (`:73-95`): a search input bound to `filters.search`, plus three `<Select>`s. `set()` (`:64-65`) merges the patch **and resets `page: 1`**. Search is **not debounced** — every keystroke changes the query key and issues a `GET /leads`. Options: `STATUS_OPTIONS` (All statuses/new/contacted/booked/callback/nurture/dnc, `:15-23`), `SERVICE_OPTIONS` (All interests/buying/selling/rental/investor/mortgage/foreclosure/general, `:25-34`), `SCORE_OPTIONS` (All scores/hot/warm/nurture, `:36-41`). A `{data?.count ?? 0} leads` counter sits at `ml-auto`.

**Table** (`:108-168`): columns Lead / Interest / Score / Status / Created / (actions). The Lead cell is a `<Link>` with an `initials()` avatar chip, `full_name || "(no name)"`, an inline `DNC` badge when `l.is_dnc`, and the phone underneath. Created uses `timeAgo`. The action cell is a trash `btn-ghost` with `aria-label={`Archive ${l.full_name || l.phone}`}` gated behind `window.confirm("Archive …? They'll leave the active list and all automated workflows, but their history is kept and they can be restored.")` (`:151-159`).

**States**: `TableSkeleton rows={8}` / `ErrorState "Couldn't load leads"` with `onRetry={refetch}` / `EmptyState "No leads match"` hinting at `/apply`.

**Pagination** (`:172-192`): rendered only when `data.count > pageSize`; **`pageSize = 25` is hard-coded** (`:67`) and must match the backend page size for `totalPages = Math.max(1, Math.ceil(data.count / pageSize))` to be right. Prev/Next are disabled off `data.previous` / `data.next` and step `filters.page`.

`Select` (`:197-219`) is a local component — `{ value?: string; onChange: (v: string) => void; options: string[][] }`.

#### `LeadDetail.tsx` (995 lines) — `/leads/:id`

The largest screen; a single default export plus 12 local components.

**`LeadDetail`** (`:40-329`)
- **Query**: `["lead", id]` → `api.getLead(id!)`, `enabled: !!id` (`:46-50`).
- **`refresh()`** (`:52-56`): invalidates `["lead", id]`, `["leads"]`, `["metrics"]` — the shared post-mutation refetch.
- **Mutations**:
  - `callMut` (`:58-66`) → `api.callLead(Number(id))`. On success it branches on the response: `data.started` → `toast.success("Call started.")`, else `toast.info(`Skipped: ${data.reason}`)`; then `refresh()`. On error: `"Call failed — backend/Retell not configured."`
  - `dncMut` (`:68-75`) → `api.markDnc(Number(id))` (no reason passed) → `"Marked do-not-contact."`
  - `deleteMut` (`:77-87`) → `api.deleteLead` → toast `"Lead archived."`, `qc.removeQueries({ queryKey: ["lead", id] })`, invalidate `["leads"]`/`["metrics"]`, then `navigate("/leads")`.
  - `restoreMut` (`:89-96`) → `api.restoreLead` → `"Lead restored."` + `refresh()`.
- **States**: `isLoading` → `<Spinner />`; `isError || !lead` → `ErrorState title="Lead not found"` hint `"We couldn't load this lead. It may have been removed."` with `onRetry={() => refetch()}`.
- **Header** (`:116-233`): avatar tile, `full_name || "(no name)"`, `ScoreBadge`, `StatusBadge`, a `Do not contact` badge when `is_dnc`, and an `Auto-retry {next_retry_at}` chip when set. Below: `service_interest_display · phone · email`, then three `Consent` chips for `voice_consent` / `sms_consent` / `email_consent`.
- **Actions**: **Call now** (disabled while pending **or** `lead.is_dnc`), **Mark DNC** (disabled while pending or already DNC), and **Archive**/**Restore** — Archive is behind the same `window.confirm` copy as the Leads table (`:209-216`).
- **Layout** (`:235-326`): 3-col grid. Left = `Panel "Qualification"` (`target_locations`, `property_type`, `budgetRange(budget_min, budget_max)`, `timeline`, `financing_status`, `next_action`) and `Panel "Source"` (`lead_source`, `source_page`, conditional `message`). Right (2 cols) = `ScriptPanel`, `Panel "Call history"` (count = `lead.calls.length`, empty → "No calls yet"), `Panel "Appointments"` (each row shows `event_type_display`, an optional Google Meet link, and `formatInTz(a.start_time, a.timezone)`), and `MessagesPanel`.

**`scriptHasContent(s)`** (`:333-342`) — true if any of `opening?.trim()`, `goals?.length`, `questions?.length`, `objections?.length`, `talking_points?.length`.

**`ScriptPanel`** (`:344-442`) — props `{ leadId, script, updatedAt, refresh }`. Local state `editing: boolean`. `generateMut` → `api.generateLeadScript(leadId)` → toast `"Call script generated."` + `refresh()`. Header shows `updated {timeAgo(updatedAt)}`; Edit + Regenerate buttons only when `hasContent`. Body: generating-with-no-content → `<SkeletonText lines={5} />`; no content → `EmptyState` with a **Generate call script** action; else `<ScriptView />`. Renders `ScriptEditModal` as a sibling.

**`ScriptView`** (`:444-517`) — renders Opening (accent-bordered blockquote), Goals (check bullets), Questions (numbered accent circles), Objections (trigger with warning triangle + response), Talking points (chips).

**`splitLines`** (`:519-523`) — split on `\n`, trim, drop empties. **`parseObjections(raw)`** (`:525-536`) — per line, split on the first `"=>"`; no separator → `{ trigger: line, response: "" }`; then filter to lines with a truthy trigger.

**`ScriptEditModal`** (`:538-680`) — props `{ open, onClose, leadId, script, refresh }`. Local state: `opening`, `goals`, `questions`, `talkingPoints`, `objections` (all textareas holding newline-joined text; objections serialized as `` `${o.trigger} => ${o.response}` ``), plus `seededFor: boolean`. **Re-seeding happens during render**, not in an effect (`:561-570`): `if (open && !seededFor) { …setState…; setSeededFor(true); }` and `if (!open && seededFor) setSeededFor(false);` — the React "adjust state on prop change" pattern. `saveMut` rebuilds a `CallScript` via `splitLines`/`parseObjections` → `api.saveLeadScript` → toast + `refresh()` + `onClose()`. Uses the shared `Modal` with `wide` and a Cancel/Save footer.

**`MessagesPanel`** (`:684-806`) — props `{ lead: { id, messages, sms_consent, email_consent }, refresh }`. Local state `channel: "sms" | "email"` (default `"sms"`), `body`, `subject`. `consentOk = channel === "sms" ? lead.sms_consent : lead.email_consent` (`:696`). `sendMut` posts `{ channel, body: body.trim(), ...(channel === "email" && subject.trim() ? { subject } : {}) }`; success clears body+subject and refreshes; error surfaces the server's `response.data.error` or `"Could not send message."`. `canSend = consentOk && !!body.trim() && !sendMut.isPending` (`:718`). When consent is missing the subject/body inputs are `disabled` and a hint reads `"{SMS|Email} consent is required before you can message this lead."`

**`ChannelTab`** (`:808-831`) — `{ active, onClick, icon, label }`; segmented pill styling.

**`MessageItem`** (`:833-854`) — `{ message: Message }`; icon switches Mail/MessageSquare on `message.channel`; status badge is danger when `message.status === "failed"`, else success; `timeAgo(created_at)`.

**`CallItem`** (`:858-907`) — `{ call: CallLog }`; local `open` for the transcript toggle. `stillProcessing = !call.has_recording && call.recording_status === "pending"` (`:862`) — the comment explains only the explicit backend status is trusted, so pre-feature calls show nothing. Recording rendering is a 3-way: `has_recording` → `<RecordingPlayer />`; `stillProcessing` → spinner + "Recording processing…"; `recording_url` → an external link. Transcript is a collapsible `<pre>` capped at `max-h-60`.

**`RecordingPlayer`** (`:911-948`) — `{ callId: number }`; state `src: string|null`, `loading`. Because the recording route is JWT-authenticated, a bare `<audio src>` can't fetch it: `load()` pulls `api.getCallRecording(callId)` as a `Blob` and sets `URL.createObjectURL(blob)`. A `useEffect` keyed on `src` returns a cleanup that calls `URL.revokeObjectURL(src)` to avoid leaking across a long call list (`:916-921`). Once loaded it renders `<audio controls autoPlay src={src} />`. Failure → `toast.error("Couldn't load the recording")`.

**`Panel`** (`:952-977`) — `{ title, icon?, count?, children }`; card with a bordered header and an optional count pill. **`Field`** (`:979-986`) — `{ label, value? }`; label/value row falling back to `"—"`. **`Consent`** (`:988-995`) — `{ ok, label }`; check/X chip.

#### `Appointments.tsx` (153 lines) — `/appointments`

**What it does**: bookings in either a list (upcoming/past) or a month grid.

**Local state**: `view: "list" | "calendar"` (default `"list"`), `tab: "upcoming" | "past"` (default `"upcoming"`).

**Queries** (`:23-32`) — mutually exclusive via `enabled`:
- `["appointments", tab]` → `api.getAppointments(tab)`, `enabled: view === "list"`
- `["appointments", "all"]` → `api.getAppointments()` (no `when`), `enabled: view === "calendar"`

**Interactions**: the List/Calendar segmented toggle (`:38-58`) and the upcoming/past toggle, which is only rendered in list view (`:61-75`). Calendar view delegates to `<MonthCalendar appointments={(all.data?.results as Appointment[]) ?? []} />`.

**States**: `TableSkeleton` while loading (both views); `ErrorState "Couldn't load appointments"` hint `"There was a problem fetching your appointments."` with `onRetry`; `EmptyState` titled `` `No ${tab} appointments` `` hinting *"Appointments booked by the AI agent (native calendar) appear here."*

**Table** (`:105-150`): columns **When (ET)** (`formatInTz(a.start_time, a.timezone)`), Type (`event_type_display`), Lead (link to `/leads/{a.lead}` labeled `lead_name || lead_phone`), Status (`<StatusBadge status={a.status} />` with **no `label`** — so the raw status string renders), and Meet (a `Video` icon link when `meet_link` is set).

#### `Calendar.tsx` (739 lines) — `/calendar`

**What it does**: the unified month board — appointments + tasks + day-offs + imported Google events, with a selected-day detail rail, open booking slots, an undated backlog, and a Google connection card.

**Module helpers**: `DEFAULT_TZ = "America/New_York"` (`:25`), `pad`, `isoDate(d)` (`:29`, local-date → `YYYY-MM-DD`), `addDaysStr(dateStr, n)` (`:30-34`, UTC-safe day math on date strings).

**Local state** (`:39-47`): `params/setParams` from `useSearchParams`; `cursor: { y, m }` seeded from `new Date()`; `selectedKey` seeded to `todayKey` (`new Date().toLocaleDateString("en-CA", { timeZone: DEFAULT_TZ })`); `taskModal: { task: Task|null; date?: string; startIso?: string } | null`; `offModalDate: string | null`.

**Derived**: `range` (`:50-54`) = `isoDate(new Date(cursor.y, cursor.m, -7))` → `isoDate(new Date(cursor.y, cursor.m + 1, 7))` — the visible month ± a week of overflow. `tz = feed.data?.timezone || DEFAULT_TZ` (`:66`).

**Queries** (`:56-64`):
- `["calendar", range.start, range.end]` → `api.getCalendar(range.start, range.end)` — refetches on every month shift.
- `["google-status"]` → `api.googleStatus`
- `["availability", "calendar"]` → `api.getAvailability({ days: 21, limit: 60 })`

**`itemsByDay`** (`:69-83`): buckets each feed item into **every** day it covers via `coveredDayKeys(it, tz)` (multi-day day-offs span cells), then sorts each bucket: all-day first, then by `start`, then by a kind rank `{ timeoff: 0, google: 1, appointment: 2, task: 3 }`.

**`undatedTasks`** (`:85-88`): feed items where `kind === "task" && !it.start` → the Backlog panel. **`selectedItems`** (`:90`) = the selected day's items filtered to those with a `start`. **`openSlots`** (`:91`) = availability slots whose `dayKey(s, tz)` equals `selectedKey`.

**OAuth callback effect** (`:94-106`): reads `?google=`; `"connected"` → success toast *"Google Calendar connected — your events were imported."*, anything else → error toast; either way invalidates `["google-status"]` + `["calendar"]`, then `params.delete("google")` and `setParams(params, { replace: true })` to scrub the URL. (Deps include `toast`, whose provider value is re-created each render — harmless here only because the effect early-returns once the param is gone.)

**Mutations** (`:118-141`): `delTask` → `api.deleteTask(id)`; `toggleTask` → `api.updateTask(it.ref_id, { is_done: it.status !== "done" })`; `delOff` → `api.deleteTimeOff(id)`. All three call `refreshAll()` (`:113-116` — invalidates `["calendar"]` + `["availability"]`) and toast.

**Interactions**: header **Task** button opens `TaskModal` for the selected day; **Day off** opens `TimeOffModal`. Month arrows call `shift(delta)` (`:108-111`, with wrap-around year math). Clicking a day cell sets `selectedKey`. In the day rail, `RowActions` gives per-kind affordances. **Clicking an open slot opens the task modal pre-filled at that time** (`:257`, `startIso: s`) — the slot chips create *tasks*, not bookings. Only the first 12 slots render (`.slice(0, 12)`).

**States**: `feed.isLoading` → card + `Spinner`; `feed.isError` → `ErrorState "Couldn't load the calendar."`; empty day → *"Nothing scheduled."*; no slots → *"No open slots (closed, fully booked, or a day off)."*

**Local components/helpers**:
- `prettyDay(key)` (`:324-331`) — parses `key + "T12:00:00"` (noon, to dodge DST/tz edges) → `"Monday, Jun 3"`.
- `dotFor(kind)` (`:333-339`) — appointment→`bg-accent`, task→`bg-warning`, timeoff→`bg-danger`, google→`bg-info`, else `bg-faint`.
- `timeLabel(it, tz)` (`:341-346`) — `"9:00 AM – 10:00 AM"` or just the start.
- `taskFromItem(it)` (`:348-361`) — rehydrates a `Task` from a `CalendarItem` (`id: it.ref_id`, `notes: it.subtitle ?? ""`, `is_done: it.status === "done"`, with empty `created_at`/`updated_at`).
- `RowActions` (`:363-410`) — `{ item, onEdit, onToggle, onDelete }`. `appointment` → a "View lead" link when `item.lead`; `google` → an "Open ↗" external link when `item.url`; `task` → toggle-done + edit + delete; `timeoff` → delete only.
- `GoogleCard` (`:414-513`) — `{ status: GoogleStatus|undefined, loading, onChanged, toast }`, local `busy`. Not configured → *"Not configured yet. Paste your Google OAuth credentials in Settings → Google Calendar."* Connected → email, `event_count`, `last_synced`, `last_error` (danger line), plus **Sync now** (`api.googleSync()` → toast `Imported N Google event(s).`) and **Disconnect** (`api.googleDisconnect()` → info toast). Not connected → **Connect Google account** → `api.googleConnect()` then `window.location.assign(auth_url)` (full-page OAuth handoff). Note `disconnect` has no `catch` — only `finally`.
- `TaskModal` (`:517-628`) — `{ initial, defaultDate, defaultStartIso, tz, onClose, onSaved }`. State: `title`, `notes`, `allDay`, `date`, `startTime`, `endTime`, `isDone`, `err`, `busy`. `localDate`/`localTime` convert ISO → tz-local `YYYY-MM-DD` / `HH:mm` (`en-GB` for 24h). **Validation**: title required. Payload construction (`:555-566`): no `date` → `start`/`end` null (backlog); `allDay` → `T00:00:00`/`T23:59:59`; else `T${startTime || "09:00"}:00` and an optional end. Calls `api.updateTask(initial.id, payload)` when editing, else `api.createTask(payload)`; errors set `"Could not save the task."`. Hint when undated: *"Tip: leave the date empty to keep this as an undated backlog task."* The `Done` checkbox only shows when editing.
- `TimeOffModal` (`:632-723`) — `{ defaultDate, onClose, onSaved }`. State: `reason`, `startDate`, `endDate`, `allDay` (default `true`), `startTime` (`"09:00"`), `endTime` (`"17:00"`), `err`, `busy`. **Validation**: both dates required; `endDate < startDate` → *"End date can't be before the start date."* All-day builds an **exclusive** end: `` `${addDaysStr(endDate, 1)}T00:00:00` `` (`:663`) to cover the whole final day. Submits `api.createTimeOff({ reason: reason.trim() || "Day off", start, end, all_day: allDay })`. Copy: *"Blocks new bookings during this window — the AI agent won't schedule appointments over it."*
- `ModalShell` (`:725-739`) — a local backdrop/panel wrapper (`.modal-backdrop` / `.modal-panel max-w-md`) with click-outside close and a stopPropagation panel. Distinct from `components/Modal.tsx`; it has **no Escape handler**.

#### `TestAgent.tsx` (272 lines) — `/test-agent`

**What it does**: a sandbox chat with the tenant's agent — typed or hands-free voice-to-voice — with no real phone call and test-tagged data.

**Local state** (`:44-56`): `sessionId: string|null`, `turns: Turn[]` (`{ role: "user"|"agent"; text }`), `name`, `service` (default `"buying"`), `phone`, `email`, `draft`, `busy`, `voiceOn`, `listening`; refs `recRef` (recognizer) and `voiceOnRef`. `voiceSupported = !!getRecognizer() && "speechSynthesis" in window` (`:56`).

**Web Speech integration**: `getRecognizer()` (`:36-40`) probes `window.SpeechRecognition || window.webkitSpeechRecognition` behind a hand-rolled `SpeechRecognition` type (`:26-35`) since TS libs don't ship it. Two effects: one keeps `voiceOnRef.current` in sync so async callbacks read the latest value (`:59`), one warms Chrome's async voice list on `voiceschanged` (`:62-68`). `speak(text, onDone)` (`:70-86`) cancels any stuck utterance, picks the first `en*` voice, `rate = 1`, wires `onend`/`onerror` → `onDone`, and nudges `synth.resume()` after 120 ms for Chrome's paused-start bug. `listen()` (`:88-100`) configures `lang: "en-US"`, `interimResults: false`, `continuous: false` and sends `e.results[0][0].transcript` on result. `afterAgentSpoke` (`:106`) re-arms `listen()` when voice is on — the hands-free loop.

**API calls**: `start()` (`:108-121`) → `api.testStart({ name, service_interest: service, phone, email })` → stores `session_id`, seeds `turns` with the greeting, and speaks it. `send(text)` (`:123-138`) → optimistically appends the user turn and clears `draft`, then `api.testTurn(sessionId, text)` appends the reply and speaks it. `end()` (`:140-147`) → `api.testEnd(sessionId)`, cancels speech synthesis, clears session/turns, stops listening, info-toasts `"Session ended"`.

**Error convention**: `send` failures are pushed **into the transcript** as an agent turn prefixed with the sentinel `__error__` (`:134`), which the renderer strips and styles as a danger bubble with an alert icon (`:207-233`). `start` failures use a toast instead.

**Setup form** (`:169-202`): caller name, `SERVICES` select (buying/selling/rental/investor/mortgage/insurance/foreclosure/career/general, `:13-23`), optional phone/email, and a voice-to-voice checkbox (`disabled={!voiceSupported}`, appending *"— needs Chrome"*). Copy warns a test lead/booking may be created tagged `test` with no real texts/emails.

**Chat UI**: user turns right-aligned accent bubbles, agent turns left with a Bot avatar; `busy` shows `<Spinner label="agent is thinking…" />`. The composer has a Speak/Listening mic toggle (only when `voiceOn && voiceSupported`, pulsing + ring while listening), an input that sends on `Enter` (`:261`), and a Send button disabled on `busy || !draft.trim()`.

#### `Settings.tsx` (757 lines) — `/settings`

**What it does**: per-tenant configuration. The default export (`:26-36`) is just a `max-w-3xl` stack of five cards, in order: `AgentCard`, `KnowledgeCard`, `GoogleCalendarCard`, `GoogleSheetsCard`, `TelephonyCard`. Each card owns its own query/mutations, so the page has no shared state.

**`KnowledgeCard`** (`:39-139`) — query `["knowledge"]` → `api.getKnowledge`. Local: `url`, `fileRef`. Mutations: `addUrl` (`api.addKnowledgeUrl`, clears input + `"Source added"`), `addFile` (`api.addKnowledgeFile`, `"File uploaded"`), `del` (`"Source removed"`), `rebuild`. **`rebuild` writes the response straight into the cache** rather than refetching (`:64-73`): `qc.setQueryData(["knowledge"], { sources, chunk_count, last_ingested })` then toasts `` `Built ${data.created} chunks` ``; its `onError` surfaces `response.data.error` or `"Rebuild failed"`. The hidden file input accepts `.pdf,.docx,.md,.txt` and resets `e.target.value = ""` after picking so the same file can be re-selected (`:106-107`). Shows a `{chunk_count} chunks indexed` chip and per-source `kind · status · N chunks`. Loading → `<Card><Spinner /></Card>`.

**`GoogleCalendarCard`** (`:142-231`) — query `["google-settings"]` → `api.getGoogleSettings`. Local `clientId`, `clientSecret`. The mutation only sends non-empty trimmed fields — the comment at `:153` notes *"Secret is write-only: only send it when the user typed a new one."* Displays a `StatusDot` for `configured` (+ `· secret missing` when `configured && !has_secret`), a connect dot for `connected` / `connected_email`, and a select-all `<code>` block with `redirect_uri` for pasting into Google Cloud Console. Secret input is `type="password"` with placeholder `"••• write-only"` and hint *"Stored encrypted; never shown again."*

**`GoogleSheetsCard`** (`:234-420`) — query `["sheets"]` → `api.getSheets`. Local: `name`, `spreadsheetId`, `worksheet` (default `"Sheet1"`), `saJson`, `autoCall` (default `true`), `voiceConsent` (default `true`). `add` mutation posts the trimmed form (worksheet falls back to `"Sheet1"`), writes `qc.setQueryData(["sheets"], { sources: res.sources })` on success, resets the whole form, toasts `"Sheet connected"` and **surfaces `res.hint` as a second info toast** (`:265`); errors read `response.data.error`. `sync` also writes `setQueryData` from the response and toasts `` `Imported ${res.created} leads, called ${res.called}` ``; error hints at sharing with the service account. `del` invalidates instead, behind `window.confirm("Remove this sheet source? Existing leads are kept.")`. **Per-row pending detection** uses `sync.isPending && sync.variables === s.id` (`:308`) so only the clicked row spins. `canSubmit = !!spreadsheetId.trim() && !!saJson.trim() && !add.isPending` (`:297`). Subtitle: *"New rows become leads automatically (checked every ~5 minutes); auto-call dials them."*

**`truncateMiddle(s, max = 24)`** (`:423-426`) — `"1AbCdEf…XyZ9"` style elision for spreadsheet IDs.

**`Toggle`** (`:429-456`) — `{ checked, onChange, label }`; an accessible `role="checkbox"` + `aria-checked` button styled as a check tile (same look as the public form's consent rows).

**`AgentCard`** (`:459-522`) — queries `["agent-settings"]` → `api.getAgentSettings` and `["voices"]` → `api.getVoices`. Local `form: AgentSettings | null`, hydrated by `useEffect(() => { if (data) setForm(data) }, [data])` (`:466-468`) — this card is the one **fully controlled local-draft form**; `upd(p)` merges patches. Provider-aware field selection (`:483-486`): `provider = voices?.active_provider ?? "twilio"`; `voiceList` and the written field (`telnyx_tts_voice` vs `tts_voice`) and `selectedVoice` all switch on it. Fields: Agent name, Business name, Voice (`VoicePicker`), Welcome greeting (hint: *"Spoken first. Use {name} to insert the caller's name."*), Agent prompt (mono textarea, `min-h-[220px]`). Save posts the **whole** `form` via `api.saveAgentSettings`, then `setForm(saved)` + invalidate + toast.

**`VoicePicker`** (`:526-575`) — `{ provider, voices, value, onChange }`; local `open`. A custom listbox: a trigger button showing `selected?.label ?? value ?? "Select a voice…"`, a fixed-inset click-outside backdrop (`z-10`) under the `z-20` list, one row per voice (selected row rendered `font-medium text-accent`) plus a per-row `VoicePreviewButton`. Empty → *"No curated voices for this provider yet."*

**`VoicePreviewButton`** (`:579-612`) — `{ provider, voiceId }`; state `"idle" | "loading" | "missing"`, `audioRef`. `play(e)` calls `e.stopPropagation()` (so previewing doesn't select the row), fetches `api.getVoiceSample(provider, voiceId)` as a Blob, plays it from an object URL, and revokes on `audio.onended`. A failure latches `"missing"`, which permanently disables the button with title *"Preview not generated yet"*. Same authenticated-blob pattern as `RecordingPlayer` (noted in the comment at `:577-578`).

**`TelephonyCard`** (`:615-711`) — query `["telephony"]` → `api.getTelephony(false)`; local `input: TelephonyInput` ({} initially). `mut` → `api.saveTelephony(input)` → clears `input`, **`refetch()`** (not invalidate) and toasts `"Telephony saved"`. Renders a provider summary: an `Active: {providerLabel[data.provider]}` badge (map: twilio→Twilio, telnyx→Telnyx, retell→Retell, falling back to the raw string), a Twilio line with `StatusDot(configured, valid)` plus `from {from_number} · SID {account_sid_masked}` and `· credentials valid` / `· credentials invalid` from the tri-state `valid`, a Telnyx line off `telnyx_configured`/`telnyx_from_number`, and — when `!data.public_base_configured` — a warning chip *"VOICE_PUBLIC_BASE not set — calls can't connect"*. Four inputs (Account SID, Auth token as `password`, From number, Transfer number) and a save row labeled **"Save & validate"**.

**Shared helpers**: `Card` (`:714-731`) `{ title, subtitle?, icon?, children }`; `Labeled` (`:733-741`) `{ label, hint?, children }`; `SaveRow` (`:743-752`) `{ pending, onSave, label = "Save changes" }`; `StatusDot` (`:754-757`) `{ ok, valid }` → `bg-faint` when `!ok`, `bg-danger` when `valid === false`, else `bg-success`.

#### `Admin.tsx` (187 lines) — `/admin` (staff only)

Guard at `:14-15` (see Routing). Three cards.

**`OpenAiKeyCard`** (`:25-62`) — query `["admin-openai"]` → `api.adminGetOpenAiKey`; local `key`; mutation `api.adminSetOpenAiKey(key)` (model omitted) → clears the input, invalidates, toasts `"OpenAI key saved"`. Status line: `Configured · model {model}` + `· updated {date}`, or `"Not configured"`. Input is `type="password"` placeholder `sk-…`; the button reads **Rotate key** when already configured, **Set key** otherwise. Loading → `<Skeleton className="h-5 w-64" />`; error → `ErrorState`. Subtitle: *"Global key used for all tenants' agents & embeddings. Never displayed."*

**`TenantsCard`** (`:64-145`) — query `["admin-tenants"]` → `api.adminTenants`. `suspend` mutation toasts on the **returned** status (`r.status === "suspended" ? "Tenant suspended" : "Tenant reactivated"`) — the endpoint toggles. Table columns: Tenant (`name` + `owner_email`), Plan (`t.plan ?? "—"`), Status badge (danger when `suspended`), **Calls / min** (`{usage.calls} / {usage.call_minutes}` plus `of {limits.call_minutes}` when non-null), SMS, Leads, KB (`kb_chunks`), Twilio (check icon or faint dot with aria-labels), and a Suspend/Activate button. Title is `` `Tenants (${data.length})` ``. States: `TableSkeleton rows={5}` / `ErrorState` / `EmptyState "No tenants yet"`.

**`AuditCard`** (`:147-177`) — query `["admin-audit"]` → `api.adminAudit`; renders `data.slice(0, 40)` as `action` (mono accent) + `actor ?? "system"` + optional `· tenant`, `· target_type#target_id`, `· ip`, right-aligned `created_at`. States: `TableSkeleton rows={6}` / `ErrorState` / `EmptyState "No activity yet"`.

Local `Card` (`:179-187`) — `{ title, subtitle?, children }` (distinct from `Settings.tsx`'s `Card`, which also takes `icon`).

#### `PublicLeadForm.tsx` (221 lines) — `/apply` (public)

**What it does**: a standalone branded intake form → `POST /api/leads/intake`.

**Local state**: one `form` object seeded from `initial` (`:19-29`): `first_name: ""`, `last_name: ""`, `phone: ""`, `email: ""`, `service_interest: "buying"`, `message: ""`, `voice_consent: true`, `sms_consent: true`, `call_now: true`. `upd(patch)` merges.

**Mutation**: `api.submitLead({ ...form, lead_source: "website_form" })` (`:34`) — `lead_source` is injected client-side. Note `call_now` is submitted but has **no UI control**; it is always `true`.

**Success screen** (`:39-57`): replaces the form with a check tile, *"Thank you!"*, and copy that conditionally appends *"— you may get a call within minutes."* when `form.call_now && form.voice_consent`. A **Submit another** button calls `mut.reset()`.

**Form** (`:66-169`): first name (`required`), last name, **Phone \*** (`required`, placeholder `(718) 206-1340`), email (`type="email"`), a `SERVICES` select (`:7-17` — same nine values as TestAgent), a message textarea, and two `Consent` toggles. Validation is browser-native (`required` attrs) — there is no JS validation. `mut.isError` → *"Something went wrong. Check the phone number and try again."* Submit button shows a spinner + "Submitting…" while `mut.isPending`.

`Shell` (`:174-192`) — branded wrapper: Mic gradient tile, *"Jahid Khan"*, *"Licensed Real Estate Salesperson · Coldwell Banker American Homes"*, footer *"Serving Queens, Long Island & the greater New York area."* `Consent` (`:194-221`) — `{ checked, onChange, label }`, identical pattern to `Settings.tsx`'s `Toggle`.

This page uses `useMutation` without needing `QueryClientProvider`-backed queries, and is rendered outside `RequireAuth` — but the axios request interceptor still attaches a Bearer token if one happens to be in `localStorage`.

#### `ManageAppointment.tsx` (190 lines) — `/manage/:token` (public)

**What it does**: token-gated self-serve reschedule/cancel for a booked appointment.

**Local `Detail` interface** (`:8-16`) — declared in-file, *not* in `types.ts`: `event_type_display`, `start_time: string|null`, `timezone`, `status`, `first_name`, `email_masked`, `phone_masked`.

**Local state**: `detail: Detail|null`, `loading` (true), `verified` (false), `email`, `phone`, `slots: string[]`, `msg: string|null`, `busy`.

**Effect** (`:29-35`): on mount / `token` change, `api.manageDetail(token).then(setDetail).catch(() => setDetail(null)).finally(() => setLoading(false))`.

**`id()`** (`:37`) — `{ email: email || undefined, phone: phone || undefined }`, reused by verify/reschedule/cancel.

**Flow**:
1. **Verify** (`:39-55`) — `api.manageVerify(token, id())`; on `r.verified` sets `verified` and immediately loads `api.manageSlots(token)` into `slots`; otherwise `msg = "That didn't match our records. Try the email or phone on the booking."` The gate prompt shows the masked identifiers: *"Confirm it's you — enter the email ({email_masked}) or phone ({phone_masked}) on the booking."*
2. **Reschedule** (`:57-72`) — clicking a slot calls `api.manageReschedule(token, { ...id(), start_time: slot })`, then **re-fetches `manageDetail`** to show the new time and sets a success `msg`. On failure it sets *"That slot just got taken — please pick another."* and **re-loads the slot list** so the user retries against fresh availability.
3. **Cancel** (`:74-84`) — `confirm("Cancel this appointment?")`, then `api.manageCancel(token, id())` and an **optimistic local patch**: `setDetail((d) => (d ? { ...d, status: "cancelled" } : d))` with `msg = "Your appointment has been cancelled."`

**States**: loading spinner; `!detail` → *"Appointment not found."*; `detail.status === "cancelled"` → the whole verify/reschedule block is hidden (`:121`); verified with no slots → *"No open slots right now."* Slot buttons render `formatInTz(s, detail.timezone)`.

Both `verify` and `cancel` use `try/finally` with **no `catch`** — a network failure leaves no user-visible message (only `busy` resets). `Row` (`:183-190`) is a local label/value row.

#### `Login.tsx` (108 lines) — `/login` (public)

Local state `email`, `password`, `err`, `busy`. `submit` (`:15-27`) → `await login(email, password)` then `nav("/")`; any throw → `"Invalid email or password."` (the server message is discarded). Link to `/signup`. Exports two components reused by Signup:
- **`AuthShell`** (`:56-83`) — `{ title, subtitle, children }`; centered card with the Mic gradient tile, *"AI Calling Platform"*, tagline *"Voice agents that qualify & book — on autopilot."*
- **`Field`** (`:85-108`) — `{ label, type = "text", value, onChange: (v: string) => void }`; always `required`.

#### `Signup.tsx` (67 lines) — `/signup` (public)

Local state `business`, `email`, `password`, `err`, `busy`. **Client-side validation** at `:20-23`: `if (password.length < 8) { setErr("Password must be at least 8 characters."); return; }` (before `setBusy`). On success `nav("/")`. Error extraction (`:29-31`) pulls the first DRF field error: `const detail = (e as { response?: { data?: Record<string, string[]> } })?.response?.data; const first = detail && Object.values(detail)[0]?.[0];` → falls back to `"Could not create the account."` Fields: Business name, Work email, Password (+ hint "At least 8 characters."). Link back to `/login`.

---

### 7. Shared components (`src/components/`)

| Component | Props | Behavior | Used by |
|---|---|---|---|
| **`Layout`** (42) | none | Flex shell: `<Sidebar />` + mobile drawer + `<TopBar onMenu>` + `<main>` wrapping `<Outlet />` in `mx-auto max-w-7xl p-4 sm:p-6`. Local `navOpen`. The drawer (`lg:hidden`, `z-50`) has a blurred backdrop that closes on click, `w-72 max-w-[80vw]`, a close button, and passes `onNavigate={() => setNavOpen(false)}` so tapping a link closes it. | `App.tsx:31` |
| **`Sidebar`** (104) | none (default export); `SidebarContent` takes `{ onNavigate?: () => void }` | `NAV` array (`:23-30`) of `{ to, label, icon, end? }`: `/` Overview (`end: true`), `/leads`, `/appointments`, `/calendar`, `/test-agent`, `/settings`; `/admin` "Platform admin" is appended **only when `user?.is_staff`** (`:36`). Header shows `user?.tenant?.name ?? "AI Calling"`. `NavLink` active state = accent tint + inset ring + accent icon (uses the render-prop form to tint the icon). Footer card links to `/apply` in a new tab. Default export is the `hidden w-64 … lg:block` desktop column. | `Layout` (both forms) |
| **`TopBar`** (92) | `{ onMenu: () => void }` | Sticky, blurred header. `titleFor(pathname)` (`:18-22`) resolves via the `TITLES` map (`:8-16`) with a `/leads/` prefix → `"Lead detail"` and a `"Dashboard"` fallback. Subtitle = tenant name or `"AI calling & lead qualification"`. Right side: `<SystemStatus />`, a "New lead" `/apply` link (`sm:` and up), and an avatar-initials button opening an account menu (tenant name, email, **Sign out** → `logout()`). Local `menuOpen` + `menuRef`; a `mousedown` document listener closes on outside click (`:30-36`). Initials are computed inline from tenant name or email (`:39-44`) — **not** via `lib/format`'s `initials()`. | `Layout` |
| **`SystemStatus`** (37) | none | Chip with a live dot + the active voice provider. Query `["telephony", "status"]` → `api.getTelephony()`, **`refetchInterval: 60_000`**, `retry: 0`. Dot: warning while loading, `bg-success animate-pulse` on success, danger otherwise. Text: `Connecting` / `Live` / `Offline` (hidden below `sm`). Appends `· 📞 {PROVIDER_LABEL[provider]}` (twilio/telnyx/retell map, `:6-10`). Doubles as the app's API-reachability heartbeat. | `TopBar` |
| **`Toast`** (70) | `ToastProvider { children }` | Context providing `ToastApi { push(kind, message), success, error, info }`; kinds `"success" \| "error" \| "info"`. Module-scoped `let _id = 0` counter. Each toast **auto-dismisses after 4500 ms** (`:34`) and can be closed manually. Stack is fixed `bottom-4 right-4`, `z-[100]`, `w-80`, `pointer-events-none` container with `pointer-events-auto` items, `role="status"`, `animate-fade-in`. Icons per kind at `:20-24`. `useToast()` throws outside the provider. Caveat: the `api` object (`:37-42`) is rebuilt every render (`push` is `useCallback`'d, the object is not), so `toast` is an unstable dep for consumers' effects. | Everywhere; mounted in `main.tsx:20` |
| **`Modal`** (43) | `{ open, onClose, title?: ReactNode, children, footer?: ReactNode, wide?: boolean }` | Returns `null` when `!open`. **Escape-to-close** via a `keydown` listener registered only while open (`:19-24`). Backdrop click closes; the panel `stopPropagation`s. Body scrolls at `max-h-[70vh]`; `wide` → `max-w-2xl` (default `.modal-panel` is `max-w-lg`). | `LeadDetail.tsx` `ScriptEditModal` only (Calendar uses its own `ModalShell`) |
| **`KpiCard`** (50) | `{ label, value: ReactNode, accent?: string, icon?: ReactNode, iconTone = "text-muted", hint?: string, trend?: { label: string; dir: "up" \| "down" \| "flat" } }` | `card card-hover` tile: label + optional icon tile, a `text-3xl font-bold tabular-nums` value tinted by `accent ?? "text-ink"`, and an optional trend/hint footer (up→success+TrendingUp, down→danger+TrendingDown, flat→faint). **`trend` is never passed by any caller.** | `Overview` (×8) |
| **`Skeleton`** (40) | `Skeleton { className? }`, `SkeletonText { lines = 3 }`, `KpiCardSkeleton {}`, `TableSkeleton { rows = 6 }` | `Skeleton` renders `.skeleton` (shimmer via `::after`). `SkeletonText` renders `lines` bars, last one `w-2/3`. `TableSkeleton` renders avatar+3-bar rows in a `table-wrap`. | `SkeletonText`→`LeadDetail:406`; `KpiCardSkeleton`→`Overview`; `TableSkeleton`→`Leads`, `Appointments`, `Admin`; `Skeleton`→`Admin` |
| **`Spinner`** (10) | `{ label = "Loading…" }` | Centered `Loader2` spin + label, `py-16`. | `RequireAuth`, `LeadDetail`, `Settings` (×5 cards), `Calendar`, `TestAgent` (`label="agent is thinking…"`) |
| **`EmptyState`** (25) | `{ title: string, hint?: string, icon?: ReactNode, action?: ReactNode }` | Dashed-border panel, icon tile defaulting to `<Inbox />`, title, hint, optional action node. | `Leads`, `Overview`, `Appointments`, `Admin` (×2), `LeadDetail` (×4 — one with a Generate-script `action`) |
| **`ErrorState`** (26) | `{ title = "Something went wrong", hint?: string, onRetry?: () => void }` | Danger-tinted panel, AlertTriangle tile, optional hint, optional **Retry** button. | `Leads`, `Overview`, `Appointments`, `Admin` (×3), `LeadDetail`, `Calendar` |
| **`StatusBadge`** (23) | `{ status: string, label?: string }` | `COLORS` map (`:2-13`) for `new`, `calling` (dot `animate-pulse`), `contacted`, `booked`, `transferred`, `callback`, `no_answer`, `nurture`, `closed`, `dnc`; unknown → `bg-raised text-muted`. Renders `label ?? status`. Comment notes it mirrors `crm/admin.py` statuses. | `Leads`, `Overview`, `LeadDetail`, `Appointments` |
| **`ScoreBadge`** (19) | `{ score: UrgencyScore }` | `MAP` (`:3-9`): hot→"Hot"/danger, warm→"Warm"/warning, nurture→"Nurture"/info, unqualified→"Unqualified"/faint, unknown→"—"/faint; falls back to `MAP.unknown`. | `Leads`, `Overview`, `LeadDetail` |
| **`MonthCalendar`** (116) | `{ appointments: Appointment[] }` | Self-contained appointment month grid. Local `cursor { y, m }` from today; `shift(delta)` wraps years. `BIZ_TZ = "America/New_York"` is **hard-coded** (`:8`) — `dayKey(iso)` buckets via `toLocaleDateString("en-CA", { timeZone: BIZ_TZ })` regardless of the appointment's own `timezone`. `byDay` memo groups by day. Grid padded with leading blanks to `first.getDay()` and trailing blanks to a multiple of 7. Today gets `ring-accent/40`; the header is labeled `(ET)`. Max 3 chips/day + `+N more`; cancelled chips are struck through; clicking a chip `navigate(/leads/${a.lead})`. Chip label uses `formatInTz(a.start_time, a.timezone, { month: undefined, day: undefined })` to suppress the date parts. | `Appointments` (calendar view) |
| **`CalendarBoard`** (173) | `{ cursor: { y; m }, onShift: (delta: number) => void, tz: string, itemsByDay: Record<string, CalendarItem[]>, selectedKey: string \| null, onSelectDay: (key: string) => void }` | The unified month board — **fully controlled** (cursor/selection live in `Calendar.tsx`), tz-injected from the feed. Cells are `<button>`s (`disabled` on padding), `min-h-[96px]`, showing ≤3 chips + `+N more`; selected → `bg-accent/10 ring-2 ring-inset ring-accent/50`; a day containing a `timeoff` item tints `bg-danger/5`; today → `ring-1 ring-accent/40`. Chips use `KIND_CHIP` (`:8-13`) and strike through when `status === "done"`. Footer legend for the four kinds. **Exports**: `KIND_LABEL` (`:15-20`, appointment/task/timeoff/**"Day off"**/google), `dayKey(iso, tz)` (`:23-26`), `coveredDayKeys(item, tz)` (`:45-53`) — which backs a multi-day item off by 60 s when `all_day` because the all-day end is an **exclusive** midnight, and delegates to the private `keysBetween` (`:29-42`, guarded at 370 iterations). Private `chipTime` returns "" for all-day items. Local `Legend { className, label }`. | `Calendar` |

---

### 8. `src/lib/format.ts` (73 lines)

| Helper | Signature | Behavior |
|---|---|---|
| `formatDate` | `(iso: string \| null \| undefined) => string` | `"—"` when falsy. `toLocaleString(undefined, { month:"short", day:"numeric", hour:"numeric", minute:"2-digit" })` — **viewer's** timezone, e.g. `"Jun 25, 2:00 PM"`. |
| `formatInTz` | `(iso, tz?: string \| null, opts?: Intl.DateTimeFormatOptions) => string` | `"—"` when falsy. Formats in the **appointment's own** tz (`tz \|\| "America/New_York"`), with `weekday:"short", month:"short", day:"numeric", hour:"numeric", minute:"2-digit"` spread-overridable by `opts`. Appends the abbreviation from the private `TZ_ABBR` map (`:13-18`: `America/New_York`→ET, `America/Chicago`→CT, `America/Denver`→MT, `America/Los_Angeles`→PT); an unmapped zone appends nothing. Yields e.g. `"Thu, Jun 25, 2:00 PM ET"`. |
| `formatDateOnly` | `(iso) => string` | `"—"` when falsy; `toLocaleDateString(undefined, { weekday:"short", month:"short", day:"numeric" })`. **Not imported anywhere** — dead code. |
| `timeAgo` | `(iso: string) => string` | `< 1m` → `"just now"`; `< 60m` → `"{n}m ago"`; `< 24h` → `"{n}h ago"`; else `"{n}d ago"`. No null guard (unlike its siblings). |
| `budgetRange` | `(min: number \| null, max: number \| null) => string` | Both → `"$400,000 – $600,000"`; min only → `"$400,000+"`; max only → `"up to $600,000"`; neither → `"—"`. Uses truthiness, so a literal `0` is treated as absent. |
| `initials` | `(name: string) => string` | Splits on whitespace; empty → `"?"`; else first letter of the first two words, uppercased. |

Consumers: `formatDate` → `LeadDetail`; `formatInTz` → `LeadDetail`, `Appointments`, `ManageAppointment`, `MonthCalendar`; `timeAgo` → `Leads`, `Overview`, `LeadDetail`, `Settings`; `budgetRange`/`initials` → `LeadDetail` / `Leads`.

---

### 9. UX patterns

**Styling system.** Tailwind utilities plus a hand-rolled component layer in `src/index.css` (`@layer components`) — the vocabulary every page composes from:
- Surfaces: `.card` (rounded-xl + `bg-surface` + `bg-surface-grad` + `shadow-card`), `.card-hover`, `.section-title`.
- Buttons: `.btn` base (focus ring `focus-visible:ring-accent/60`, `disabled:opacity-50 disabled:cursor-not-allowed`) → `.btn-primary`, `.btn-outline`, `.btn-ghost`, `.btn-danger`, and the `.btn-sm` size modifier.
- Forms: `.input` / `.select` / `.textarea` share one rule (`focus:border-accent focus:ring-2 focus:ring-accent/30`); `.label`, `.field-hint`, `.field-error`.
- Indicators: `.badge`, `.chip`, `.dot`, `.kbd`, `.link`.
- Tables: `.table-wrap` + `.table` (uppercase `text-faint` headers, hairline row borders, `hover:bg-raised/60`, last-row border stripped).
- Overlays: `.modal-backdrop` (fixed, `z-50`, `bg-black/70 backdrop-blur-sm`) + `.modal-panel` (`max-w-lg animate-fade-in bg-overlay shadow-pop`).
- `.skeleton` — `bg-raised` with a `::after` translucent sweep running the `shimmer` keyframe for 1.4 s infinite.
- The `body` carries two fixed radial azure glows for ambient depth (`index.css:12-17`), and scrollbars are themed for both Firefox (`scrollbar-color`) and WebKit (`::-webkit-scrollbar-*`).

**Toasts** — the universal mutation-feedback channel. Provider mounted app-wide (`main.tsx:20`); `useToast()` returns `{ push, success, error, info }`; 4.5 s auto-dismiss, bottom-right stack, manual close. Convention: `success` for completed writes, `error` for failures (preferring `response.data.error` where the backend supplies it), `info` for non-failure non-events (`Skipped: {reason}` on a call, `"Session ended"`, `"Google Calendar disconnected."`, the sheet `hint`).

**Loading** — three tiers, chosen by shape: `Spinner` for whole-screen/whole-card waits (`RequireAuth`, `LeadDetail`, each Settings card, `Calendar` board); `Skeleton` variants for content whose layout is known (`KpiCardSkeleton` on Overview, `TableSkeleton` on Leads/Appointments/Admin, `SkeletonText` while a script generates); and inline `RefreshCw`/`Loader2` `animate-spin` swapped into the button label ("Calling…", "Saving…", "Syncing…", "Building…", "Restoring…", "Archiving…", "Sending…") while a mutation is pending. Buttons are consistently `disabled={mut.isPending}`.

**Error/empty** — `ErrorState` (with `onRetry` wired to the query's `refetch`) and `EmptyState` (with actionable hints, sometimes an `action` button) are used uniformly across every list surface.

**Polling intervals** — three, all via React Query `refetchInterval`:
- `Overview`: `["metrics"]` and `["leads", { page: 1 }]` at **30 000 ms** (`Overview.tsx:39, 44`)
- `SystemStatus`: `["telephony", "status"]` at **60 000 ms**, `retry: 0` (`SystemStatus.tsx:17-18`)

Global defaults (`main.tsx:12`): `refetchOnWindowFocus: false`, `retry: 1`. Nothing sets `staleTime`, so cached data is stale immediately and any remount refetches.

**Cache-update strategy** — three distinct approaches coexist:
1. **Invalidate-and-refetch** (dominant). `LeadDetail`'s `refresh()` fans out to `["lead", id]` + `["leads"]` + `["metrics"]`; `Calendar`'s `refreshAll()` hits `["calendar"]` + `["availability"]`. Query keys are deliberately prefix-structured so `["leads"]` invalidates both `["leads", filters]` and `["leads", { page: 1 }]`.
2. **Write-through** — where a mutation response *is* the fresh payload, it's written straight into the cache instead of triggering a refetch: `qc.setQueryData(["knowledge"], …)` after rebuild (`Settings.tsx:66-73`, with an explicit comment), and `qc.setQueryData(["sheets"], { sources })` after add and after sync (`Settings.tsx:257, 278`).
3. **Local `refetch()`** — `TelephonyCard` (`Settings.tsx:627`).

`LeadDetail`'s archive additionally calls `qc.removeQueries({ queryKey: ["lead", id] })` before navigating away, so a stale detail never flashes on back-nav.

**True optimistic updates are rare** — React Query's `onMutate`/rollback is used nowhere. The two optimistic behaviors are hand-rolled and local: `TestAgent.tsx:125` appends the user's turn before the server replies, and `ManageAppointment.tsx:79` patches `status: "cancelled"` into local state after a successful cancel. `Leads` uses `placeholderData: keepPreviousData` for flicker-free pagination, which is the closest thing to an optimistic table.

**Authenticated binary assets** — a repeated pattern for media behind JWT routes, since `<audio src>` can't send a Bearer header: fetch as `responseType: "blob"`, wrap in `URL.createObjectURL`, play, then `URL.revokeObjectURL`. Used by `RecordingPlayer` (`LeadDetail.tsx:911-948`, revoking via effect cleanup) and `VoicePreviewButton` (`Settings.tsx:579-612`, revoking via `audio.onended`), which cross-references the former in a comment.

**Destructive-action guards** — native `window.confirm` (no custom dialog) on lead archive (`Leads.tsx:153`, `LeadDetail.tsx:210` — identical copy), sheet removal (`Settings.tsx:345`), and appointment cancel (`ManageAppointment.tsx:75`). Write-only secrets (Twilio auth token, Google client secret, OpenAI key) are `type="password"`, never round-tripped, and only sent when non-empty.

**Modals** — two parallel implementations: `components/Modal.tsx` (Escape-to-close, backdrop click, `footer` slot, scroll-capped body) used only by `LeadDetail`'s script editor, and `Calendar.tsx`'s local `ModalShell` (`:725-739`, backdrop click only, **no Escape**) used by the task and day-off modals. Neither traps focus or restores it on close.

**Form conventions** — three shapes: fully-controlled draft objects synced from a query (`Settings`'s `AgentCard`, `useEffect` hydration); per-field `useState` with manual validation and an `err` string (`Login`, `Signup`, `Calendar`'s modals, `TestAgent`); and single-object `useState` + `upd(patch)` merge (`PublicLeadForm`, `Settings`'s `TelephonyCard`). Validation is minimal and client-side only where present: password ≥ 8 chars (`Signup.tsx:20`), task title required (`Calendar.tsx:551`), day-off date ordering (`Calendar.tsx:651-658`), plus native `required`/`type="email"` on the public form and auth fields.

**Timezone handling** — deliberate and consistent: appointment times always render in the appointment's *own* zone via `formatInTz`, day-bucketing uses the `en-CA` locale trick (`toLocaleDateString("en-CA", { timeZone })` → `YYYY-MM-DD`) in `CalendarBoard.dayKey`, `MonthCalendar.dayKey`, and `Calendar.tsx:44`. `Calendar` threads `tz` from the feed (`feed.data?.timezone || DEFAULT_TZ`), while `MonthCalendar` hard-codes `America/New_York`.

---

### Documentation drift worth flagging

`frontend/README.md:47` states *"No auth on the API in this MVP (demo). Add a token guard before production."* — that is stale: JWT auth, a token store, request/response interceptors, `AuthProvider`, `RequireAuth`, login/signup screens, and a staff-gated `/admin` are all implemented. The README's Screens/Structure sections also predate `/calendar`, `/test-agent`, `/settings`, `/admin`, and `/manage/:token`.

---

## Testing, CI & Project History

*Compiled from a full read of the three test modules (3,032 lines), `.github/workflows/ci.yml`, both `docs/` files, seven root changelogs, `backend/BACKEND_ARCHITECTURE.md`, and `git log`. The suite was executed to verify counts — see §1.0.*

---

### 1. Test suite

#### 1.0 Totals (verified, not quoted)

Ran locally with `venv/Scripts/python.exe manage.py test api crm tenants` (`DJANGO_DEBUG=True`, `CELERY_ENABLED=False`):

```
Ran 171 tests in 90.747s

OK
```

| File | Classes | Tests |
|---|---|---|
| `backend/api/tests/test_pipeline.py` (2,163 lines) | 33 | **133** |
| `backend/api/tests/test_isolation.py` (556 lines) | 10 | **28** |
| `backend/api/tests/test_regression_scenarios.py` (313 lines) | 9 | **10** |
| **Total** | **52** | **171** |

This confirms the `171 tests` figure claimed in `docs/FEATURE_MATRIX.md:92` and `docs/MANUAL_TEST_GUIDE.md:56`.

> **Discovery landmine.** CI runs `manage.py test api crm tenants`, but **`crm` and `tenants` contribute zero tests** — all 171 live in `api/tests/`. Two non-test files match Django's `test*.py` discovery pattern and are imported by the loader:
> - `backend/tenants/test_views.py` (84 lines) — despite the name, this is the **In-browser "Test your agent" sandbox view module** (`test_start`/`test_turn`/`test_end`), not tests. Registered as such in `CHANGES_2026-06-24.md:36`.
> - `backend/crm/management/commands/test_call.py` — a management command.
>
> Both import cleanly and yield 0 tests, so the suite passes; but the naming means a future `TestCase`-shaped symbol in either file would be silently collected, and `crm`/`tenants` in the CI label list is currently decorative.

---

#### 1.1 `backend/api/tests/test_pipeline.py` — 33 classes / 133 tests

The main functional suite. Offline-safe by design: no OpenAI key, no carrier creds, no Redis (module docstring, `test_pipeline.py:1-10`). Shared fixtures: `_tenant()` `:22`, `_lead()` `:29`, `_next_business_slot()` `:34`, and `_voice_session()` `:694` (constructs a real `voice.state.Session` so Phase-2 dataclass defaults apply rather than hand-listing fields).

**Booking core & scheduler**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `TestModeBookingTests` `:43` | `test_test_booking_does_not_block_availability` `:48` | `is_test=True` appointment saves but the slot stays `is_free` for a real caller | booking / test-mode |
| | `test_real_booking_blocks_and_double_book_rejected` `:61` | real booking blocks the slot; second lead's booking raises `BookingError` | double-book guard |
| `SchedulerTests` `:74` | `test_stale_call_marked_no_answer_with_retry` `:79` | 10-min-old `ongoing` call → `no_answer` on call+lead, `next_retry_at` set (attempt 1 ≤ RETRY_MAX) | stale sweep |
| | `test_max_retries_stops_scheduling` `:98` | `call_attempts=3` → `next_retry_at` stays `None`, status `no_answer` | retry cap |
| | `test_live_call_not_swept` `:116` | a live relay session (with **string** `lead_id`, as TeXML `customParameters` delivers it) protects a 10-min call; `swept == 0` | sweep vs. live call |
| | `test_30min_reminder_sent_once` `:142` | first pass sends 1; after the `Message(REMINDER_30M)` row exists, second pass sends 0; dispatched via `email.delay` | reminder idempotency |

**Call direction & timezone**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `CallDirectionTests` `:165` | `test_outbound_prompt_forbids_receptionist_mode` `:173` | outbound prompt contains `## THIS IS AN OUTBOUND CALL` + `NEVER ask`, and *not* the inbound header | agent prompt |
| | `test_inbound_prompt_marks_inbound` `:181` | inbound header present, outbound absent | agent prompt |
| | `test_twiml_carries_direction` `:188` | `_twiml()` emits `name="direction" value="outbound"`; inbound variant (no `lead_id`) emits `value="inbound"` | relay TwiML |
| `BusinessTimezoneTests` `:199` | `test_tz_event_returns_business_tz_not_lead_tz` `:210` | `_tz_event()` returns `America/New_York` for a Dhaka lead | tz anchoring |
| | `test_booking_stores_business_tz_instant` `:216` | `appt.timezone == America/New_York`; local h/m match the slot | booking tz |
| | `test_speak_when_renders_both_zones` `:226` | dual render: `11:00 AM` + `caller's local time` + `9:00 PM` (Dhaka); same-zone lead → no suffix | spoken time |
| | `test_min_lead_days_enforced` `:241` | tomorrow 11 AM ET not free + raises; `get_slots` never offers before `min_start()` | lead-time buffer |
| | `test_tenant_hours_override_respected` `:263` | `TenantConfig.open_hour=13/close_hour=15` → every slot within 13:00–15:00 | per-tenant hours |

**Post-call SMS, RAG chunking, call script**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `PostCallSmsTests` `:282` | `test_recap_sms_includes_summary_and_meeting_time` `:302` | recap body carries AI summary + formatted meeting time + `STOP`; `kind == POST_CALL` | post-call SMS |
| | `test_no_recap_without_sms_consent` `:328` | no send when `sms_consent=False` | consent gate |
| | `test_no_recap_for_test_session_or_silent_call` `:340` | no send for `is_test=True`, nor for an assistant-only (silent) transcript | recap suppression |
| | `test_post_call_template_renders` `:351` | template renders summary/when/meet link/STOP; defaults-only render doesn't raise | SMS templates |
| `ChunkingTests` `:366` | `test_chunks_filtered_and_deduped` `:367` | all chunks ≥ 40 chars; no duplicates | RAG chunking |
| | `test_html_extracts_meta_for_spa` `:376` | `<title>` + meta description harvested from an empty-`<div id="root">` SPA | RAG HTML extract |
| `CallScriptShapeTests` `:387` | `test_normalize_coerces_shape` `:388` | trims opening, drops empty goals, non-list `questions` → `[]`, coerces objection dicts/strings | script shaping |
| | `test_fallback_script_is_valid` `:405` | `_fallback_script(None)` has questions + goals | script fallback |
| | `test_script_context_renders_into_prompt` `:412` | renders `Call plan for this lead`; `{}`/`None` → `""` | prompt injection |

**Phase 1 — tool validation, error codes, heartbeat, Celery**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `ToolValidationTests` `:426` | `test_malformed_nested_args_rejected_gracefully` `:441` | dict-valued `date` → string result asking to "repeat", no crash | pydantic arg schemas |
| | `test_unknown_extra_keys_ignored_not_rejected` `:449` | extra key dropped (`extra="ignore"`), declared field still validates | tool contract |
| | `test_unknown_tool_name` `:457` | returns `Unknown tool` | dispatch |
| `BookingErrorCodeTests` `:464` | `test_slot_conflict_has_distinct_code` `:472` | `exception.code == "slot_conflict"` | typed errors |
| | `test_too_soon_has_distinct_code` `:482` | `code == "too_soon"` | typed errors |
| | `test_invalid_start_time_has_distinct_code` `:495` | `code == "invalid_start_time"` | typed errors |
| `LiveCallHeartbeatTests` `:502` | `test_exact_key_match_protects_call_with_no_lead_match` `:511` | exact call-id key protects even with `lead_id=None` (isolates that path) | sweep tiering |
| | `test_stale_heartbeat_lead_fallback_does_not_protect` `:533` | session older than `LIVE_SESSION_MAX_SILENCE_SECONDS` → `swept == 1` | heartbeat bound |
| | `test_recent_heartbeat_lead_fallback_protects` `:555` | fresh heartbeat → `swept == 0` | heartbeat bound |
| `CeleryDispatchTests` `:575` | `test_no_answer_followup_dispatches_via_delay` `:584` | `sms.delay.called` and `email.delay.called` true; **direct call false** | job queue |
| | `test_notify_booking_dispatches_after_transaction_commit` `:596` | `task.delay.assert_called_once_with(appt.id, kind="confirmation", email_kind=None)` inside `captureOnCommitCallbacks`; comment `:607-609` documents the LIFO patch-ordering requirement | on-commit dispatch |
| `HealthWorkersTests` `:615` | `test_eager_mode_reports_healthy_no_workers` `:619` | 200, `healthy=True`, `celery_enabled=False` | `/api/health/workers` |
| | `test_celery_enabled_but_unreachable_returns_503` `:627` | broker `ConnectionError` → 503, `healthy=False` | health |
| | `test_celery_enabled_workers_respond_healthy` `:640` | ping → 200, `workers == ["worker1@host"]` | health |
| `CeleryProductionGuardTests` `:655` | `test_boot_fails_without_celery_in_production` `:680` | subprocess `django.setup()` exits non-zero with `CELERY_ENABLED must be true in production` | prod boot guard |
| | `test_boot_succeeds_with_celery_enabled_in_production` `:685` | returncode 0 | prod boot guard |
| | `test_boot_succeeds_in_debug_regardless_of_celery` `:689` | returncode 0 | prod boot guard |

Note `_run()` `:660` force-sets `DJANGO_SECRET_KEY`/`FIELD_ENCRYPTION_KEY` so an inherited dev-insecure env can't fail the test for the wrong reason — these guards run in a **subprocess** because Django settings load once per process.

**Phase 2 — datetime resolution, preferences, holds, tenant policy**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `DatetimeResolverTests` `:706` | `test_stated_zone_wins_with_high_confidence` `:714` | `tz/source/confidence == Asia/Dhaka / stated / high` | tz provenance |
| | `test_invalid_stated_zone_falls_back_to_inferred` `:722` | → lead tz, `inferred`, `medium` | tz provenance |
| | `test_no_stated_no_lead_falls_back_to_business_default` `:732` | → `America/New_York`, `default`, `low` | tz provenance |
| | `test_spoken_zone_name_never_a_bare_offset` `:742` | `"Eastern Time"`; never `-0`, `EST`, `EDT` | spoken zone |
| | `test_spoken_zone_name_stable_across_dst` `:750` | Jan 15 and Jul 15 both → `"Eastern Time"` | DST stability |
| | `test_validate_date_string_rejects_garbage_and_past_dates` `:763` | `"not-a-date"` → reason contains `valid`; `2020-01-01` → `past` | date gate |
| | `test_validate_date_string_rejects_beyond_window` `:774` | +400 days → `days out` | booking window |
| | `test_validate_date_string_accepts_near_term_date` `:784` | +5 days → `(True, "")` | date gate |
| `SchedulingPreferenceToolTests` `:795` | `test_exclude_weekday_removes_it_from_offered_slots` `:804` | `0 in session.excluded_weekdays`; fallback offer never names Monday | preferences |
| | `test_clear_preference_restores_previous_availability` `:814` | `excluded_weekdays` `[0]` → `[]` | preference clear |
| | `test_clear_all_resets_every_preference` `:823` | `field="all"` zeroes weekdays/period/earliest_time | preference clear |
| | `test_caller_timezone_stated_is_recorded_with_source` `:834` | tz + `caller_timezone_source == "stated"` | preferences |
| | `test_invalid_caller_timezone_is_ignored` `:842` | `"not/a/zone"` → `""` | validation |
| | `test_get_slots_respects_preferred_period` `:849` | `"morning"` → every slot `hour < 12` | slot engine |
| | `test_get_slots_respects_excluded_weekdays` `:858` | `[0]` → no Monday in 10 slots | slot engine |
| `SlotHoldConfirmationGateTests` `:868` | `test_hold_does_not_create_an_appointment` `:876` | hold `active`, `Appointment.count() == 0` | confirmation gate |
| | `test_finalize_creates_exactly_one_appointment` `:883` | 1 appt; hold `finalized` + `appointment_id` linked | finalize |
| | `test_expired_hold_cannot_be_finalized` `:893` | `code == "hold_expired"`, 0 appts | hold expiry |
| | `test_already_finalized_hold_cannot_be_reused` `:906` | `code == "hold_already_used"` | replay guard |
| | `test_new_hold_cancels_the_leads_previous_active_hold` `:915` | first hold → `cancelled` | one-hold-per-lead |
| | `test_two_callers_finalize_same_slot_only_one_succeeds` `:929` | both holds succeed (soft); second finalize → `slot_conflict`; exactly 1 booked. Comment `:942` explains `is_test=False` is required because `create_booking` excludes test rows | race guard |
| | `test_hold_appointment_slot_tool_sets_session_hold_id` `:952` | `HELD` in message, `session.slot_hold_id` set, 0 appts | tool → hold |
| | `test_finalize_tool_requires_an_active_hold` `:964` | `invalid_request`, "no held time" | tool gate |
| | `test_hold_then_finalize_tool_flow_books_exactly_once` `:972` | `BOOKED`, `slot_hold_id` cleared, exactly 1 appt | end-to-end tool flow |
| `TenantSchedulingPolicyTests` `:986` | `test_tenant_workdays_override_respected` `:994` | `workdays=[5,6]` → all slots on Sat/Sun | per-tenant policy |
| | `test_tenant_holiday_blocks_that_day_entirely` `:1008` | holiday date absent from 50 slots | holidays |
| | `test_tenant_min_lead_days_override` `:1026` | tenant `min_start` > default | lead time |
| | `test_tenant_event_duration_override` `:1036` | 90 for tenant vs 30 for `None` | durations |
| | `test_tenant_max_booking_window` `:1045` | +30d not free with a 7-day window | window |
| `RaceSafeRescheduleTests` `:1058` | `test_concurrent_reschedule_only_one_wins` `:1068` | second reschedule → `slot_conflict`; A moved, B unchanged | reschedule race |
| | `test_reschedule_to_slot_near_its_own_current_time_does_not_self_conflict` `:1089` | rescheduling to its own time succeeds | self-conflict bug fix |
| `PromptBookingFlowTests` `:1103` | `test_prompt_references_only_real_tool_names` `:1107` | the 3 stale Retell-era names (`book_appointment_cal`, `appointment_booking`, `check_availability_cal`) absent; 11 real tools present in both `OPENAI_TOOLS` and the prompt text | prompt/tool drift |
| | `test_prompt_still_disambiguates_next_weekday` `:1125` | `_date_context` contains `next` + `SECOND matching row` | ambiguous dates |

**Phase 3 — tool contract & operational tools**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `StructuredToolContractTests` `:1133` | `test_run_tool_returns_json_contract` `:1142` | `{status, code, user_message, data}`; `internal_details` **never** in the model-facing payload | tool contract |
| | `test_unknown_tool_is_structured` `:1156` | `invalid_request` / `unknown_tool` | tool contract |
| | `test_duplicate_tool_call_id_does_not_reexecute` `:1166` | `mark_dnc` writes 3 `Consent` rows; same `tool_call_id` replays (still 3); a *different* id genuinely re-executes (6) — proves the guard is id-based, proven by row-counting not return text | idempotency |
| | `test_replay_returns_identical_payload` `:1184` | same id + different args → identical payload | replay cache |
| `OperationalToolTests` `:1194` | `test_mark_dnc_revokes_everything_and_arms_hangup` `:1202` | `is_dnc`, all 3 consents false, 3 revoked rows, `pending_end == {"reason": "hangup"}` | DNC |
| | `test_end_call_arms_hangup` `:1222` | `pending_end` hangup | end_call |
| | `test_transfer_call_with_configured_number_arms_transfer` `:1230` | `pending_end == {"reason": "transfer", "to": "+12025551234"}` | transfer |
| | `test_transfer_call_without_number_never_claims_transfer` `:1243` | `temporary_failure` / `no_transfer_number`; message says `do NOT say you are transferring`; **`pending_end == {}`** | honest failure |
| | `test_schedule_callback_sets_lead_fields` `:1256` | `callback_datetime` set, status `callback`, `next_action` mentions callback | callback |
| | `test_schedule_callback_rejects_garbage_and_past_dates` `:1271` | both `invalid_request`; `callback_datetime` stays `None` | validation |
| | `test_cancel_appointment_frees_the_slot` `:1282` | appt `cancelled` **and** slot genuinely `is_free` again | cancel |
| | `test_cancel_appointment_without_one_is_invalid` `:1300` | `invalid_request` / `no_upcoming_appointment` | cancel |
| | `test_create_human_followup_files_the_brief` `:1308` | tenant-scoped `Task` with `[HIGH]` title, summary + phone in notes | handoff brief |
| | `test_create_human_followup_requires_summary` `:1324` | blank summary → `invalid_request` | validation |
| `HandoffTwimlTests` `:1331` | `test_transfer_handoff_dials_sanitized_number` `:1335` | `+1 (202) 555-1234` → `<Dial>+12025551234</Dial>` | TwiML handoff |
| | `test_markup_injection_in_number_is_stripped` `:1343` | `<Redirect/>` stripped from the dial target | injection guard |
| | `test_hangup_and_garbage_default_to_hangup` `:1352` | hangup / non-JSON / empty / garbage-number all → `<Hangup/>`, never an empty `<Dial>` | safe default |

**Phase 4 — recording, disposition, SMS**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `RecordingHardeningTests` `:1372` (`@override_settings(MEDIA_ROOT=…)` `:1371`) | `test_store_success_records_checksum` `:1393` | status `ready`, `recording_sha256 == hashlib.sha256(body).hexdigest()` | recording |
| | `test_duplicate_webhook_produces_one_file` `:1408` | second call **does not download at all** (`requests.get` patched to raise), filename unchanged | dedup |
| | `test_wrong_content_type_rejected` `:1427` | `text/html` → `failed`, no file | MIME cap |
| | `test_oversized_recording_rejected` `:1441` | 2 MB vs `RECORDING_MAX_MB=1` → `failed` | size cap |
| | `test_retention_purges_old_recordings_only` `:1453` | 120-day row → `expired` + file gone; fresh row untouched; `purged == 1` | retention |
| | `test_range_request_returns_partial_content` `:1478` | `bytes=2-5` → 206 + `b"2345"` + `Content-Range: bytes 2-5/10`; `bytes=99-` → 416; no header → 200 + `Accept-Ranges` | Range playback |
| `DispositionRoutingTests` `:1512` | `test_dnc_mid_call_gets_no_sms_and_keeps_dnc_status` `:1533` | no SMS; status stays `dnc` (**"no longer stomped by scoring"**); disposition `DO_NOT_CONTACT` | disposition bug fix |
| | `test_callback_gets_callback_confirm_sms` `:1547` | `CALLBACK_CONFIRM` kind, body has `call you back on`, status preserved | routing |
| | `test_transfer_gets_no_sms` `:1570` | no SMS; disposition `TRANSFERRED` | routing |
| | `test_qualified_gets_followup_not_recap` `:1581` | kind `FOLLOWUP` | routing |
| `SmsQuietHoursAndIdempotencyTests` `:1591` | `test_quiet_hours_blocks_recap_but_not_reminder` `:1602` | `POST_CALL` silenced, `REMINDER_30M` still sent | quiet hours |
| | `test_duplicate_send_deduped_within_window` `:1619` | existing `sent` row → no send | dedup |
| | `test_failed_message_does_not_block_retry` `:1632` | existing `failed` row → send proceeds | dedup nuance |
| `SmsStatusWebhookTests` `:1646` | `test_delivered_status_recorded` `:1659` | Twilio callback → `delivered` | delivery webhook |
| | `test_unknown_status_string_ignored` `:1671` | `weird_thing` → status unchanged (`sent`) | webhook robustness |

**Phase 5 — trace, evaluator, privacy**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `DecisionTraceTests` `:1683` | `test_run_tool_appends_trace_events` `:1691` | 1 event (unknown tool short-circuits pre-trace); has `tool`/`status`/`latency_ms` | observability |
| | `test_save_call_persists_trace_and_prompt_version` `:1703` | `CallLog.prompt_version`, `trace["llm"]["model"]`, `trace["tool_events"][0]`, `trace["preferences"]["excluded_weekdays"]` | trace persistence |
| `CallEvaluatorTests` `:1727` | `test_hold_before_finalize_pass_and_fail` `:1748` | pass case; fail case evidence `no earlier successful hold` + flag raised | eval rule |
| | `test_readback_gap_fails_on_back_to_back_hold_finalize` `:1763` | 0.5 s gap → `readback_gap` fails | eval rule |
| | `test_timezone_spoken_only_evaluated_on_booked_calls` `:1770` | booked+"Eastern Time" passes; unbooked call → rule **absent from `rules`** (skipped, not passed) | eval rule scoping |
| | `test_dnc_respected_flags_selling_after_dnc` `:1782` | `check_availability` after `mark_dnc` fails; clean goodbye passes | eval rule |
| | `test_excluded_day_compliance` `:1794` | Monday booking with Monday excluded → fails, evidence contains `excluded` | eval rule |
| | `test_analyze_call_persists_analysis_row` `:1813` | `CallAnalysis` row exists, `score >= 0`, `llm` payload stored (LLM layer patched for determinism) | `CallAnalysis` |
| | `test_llm_layer_skipped_without_key` `:1831` | no key → `{}` | optional LLM |
| `PrivacyEssentialsTests` `:1840` | `test_unknown_inbound_caller_born_without_marketing_consent` `:1846` | inbound lead `voice_consent=False`, `can_call` false; **test sandbox still self-consents** with `lead_source="test"` | consent bug fix |
| | `test_log_redaction_masks_phone_numbers` `:1868` | `+12025551234` masked, trailing `34` kept for correlation, `lead 7` untouched | PII redaction |
| | `test_recording_disclosure_prepended_to_greeting` `:1882` | greeting starts with the disclosure; empty disclosure → unchanged greeting | disclosure |

**Phase 6/7 — Telnyx SMS, nudge cap, search router, barge-in**

| Class | Test | Asserts | Subsystem |
|---|---|---|---|
| `TelnyxSmsStatusWebhookTests` `:1906` | `test_delivered_status_recorded` `:1920` | Telnyx event-envelope → `delivered` | Telnyx webhook |
| | `test_invalid_signature_rejected` `:1935` | 401, status unchanged | signature |
| | `test_unknown_provider_sid_ignored` `:1950` | 200 (acked, no 500), unchanged | robustness |
| | `test_both_carriers_update_via_shared_helper` `:1965` | Twilio + Telnyx both → `undelivered` via `_apply_sms_status` | shared helper |
| `NudgeCapTests` `:1992` | `test_first_hesitation_allows_one_nudge` `:2000` | `hesitation_noted`, message has `ONE soft`, count 1 | nudge cap |
| | `test_second_hesitation_trips_the_cap` `:2009` | `nudge_cap_reached`, `STOP proposing times`, count 2 | nudge cap |
| | `test_clear_all_preferences_resets_the_cap` `:2019` | `field="all"` → count 0 | reset |
| | `test_finalize_appointment_resets_the_cap` `:2029` | successful finalize → count 0 | reset |
| `SearchRouterStubTests` `:2045` | `test_unconfigured_backend_gives_honest_answer` `:2054` | `no_live_access`, `don't have live access` — **never fabricates** | search stub |
| | `test_configured_backend_result_flows_through` `:2065` | patched `_search_impl` result reaches `user_message` | search seam |
| | `test_search_backend_failure_degrades_to_honest_answer` `:2079` | `RuntimeError` → `search()` returns `None`, never raises | degradation |
| | `test_kb_hit_never_needs_the_search_tool` `:2090` | `lookup_info` returns `found`/`not_found` — the signal the routing rule keys off | KB-first routing |
| `ApplyInterruptTests` `:2101` | `test_truncates_messages_and_transcript_to_heard_portion` `:2124` | both `messages[-1]` and `transcript[-1]` truncated to heard text; `interruptions == 1` | barge-in repair |
| | `test_noop_when_agent_had_already_finished` `:2135` | nothing truncated, still counted | barge-in |
| | `test_noop_when_no_plain_assistant_turn_exists` `:2143` | tool-call turn untouched, no crash | barge-in |
| | `test_interruptions_accumulate_in_trace_meta` `:2157` | two interrupts → `interruptions == 2` | trace |

`ApplyInterruptTests`' docstring `:2105-2106` is notable: *"Previously untested (found in the Phase 7 re-audit): the relay calls agent.apply_interrupt but nothing exercised it."*

---

#### 1.2 `backend/api/tests/test_isolation.py` — 10 classes / 28 tests

Cross-tenant security. Helpers: `_make_tenant()` `:30` (user + tenant + membership + config + free `Subscription`), `_auth_client()` `:57` (JWT bearer), `_make_lead()` `:64`.

| Class | Test | Asserts |
|---|---|---|
| `TenantLeadIsolationTests` `:75` | `test_list_returns_only_own_leads` `:90` | A's list has A, excludes B and C |
| | `test_detail_cross_tenant_returns_404` `:98` | 404 (not 403 — existence not disclosed) |
| | `test_detail_own_lead_succeeds` `:102` | 200 with own id |
| | `test_tenant_b_list_returns_only_b_leads` `:107` | symmetric check |
| | `test_unauthenticated_is_rejected` `:114` | 401/403 |
| `TenantAppointmentIsolationTests` `:119` | `test_list_returns_only_own_appointments` `:144` | `/api/appointments` scoped |
| `TenantSettingsIsolationTests` `:152` | `test_agent_settings_returns_own_config` `:165` | never returns `"Secret B Corp"` |
| | `test_agent_settings_no_cross_tenant_data` `:170` | A's and B's configs differ |
| `TenantMetricsIsolationTests` `:176` | `test_metrics_total_reflects_only_own_leads` `:190` | A sees 3, not 10 |
| `TenantRAGIsolationTests` `:198` | `test_rag_search_scoped_to_tenant` `:216` | A's chunk in, B's out (stub embedding → offline) |
| | `test_rag_search_b_does_not_see_a` `:227` | symmetric |
| | `test_rag_search_no_tenant_returns_nothing_or_all` `:236` | **weak test** — wrapped in bare `try/except: pass`, asserts nothing |
| `TenantSchedulingIsolationTests` `:250` | `test_slots_for_tenant_b_not_blocked_by_tenant_a_appointment` `:275` | `len(slots_b) >= len(slots_a)` |
| `TenantLeadDeleteTests` `:296` | `test_delete_archives_and_preserves_history` `:308` | 204; `is_archived`/`archived_at` set; `CallLog` + `Consent` **not** cascaded |
| | `test_archived_lead_hidden_from_list_and_uncallable` `:325` | hidden by default, visible with `?archived=1`; `can_call` false with reason `archived` |
| | `test_restore_brings_lead_back` `:342` | 200; `is_archived=False`, `archived_at=None` |
| | `test_delete_cross_tenant_returns_404` `:350` | 404; B's lead untouched |
| | `test_delete_unauthenticated_rejected` `:356` | 401/403; untouched |
| | `test_delete_writes_audit_log` `:362` | `AuditLog(action="lead.archive")` exists |
| `LeadPurgeSuppressionTests` `:374` | `test_purge_requires_typed_confirmation` `:389` | wrong confirm → 400 `confirmation_required`; lead survives |
| | `test_purge_dnc_lead_writes_suppression_and_reimport_is_born_dnc` `:396` | 204; lead gone; `SuppressedNumber.is_suppressed`; re-import via public intake → 201 but **`dial` never called**, reborn lead `is_dnc=True`, all consents false, `can_call` false |
| | `test_purge_non_dnc_lead_does_not_suppress` `:431` | non-DNC purge writes no suppression |
| `TenantCallLogIsolationTests` `:441` | `test_call_log_queryset_isolation` `:458` | queryset-level split |
| `VoiceToolTenantIsolationTests` `:467` | `test_get_lead_cross_tenant_id_falls_back_to_same_tenant_match` `:492` | spoofed cross-tenant `lead_id` → falls back to A's phone match, never B |
| | `test_get_lead_cross_tenant_id_no_fallback_never_leaks` `:505` | no phone match → **new** lead for A; never B's |
| | `test_save_call_cross_tenant_lead_id_writes_nothing` `:517` | `CallLog.count()` unchanged; bails rather than attaching to B |
| | `test_retell_webhook_cross_tenant_metadata_rejected` `:529` | 404, no `CallLog` |
| | `test_retell_webhook_correct_tenant_still_works` `:543` | 200, `CallLog` under tenant A |

The class docstring `:471` names the pre-fix defect precisely: *"these previously did `Lead.objects.filter(id=session.lead_id)` with no tenant filter."*

Two tests document real-world data hazards: `:385` and `:478` both override the `555` area code because `phonenumbers.is_valid_number()` rejects it (555 isn't an assigned NANP area code), which would otherwise break the intake/normalize round-trip legs.

---

#### 1.3 `backend/api/tests/test_regression_scenarios.py` — 9 classes / 10 tests

One named test per automatable stakeholder demo (`:1-13`). Deliberately end-to-end rather than unit — *"Deep coverage of each mechanism lives in test_pipeline.py / test_isolation.py; these tests intentionally re-exercise the END-TO-END path the demo describes"* `:11-12`.

| Demo | Class | Test | Asserts |
|---|---|---|---|
| #1 | `Scenario01DhakaCallerDualZoneTests` `:56` | `test_spoken_slot_carries_both_zones` `:60` | `Eastern Time` **and** `caller's local time` both in the spoken offer |
| #2 | `Scenario02ExcludeThenRestoreMondayTests` `:76` | `test_exclusion_applies_then_clears` `:80` | no Monday in 10 slots; after clear, Monday reappears in 50 |
| #3 | `Scenario03NextFridayExactDateTests` `:106` | `test_calendar_defines_next_weekday_and_mandates_readback` `:110` | `SECOND matching row` + `repeat the full date back`; garbage date rejected pre-booking |
| #4 | `Scenario04TwoCallersOneSlotTests` `:123` | `test_second_finalize_loses` `:126` | second finalize raises; exactly 1 booked |
| #5 | `Scenario05MidReadbackInterruptionTests` `:143` | `test_interrupt_then_corrected_hold_replaces_old` `:148` | history truncated to heard text; corrected hold replaces old; old hold `CANCELLED`; exactly 1 `ACTIVE` hold |
| #8 | `Scenario08DuplicateWebhooksTests` `:190` | `test_duplicate_recording_webhook_one_file` `:194` | no re-download, same filename |
| #8 | | `test_duplicate_sms_dispatch_one_message` `:220` | duplicate dispatch → no send |
| #9 | `Scenario09InboundCallerNoMarketingConsentTests` `:238` | `test_inbound_lead_created_unconsented_and_uncallable` `:242` | tenant-scoped lead, `voice_consent=False`, `can_call` false |
| #10 | `Scenario10DncPurgeReimportTests` `:259` | `test_full_lifecycle_keeps_number_suppressed` `:263` | archive → purge+suppress → re-import → `can_call` false, reason contains `suppression` |
| #12 | `Scenario12TransferFailFallbackTests` `:287` | `test_no_number_refuses_then_brief_is_filed` `:291` | `temporary_failure` + `do NOT say you are transferring`, `pending_end == {}`; brief `Task` filed with pricing + phone |

**Demos 6, 7, 11 have no class here** — by design: #6 is N/A (no Realtime code in this repo), #7 lives in `test_pipeline.py:116` + `LiveCallHeartbeatTests:502`, #11 lives in `SearchRouterStubTests:2045`.

---

### 2. Coverage map — tested vs. untested

#### Well covered (automated, offline)
Scheduling/slot engine · hold→finalize confirmation gate · double-book + reschedule races · per-tenant policy (workdays/hours/holidays/durations/window/lead-time) · timezone resolution + DST-stable spoken names · cross-tenant isolation (REST + voice path + webhook) · archive/restore/purge/suppression · tool contract + idempotent replay · all six operational tools · handoff TwiML · recording hardening (dedup/MIME/size/sha256/retention/Range) · disposition routing + quiet hours + SMS dedup · Twilio **and** Telnyx delivery webhooks · decision trace · call-quality evaluator (each rule pass **and** fail) · privacy (inbound consent, log redaction, disclosure) · nudge cap · search-router honesty · barge-in repair · Celery dispatch + prod boot guard + worker health.

#### Not covered — verified by grepping `api/tests/` for each module

| Area | Status | Evidence |
|---|---|---|
| **Frontend** | **Zero tests.** CI only runs `tsc` + build (`ci.yml:58`) | no test runner in `frontend/package.json` pipeline |
| **Retell function endpoints** (`/api/functions/check-availability`, `book-appointment`, `appointment-booking`, `send-notification`, `log-callback`, `mark-dnc`) | untested | 0 hits for `functions/` |
| **Retell dialing** (`crm/services/retell.py` `trigger_outbound_call`, `build_dynamic_variables`) | untested | 0 hits for `retell.trigger` |
| **Dialing paths** (`telephony.py`, `telephony_telnyx.py`) | untested | 0 hits for `telephony` |
| **Lead scoring** (`crm/services/lead_score.py` `score_lead`) | untested despite being the CRM's decision engine | 0 hits for `lead_score` / `score_lead` |
| **Google Calendar** (`google_calendar.py` — 2-way sync, Meet links) | untested | 0 hits |
| **Google Sheets** (`sheets_sync.py`) | untested | 0 hits |
| **SSRF guard** (`voice/url_guard.py`) | untested — a security control with no test | 0 hits |
| **Fernet `EncryptedTextField`** (`tenants/fields.py`) | untested | 0 hits |
| **Usage metering / quota gates** (`tenants/usage.py`, `within_call_quota`) | untested — billing limits unenforced by any test | 0 hits |
| **Platform admin console** (`tenants/admin_views.py`) | untested | 0 hits |
| **Auth flows** (signup/login/me) | untested beyond "unauthenticated is rejected" | 0 hits for `auth/signup` |
| **Self-serve manage flow** (`/manage/<token>` verify/slots/reschedule/cancel) | untested | 0 hits for `manage/` |
| **KB ingestion** (`voice/ingest.py`, `voice/extract.py` — PDF/DOCX/website) | untested; only `chunk_text`/`html_to_text` are covered (`:366`) | — |
| **Webhook signature verification** (`verify_retell_webhook`, `verify_twilio_webhook`, `verify_telnyx_webhook` — incl. Ed25519) | **always patched to `True`/`False`** — the real crypto is never executed | `test_pipeline.py:1664,1676,1925,1940,1955,1977,1980`; `test_isolation.py:538,552` |
| **Relay WebSocket handler** (`WS /voice/relay`, setup/prompt/interrupt frames) | untested; only pure helpers `_twiml` `:189` and `_handoff_twiml` `:1338` are | — |
| **S3 recording storage** | env-gated, unproven (`FEATURE_MATRIX.md:87`) | — |
| **Live carrier behavior** | Tier C only (`MANUAL_TEST_GUIDE.md:395-406`) | — |

#### Coverage-quality caveats
- **No coverage measurement anywhere** — no `coverage.py`, no threshold gate, no report in CI.
- `test_rag_search_no_tenant_returns_nothing_or_all` (`test_isolation.py:236`) asserts **nothing** — its body is a `try/except: pass`. It is a placeholder counted among the 171.
- `test_min_lead_days_enforced` `:241` and `test_too_soon_has_distinct_code` `:482` are **conditionally skipped** (`if tomorrow.weekday() < 5`) — on Fri/Sat they silently assert nothing.
- Several tests are **calendar-relative** (`_next_business_slot()` `:34`, `timezone.now() + timedelta(...)`), so the suite's behavior varies by run date — a latent flakiness source.

---

### 3. CI — `.github/workflows/ci.yml`

Single workflow, `name: CI`, added in Phase 5 (`dc1dfa2`). Header comment `:1-5` states the intent: *"every push/PR must pass Django system checks, the migration-consistency check, the full backend test suite … and the frontend type-check + production build. The suite is deliberately offline-safe: no OpenAI key, no carrier credentials, no Redis — eager Celery + SQLite + stubbed embeddings."*

**Triggers** (`:8-12`)
- `push` → branches `main`, `swapnil/**`
- `pull_request` → branch `main`

**Job `backend`** (`:15-41`) — `ubuntu-latest`, `working-directory: backend`
Env (`:20-22`): `DJANGO_DEBUG: "True"` (keeps prod-only SECRET_KEY/Fernet/Celery guards off), `CELERY_ENABLED: "False"` (eager mode).

| Step | Command |
|---|---|
| checkout | `actions/checkout@v4` |
| python | `actions/setup-python@v5`, `python-version: "3.12"`, `cache: pip`, key `backend/requirements.txt` |
| Install dependencies | `pip install -r requirements.txt` |
| Django system checks | `python manage.py check` |
| Migration consistency | `python manage.py makemigrations --check --dry-run` |
| Fresh-database migration run | `python manage.py migrate` with `DATABASE_URL: "sqlite:////tmp/ci.sqlite3"` |
| Backend test suite | `python manage.py test api crm tenants --verbosity 1` |

**Job `frontend`** (`:43-58`) — `ubuntu-latest`, `working-directory: frontend`

| Step | Command |
|---|---|
| checkout | `actions/checkout@v4` |
| node | `actions/setup-node@v4`, `node-version: "20"`, `cache: npm`, key `frontend/package-lock.json` |
| Install dependencies | `npm ci` |
| Type-check + production build | `npm run build` |

**CI gaps:** the two jobs are independent (no `needs:`) and there is no lint, no coverage, no security scan, no Postgres matrix (prod DB is Postgres; CI proves SQLite only), no deploy stage. `FEATURE_MATRIX.md:57` rates P2.7 **partial** for exactly this reason: *"feature flags, canary tenants, and deploy runbooks not built."* The migration-consistency + fresh-migrate steps are also what `FEATURE_MATRIX.md:25` substitutes for a boot-time missing-migration guard.

---

### 4. Phase history

Reconstructed from `git log --oneline --stat -20`, `git log --format="%h|%ad|%s" --date=short`, and the reports. All 18 commits are on `swapnil/v1.2`; only Phase 0 has reached `main` (via PR #1, merge `874e637`). Test counts computed per-commit from git (not quoted).

| Phase | Commit | Date | What shipped | Key files touched |
|---|---|---|---|---|
| **0** (foundation) | `c6625ba` | 2026-07-08 | **first commit** — whole platform baseline: multi-tenant SaaS, 3 voice providers, native calendar, RAG, TCPA gate, React dashboard, 19 tests | 153 files, +19,650: `crm/`, `tenants/`, `voice/`, `api/`, `frontend/`, `CHANGES_*.md`, `RUNBOOK.md`, `BACKEND_ARCHITECTURE.md` |
| **0** | `3545168` | 2026-07-09 | Built-in scheduler (daemon thread / `run_scheduler`), Google Calendar 2-way + Meet links, no-answer lifecycle + auto-retry, Sheets self-service, SPA-aware KB extraction, AI post-call summaries → **24 tests** | `crm/services/scheduler.py` (new), `google_calendar.py` (+178), `crm/management/commands/run_scheduler.py`, `tenants/sheets_views.py`, `voice/rag.py`, `frontend/src/pages/Settings.tsx` (+322), `DAILY_REPORT_2026-07-09.md` |
| **0** | `7ee96f4` | 2026-07-15 | Call recording/playback (Twilio + Telnyx): carrier-side start, webhook + polling backstop, own-storage download, streaming endpoint, dashboard player | `voice/recording.py` (new, 211), `api/views.py`, `crm/migrations/0010_…`, `frontend/src/pages/LeadDetail.tsx` |
| **0** | `64730b5` | 2026-07-15 | Direction-aware agent (no receptionist mode on outbound); live-call stale-sweep protection; Telnyx STT pinned to nova-3 → **28** | `voice/agent.py`, `voice/state.py`, `crm/services/scheduler.py`, `crm/migrations/0011_calllog_direction.py`, `knowledge/agent_prompt_realestate.md` |
| **0** | `02647db` | 2026-07-15 | Type fix: missing `CallLog.direction` in frontend types | `frontend/src/types.ts` (1 line) |
| **0** | `d4c8629` | 2026-07-15 | Business-timezone scheduling + dual-zone spoken times (Dhaka "11 AM" no longer books 1 AM ET) → **33** | `crm/services/scheduling.py`, `voice/agent.py`, `voice/tools.py`, `config/settings.py` |
| **0** | `88cfb09` | 2026-07-15 | Post-call recap SMS with AI summary + meeting time + Meet link → **37** | `voice/postcall.py`, `templates_sms/messages.py`, `crm/migrations/0012_alter_message_kind.py` |
| **0** | `dd3f00e` | 2026-07-15 | Real-carrier voice previews (`VoiceSample` recorded by placing an actual call) + Telnyx voice catalog | `tenants/management/commands/generate_voice_samples.py` (new, 178), `tenants/models.py`, `tenants/voices.py`, `frontend/src/pages/Settings.tsx` |
| **0** | `b5f5c14` | 2026-07-15 | Lead deletion API + audit log + dashboard delete buttons → **41** | `api/views.py`, `api/tests/test_isolation.py`, `frontend/src/pages/{Leads,LeadDetail}.tsx` |
| **0 → main** | `874e637` | 2026-07-15 | **Merge PR #1** `swapnil/v1.2` → `main`; the only merge to `main` | — |
| **1** | `0418757` | 2026-07-15 | **P0 hardening**: tenant isolation in the voice path (real cross-tenant read/write hole), pydantic tool-arg validation, session heartbeat + tiered exact-key/lead-id sweep, Celery enforcement (prod boot guard, `.delay()` dispatch, `/api/health/workers`, Beat schedule) → **63** | `voice/tools.py`, `voice/state.py`, `voice/postcall.py`, `voice/recording.py`, `config/celery.py`, `config/settings.py`, `crm/tasks.py`, `crm/services/scheduler.py`, `api/views.py` |
| **2** | `6665304` | 2026-07-15 | **Scheduling + conversation accuracy (P1.1–P1.5)**: datetime resolver w/ provenance, `SlotHold` hold→read-back→finalize gate, per-tenant policy, ambiguous-date validation; fixed 3 nonexistent Retell-era tool names in the prompt → **96** | `crm/services/datetime_resolver.py` (new), `crm/services/scheduling.py` (+172), `crm/services/booking.py`, `crm/migrations/0013_slothold.py`, `tenants/migrations/0005_…`, `voice/tools.py` (+311) |
| **3** | `0de414e` | 2026-07-15 | **Structured tool contract + operational tools (P1.8–P1.9)**: `ToolResult{status,code,user_message,data}`, per-`tool_call_id` replay cache, six tools (`mark_dnc`/`end_call`/`transfer_call`/`schedule_callback`/`cancel_appointment`/`create_human_followup`) + the real carrier hangup/transfer plumbing → **113** | `voice/tools.py` (+516), `voice/relay_server.py`, `voice/state.py`, `knowledge/agent_prompt_realestate.md` |
| **4** | `fa3556a` | 2026-07-15 | **Recording hardening / lead lifecycle / disposition messaging (P1.10–P1.12)**: dedup+size+MIME+sha256+retention+Range; Delete→archive, restore, typed-confirmation purge, `SuppressedNumber`; disposition-routed SMS + quiet hours + dedup + Twilio delivery webhook → **133** | `voice/recording.py`, `voice/postcall.py`, `api/views.py` (+146), `crm/models.py`, `crm/migrations/0014_…`+`0015_…`, `crm/utils/consent.py`, `frontend/src/pages/LeadDetail.tsx` |
| **5** | `dc1dfa2` | 2026-07-15 | **Observability / evaluation / privacy / CI (P2)**: `CallLog.trace` + `prompt_version`, `CallAnalysis` + 7-rule evaluator (built fresh), PII log redaction, per-tenant recording disclosure, inbound-consent bug fix, **`.github/workflows/ci.yml`**, new regression-scenario file → **154** | `.github/workflows/ci.yml` (new, 58), `crm/services/call_evaluator.py` (new, 193), `crm/utils/log_redaction.py` (new), `crm/migrations/0016_…`, `tenants/migrations/0006_…`, `api/tests/test_regression_scenarios.py` (new, 266) |
| **6** | `ae34001` | 2026-07-15 | **Telnyx SMS delivery webhook** (shared `_apply_sms_status` helper), **coded nudge cap** (`note_hesitation`), **search-router stub** (`lookup_current_info` + pluggable seam) → **166** | `crm/services/web_search.py` (new, 43), `voice/tools.py` (+78), `api/views.py`, `voice/state.py`, `config/settings.py`, `knowledge/agent_prompt_realestate.md` |
| **7** | `e9c9551` | 2026-07-16 | **Verified feature matrix + closed the demo #5 test gap** — re-audit found `agent.apply_interrupt` was called by the relay but never tested → **171** | `docs/FEATURE_MATRIX.md` (new, 92), `api/tests/test_pipeline.py` (+65 → `ApplyInterruptTests`), `api/tests/test_regression_scenarios.py` (+47 → `Scenario05…`) |
| **7** (docs) | `81327dc` | 2026-07-16 | Manual QA test guide, Phases 0–6, in Bengali, per-case steps/data/expected, tiered [A]/[B]/[C] | `docs/MANUAL_TEST_GUIDE.md` (new, 419) |

**Test-count trajectory** (computed per commit): 19 → 24 → 28 → 33 → 37 → 41 → **63** (P1) → **96** (P2) → **113** (P3) → **133** (P4) → **154** (P5) → **166** (P6) → **171** (P7). This exactly matches the per-phase claims in `TODAY_CHANGES_2026-07-15.md:39,47,53,60` ("22 new tests, 63/63" … "35 new/updated tests, 133/133").

**Naming caveat:** "Phase" is overloaded. `FEATURE_MATRIX.md:6` uses Phase 0 = the PR #1 consolidation and Phases 1–7 = the P0/P1/P2 work; `MANUAL_TEST_GUIDE.md:52` uses Phase 0 = "Foundation (recording, direction, scheduling, voice picker, lead delete)". Meanwhile `PROJECT_PROGRESS_REPORT.md:21-25` and `README.md:21-25` describe an **older, unrelated** Phase 1–3 scheme (MVP / multi-tenant conversion / multi-provider voice), and `DAILY_REPORT_2026-07-09.md:22` calls `3545168` *"effectively 'Phase 4'"* under that old scheme. `FEATURE_MATRIX.md:24` says PR #1 contains "8 reviewable commits"; git shows **9** commits in `c6625ba..b5f5c14` (8 if the initial commit is excluded).

---

### 5. Feature matrix summary (`docs/FEATURE_MATRIX.md`)

The proof-of-completion deliverable for P0.1. Statuses defined at `:9-10`: **done** (built + automated tests) · **partial** · **N/A** · **live-verification**.

**Audit corrections** (`:12-18`) — established before work started, and unusually candid:
- The doc's claim "July 13 work exists only locally" was false: it was pushed as `a8131c5` on `origin/swapnil/v-1.1`; the *real* gap was `main` frozen at the first commit.
- P0.2's alleged broken field names / missing `CallAnalysis` / scheduling tenant leaks **did not reproduce** — `CallAnalysis` never existed *in the pre-merge repo* and was built fresh in Phase 5. *(Post-merge: the fork's design is parked in-tree — see banner.)*
- "Dual voice engines (ConversationRelay + OpenAI Realtime)" — **no Realtime code existed in the pre-merge repo**; P1.6/P1.7 were N/A. *(Post-merge: the parked `voice/realtime.py` exists — see banner.)*

**P0 — all 5 done** (`:22-28`): repo sync/proof (PR #1), runtime defects (nothing to restore), tenant auth + tool security (`0418757`), live-call state/stale-sweep (`0418757`), job-queue enforcement (`0418757`).

**P1 — 10 done, 2 N/A** (`:32-45`): P1.1 datetime resolver · P1.2 persistent preferences · P1.3 hold→read-back→finalize · P1.4 per-tenant policy + safe reschedule · P1.5 ambiguous-date + repair · **P1.6/P1.7 N/A** (Realtime lived in the fork repo — since merged and parked in-tree; text-mode barge-in *is* covered) · P1.8 structured idempotent tools · P1.9 operational tools · **P1.10 done but S3 = live-verification** · P1.11 archive/restore/purge · P1.12 disposition routing.

**P2 — 5 done, 3 partial** (`:49-58`):
| Item | Status | Why |
|---|---|---|
| P2.1 Question router / verified answers | **partial** | KB-first routing + honest-refusal seam built; **no real search provider chosen/wired** |
| P2.2 Conversation planner / adaptive style | **partial** | only the one codeable rule (one-nudge cap) enforced; tone/pacing/framing remain prompt-level **by design** |
| P2.3 Human handoff + brief | done | |
| P2.4 Observability / decision trace | done | |
| P2.5 Call-quality evaluator | done | *"built fresh — never existed to 'repair'"* |
| P2.6 Regression / certification suite | **done (automated half)** | 10 of 12 demos automated; real-phone pack needs live carriers |
| P2.7 CI/CD + release safety | **partial** | CI gates every push+PR; **feature flags, canary tenants, deploy runbooks not built** |
| P2.8 Privacy / retention / compliance | done (core) | |

**The 12 demonstrations** (`:62-75`): 10 done, #6 N/A (no Realtime), #11 partial (honest-refusal proven; live search needs a provider). #1 and #7 are marked "done (live-call/deploy-restart half = manual QA)".

**Four real bugs found and fixed that the source doc never mentioned** (`:77-82`):
1. Prompt instructed the model to call **3 tool names that don't exist** — every such call would have failed (`6665304`).
2. A mid-call DNC had `status="dnc"` **stomped back** to a sales status by post-call scoring, and could still receive the recap SMS (`fa3556a`).
3. Unknown inbound callers were **auto-granted `voice_consent=True`** — outbound-marketing consent merely from calling in (`dc1dfa2`).
4. Rescheduling near an appointment's own time failed its own conflict check (`6665304`).

---

### 6. Known gaps / TODOs

**Explicitly flagged in `docs/FEATURE_MATRIX.md:84-90` ("Remaining work — honest list")**
- **Live-carrier verification**: Telnyx `<Connect action>` end/transfer handoff; the 10-call real-phone certification pack; Telnyx delivery-webhook portal setup; recording flow on a public deployment.
- **S3 recording storage** — env-gated config exists, unproven against a real bucket (needs `pip install django-storages[s3]` + `RECORDINGS_S3_BUCKET`).
- **Web-search provider** for `lookup_current_info` — seam built and tested; provider not chosen.
- **P2.7 second half** — feature flags, canary tenants, deploy/rollback runbooks.
- **Realtime speech-to-speech** (P1.6/P1.7) — the fork's implementation is now parked in-tree (`voice/realtime.py`, unrouted; adoption is Phase 3).

**Stubbed in code — `backend/crm/services/web_search.py`**
`_search_impl()` `:35-43` raises `NotImplementedError("WEB_SEARCH_API_KEY is set but no search provider is wired up yet…")`, marked `# pragma: no cover - no provider wired yet`. The design is deliberate and self-documenting: `search()` `:22` returns `None` when unconfigured so the tool answers honestly rather than fabricating; `is_configured()` `:18` exists specifically so *"that follow-up [can] never be silently skipped once a key IS set"* `:39`. `MANUAL_TEST_GUIDE.md:391` confirms the honest-refusal is the **expected** QA outcome today.

**Open risks raised in `DAILY_REPORT_2026-07-09.md:64-71` — no evidence any were fixed or tested**
2. **Retry silently dropped outside the calling window** `:67` — `_run_due_retries` clears `next_retry_at` *before* dialing; a 7 PM no-answer retrying at 9 PM is blocked by the window guard and the lead is *"stranded until manual action."*
3. **Multi-worker duplication** `:68` — the scheduler starts per relay process with a per-process idempotence guard; the `Message`-row reminder check has a **check-then-send race**. Also flagged in `PROJECT_PROGRESS_REPORT.md:171` (in-memory session state per uvicorn worker).
4. **Meet-link creation is synchronous inside the live call** `:69` — a slow Google response adds dead air while the caller waits.
5. **Per-tenant OAuth switch invalidates existing tokens** `:70` — plus the `calendar.readonly` → `calendar.events` scope upgrade requires already-connected accounts to reconnect (`:38`).

**Documentation defects found in this review**
- **`README.md` and `PROJECT_PROGRESS_REPORT.md` are a broken pair.** `README.md` is 95 lines and ends mid-sentence at `:96` — literally `own agent` with no newline; `PROJECT_PROGRESS_REPORT.md:1` *begins* mid-sentence with ` on:`. This is an interrupted move of the report into the README. It was diagnosed as **risk #1** in `DAILY_REPORT_2026-07-09.md:66` on 2026-07-09 (*"This looks like an interrupted move of the report into the README"*), the recommended next step was *"repair the two doc files"* `:77` — and **it is still unrepaired today (2026-07-17)**, eight days and seven phases later.
- **Dead doc links.** `TODAY_CHANGES_2026-07-15.md:4` links to `CODEBASE_AUDIT_2026-07-13.md` and `TODAY_BUILD_PLAN.md`. Neither file exists in the repo.
- **Stale test counts.** `RUNBOOK.md:106` says *"19 pass"*; `PROJECT_PROGRESS_REPORT.md:120,129` says *"19 tests pass"*. Actual: 171.
- **Stale architecture doc.** `backend/BACKEND_ARCHITECTURE.md:357` is dated 2026-06-22 and still describes *"Seven models"* `:84`, *"two interchangeable voice brains"* `:19`, and migrations only through `0004` `:109` — versus 21 models / 3 providers / migration `0016` today. Its endpoint reference `:315-329` predates every Phase 1–7 route.
- **Changelog file corruption.** `CHANGES_NOTE.md:223-224` and `CHANGES_2026-06-24.md:187` end with stray XML-ish tags (`</content>`, `</invoke>`) — generation artifacts committed as-is.
- **Venv path disagreement.** `RUNBOOK.md:50` uses `backend/.venv`; `MANUAL_TEST_GUIDE.md:17` uses `backend\venv`. **Both directories exist on disk** — I ran the suite with `venv/`.
- `TODAY_CHANGES_2026-07-15.md` stops at Phase 4 (`:62-64` "Net testing state … 133") and was never extended for Phases 5–7.

**Structural gaps not flagged by any doc** (from §2): zero frontend tests; no coverage measurement; webhook signature verification never exercised (always patched); the relay WebSocket handler, lead scoring, quota enforcement, and the SSRF guard have no tests at all; `test_isolation.py:236` asserts nothing; two tests self-skip on weekends.

---

### 7. Runbook summary — running the stack locally

Sources: `RUNBOOK.md` (authoritative, 119 lines), `MANUAL_TEST_GUIDE.md:13-48`, `backend/BACKEND_ARCHITECTURE.md:333-349`, `PROJECT_PROGRESS_REPORT.md:30-38`.

#### Services & ports

| Process | Port | Role | Mandatory? |
|---|---|---|---|
| **Django (DRF + admin CRM)** | **8000** | REST API, dashboard backend, Telnyx/Twilio/Retell webhooks | **Yes** |
| **FastAPI relay** (`voice.relay_server:app`) | **8001** | Carrier ⇄ OpenAI bridge; calls `django.setup()` and shares the ORM — no HTTP self-calls | Self-hosted voice only |
| **React dev server (Vite)** | **5173** | Dashboard SPA | Dev UI |
| **Celery worker + beat** | — | Retries/reminders/sheet-sync; runs **eagerly inline** when `CELERY_ENABLED=False` (dev default) | Optional in dev, **required in prod** (boot guard) |
| **ngrok tunnels ×2** | → 8001, 8000 | Public HTTPS for carrier callbacks | Live calls only |

Both server processes share **one database** (SQLite dev / Postgres prod).

#### 1. Prerequisites (`RUNBOOK.md:10-15`)
Python venv at `backend/.venv`; Node modules at `frontend/node_modules`; an **OpenAI API key**; a carrier account (**Telnyx** TeXML app + number, *or* **Twilio** number); **ngrok** or any public HTTPS tunnel.

#### 2. Configure `backend/.env` (`RUNBOOK.md:19-41`)
Copy `backend/.env.example` → `backend/.env`. Minimum for a live call:
```bash
OPENAI_API_KEY=sk-...
VOICE_PROVIDER=telnyx           # or: twilio
VOICE_PUBLIC_BASE=https://<relay-ngrok-id>.ngrok-free.app   # the :8001 tunnel (https)
PUBLIC_BASE_URL=https://<api-ngrok-id>.ngrok-free.app        # the :8000 tunnel (https)

# Telnyx path
TELNYX_API_KEY=...
TELNYX_FROM_NUMBER=+1XXXXXXXXXX
TELNYX_TEXML_APP_ID=...          # TeXML Application id
TELNYX_PUBLIC_KEY=...            # base64 Ed25519 key for webhook verification

# Twilio path (or set per-tenant in Settings → Telephony)
TWILIO_ACCOUNT_SID=...
TWILIO_AUTH_TOKEN=...
TWILIO_FROM_NUMBER=+1XXXXXXXXXX

SCRIPT_MODEL=                    # optional; blank → uses OPENAI_MODEL
```
> `RUNBOOK.md:43-44`: secrets fail-open **only** in `DJANGO_DEBUG=True` with no secret set; in production unsigned webhooks are rejected.

#### 3. Start the services — 4 terminals (`RUNBOOK.md:48-62`)
```bash
# 1) Django API (port 8000)
cd backend && ./.venv/Scripts/python.exe manage.py migrate
./.venv/Scripts/python.exe manage.py runserver 0.0.0.0:8000

# 2) FastAPI relay (port 8001) — the live text↔LLM↔tools loop
cd backend && ./.venv/Scripts/uvicorn.exe voice.relay_server:app --port 8001

# 3) Frontend dashboard (port 5173)
cd frontend && npm run dev

# 4) Public tunnels — expose BOTH ports
ngrok http 8001     # → VOICE_PUBLIC_BASE  (TwiML/TeXML + /voice/relay)
ngrok http 8000     # → PUBLIC_BASE_URL    (/api/webhooks/telnyx, status)
```
**Sanity checks** (`:64-65`): `https://<relay-ngrok>/voice/health` → `{"status":"ok","wss":"wss://…/voice/relay"}`; the dashboard top bar shows a green **Live · Telnyx/Twilio** pill.

#### 4. Point the carrier at us (`RUNBOOK.md:69-73`)
- **Telnyx** — create a **TeXML Application**, set its Voice webhook to `https://<api-ngrok>/api/webhooks/telnyx`, assign the number to the app, put the app id in `TELNYX_TEXML_APP_ID`. Outbound fetches TeXML from `VOICE_PUBLIC_BASE/voice/twiml` automatically.
- **Twilio** — outbound sets the TwiML URL automatically; no number webhook needed. For inbound, point the number's Voice webhook at the same URL.

#### 5. Place the test call (`RUNBOOK.md:77-84`)
- **Dashboard:** create/open a lead (with `voice_consent`), optionally **Generate** the pre-call script, click **Call now**; **or**
- **CLI:** `cd backend && ./.venv/Scripts/python.exe manage.py test_call --tenant-slug <slug> --phone +1XXXXXXXXXX`

Flow (`:87-96`): dialer snapshots the pre-call script onto `CallLog` → `/voice/twiml` → `<ConversationRelay>` → `wss://…/voice/relay` → per-utterance STT → `agent.respond` (OpenAI + tools) → TTS → booking is atomic + locked → on hangup `voice/postcall.save_call` writes to the **same** `CallLog` row (matched by `provider:call_sid`).

#### Other commands

| Purpose | Command | Source |
|---|---|---|
| Full test suite | `python manage.py test api crm tenants` → `Ran 171 tests … OK` | `MANUAL_TEST_GUIDE.md:56,413` |
| Demo scenarios only | `python manage.py test api.tests.test_regression_scenarios` → 10 tests | `:414` |
| Django config check | `python manage.py check` | `:415` |
| Migration drift | `python manage.py makemigrations --check --dry-run` | `:416` |
| Frontend build | `cd frontend && npm run build` | `:417` |
| Build the RAG store | `python manage.py ingest_knowledge [--website]` | `BACKEND_ARCHITECTURE.md:345` |
| Import Sheet leads | `python manage.py sync_sheets` | `BACKEND_ARCHITECTURE.md:312` |
| Standalone scheduler | `python manage.py run_scheduler [--once]` | `DAILY_REPORT_2026-07-09.md:29` |
| Voice samples | `python manage.py generate_voice_samples` | commit `dd3f00e` |
| QA account | `POST /api/auth/signup {email, password, business_name}` → 201 + `access` + `tenant.slug` | `MANUAL_TEST_GUIDE.md:32-36` |
| QA lead | `POST /api/leads/intake {tenant: <slug>, phone, voice_consent, sms_consent}` → 201 | `:42-46` |

**Zero-credential path** (`PROJECT_PROGRESS_REPORT.md:144-146`): intake → dedupe → CRM → scoring → native-calendar booking → dashboard all work locally; curl the webhook to simulate a post-call. Per `MANUAL_TEST_GUIDE.md:27`, ~90% of manual tests run without Twilio/Telnyx — only `OPENAI_API_KEY` is needed for the sandbox chat tests. Real voice needs a carrier + OpenAI + tunnel; SMS needs Twilio + A2P; email needs SMTP (console backend in dev); RAG needs an embeddings key; Sheets/Calendar need Google service-account creds.
