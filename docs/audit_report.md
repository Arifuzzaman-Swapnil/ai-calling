# AI Calling System — Codebase Audit & Improvement Plan

This report provides a comprehensive audit of the **AI Calling System** codebase (checked out on branch `swapnil/v-1.0`). It outlines the system’s architecture, core capabilities (what it is doing), identified issues/gaps, and concrete, actionable recommendations for improvement and production hardening.

---

## 1. Core System Capabilities (What it is Doing)

The platform is a **multi-tenant, multi-provider SaaS platform** that automates real-estate lead outreach, qualification, booking, and post-call CRM logging using AI voice agents. The core components include:

### ⚙️ 1. Runtime Topology
*   **Django REST Framework Backend (Port 8000)**: Serves as the system of record (CRM), hosts API webhooks (Twilio/Telnyx/Retell), serves the frontend dashboard, and manages Google Sheet imports.
*   **FastAPI WebSocket Relay (Port 8001)**: The self-hosted voice runtime bridging carriers' text-based WebSockets (`ConversationRelay` protocol) to the OpenAI chat completions API in real time. It imports the Django ORM directly (`django.setup()`) to access configurations, RAG, and tools with zero HTTP overhead.
*   **Built-in DB-Driven Scheduler**: A daemon thread running inside FastAPI (or via a separate Django command) that polls SQLite/Postgres every 60s for:
    *   **Stale-call sweep**: Detects calls that hung up or never answered before connection and schedules retries.
    *   **Auto-retry dialing**: Re-dials no-answer leads (2-hour delay, max 3 attempts).
    *   **30-minute reminders**: Sends SMS/email notifications for upcoming appointments.
    *   **Google Sheet polling**: Pulls new lead rows every 5 minutes.

### 📞 2. Telephony & Multi-Provider Support
*   **Twilio Path**: Places outbound calls and receives inbound calls using Twilio’s `<Connect><ConversationRelay>` elements.
*   **Telnyx Path**: Places outbound calls using Telnyx TeXML (`/v2/texml/calls/{app_id}`) pointing to our TwiML/TeXML views. Verifies inbound webhooks using Ed25519 signatures.
*   **Retell AI Path**: Integration with Retell's managed cloud voice agent via custom REST functions (`/api/functions/*`) and webhook handlers.

### 🧠 3. Voice Agent Brain & Tool Orchestration
*   **Context Injection**: The agent prompt (`knowledge/agent_prompt_realestate.md`) is injected with dynamic placeholders, returning-caller context (last call summary + next appointment), calendar context (upcoming weekdays), and pre-call AI-generated script guides.
*   **OpenAI Function Calling (Tools)**:
    *   `check_availability`: Scrapes free slots within local working hours, offering only 2 options.
    *   `book_appointment` & `confirm_booking`: Saves bookings conflict-safely and sends SMS/emails.
    *   `reschedule_appointment`: Reschedules bookings for returning callers.
    *   `lookup_info`: Searches the local knowledge base using RAG.
    *   `send_notification`: Records call summary notes.
*   **Barge-in / Talk-over Handling**: Trims assistant utterances in the LLM's history to match exactly what the caller heard when the caller interrupts the agent mid-sentence.
*   **Post-Call Scoring & CRM Logging**: Records transcripts, lead status (e.g. `nurture`, `booked`), disposition (e.g. `voicemail`, `requested_callback`), and generates a short AI call summary.

### 🏢 4. Multi-Tenant SaaS Isolation
*   **Tenancy Model**: Isolates leads, calls, configurations, and RAG data.
*   **Billing & Usage Metering**: Enforces plans (`free`, `starter`, `pro`) with monthly call-minute and SMS limits.
*   **Encrypted Secrets**: Uses `cryptography` (Fernet) to encrypt Twilio tokens, Google service account keys, and other credentials at rest.
*   **Platform Admin Console**: Allows platform admins to view audit feeds, manage tenants, suspend accounts, and configure global API keys.

### 📚 5. Knowledge Base (RAG)
*   **SPA-Aware Web Crawling**: Extracts text, page titles, descriptions, and JSON-LD structured data (often the only data present in Single Page Apps).
*   **Cosine Similarity Search**: Computes embeddings (`text-embedding-3-small`) and ranks chunks using in-Python cosine similarity over SQLite/Postgres.

---

## 2. Critical Audit Findings & Risks

During our deep audit of the code, we identified several structural risks and bugs:

### 🐛 1. Retry Silent Drop Bug (Outside Calling Window)
*   **Location**: [crm/services/scheduler.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L95-L111)
*   **Details**: When the scheduler runs a due retry, it sets `lead.next_retry_at = None` *before* trying to place the call. It then calls `trigger_outbound_call()`.
*   **Issue**: If the local calling hours guard (e.g., after 8 PM) blocks the call, `trigger_outbound_call()` returns `{"started": False, "reason": "outside calling window"}` without throwing an exception. Because `next_retry_at` is already `None` and no exception is raised, the lead is permanently stranded and will never be retried.

### ⚠️ 2. Truncated / Corrupted Documentation
*   **Location**: [PROJECT_PROGRESS_REPORT.md](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/PROJECT_PROGRESS_REPORT.md) & [README.md](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/README.md)
*   **Details**: The latest commit contains an interrupted doc-move operation. 
    *   `PROJECT_PROGRESS_REPORT.md` is missing its top 96 lines and starts mid-sentence.
    *   `README.md` is truncated mid-sentence inside Phase 2 ("...and run their own agent").

### 🚦 3. Synchronous Google Calendar Meet-Link Creation
*   **Location**: [crm/services/google_calendar.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/google_calendar.py) & [voice/tools.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/tools.py#L208-L242)
*   **Details**: When the agent books an appointment, it triggers `booking.book_for_lead()`, which calls `notify_booking()` (under `crm/tasks.py`) synchronously.
*   **Issue**: `notify_booking()` executes Google Calendar OAuth and API requests to create the event and Meet link while the caller is still waiting on the line. If the Google API responds slowly (which is common), it adds several seconds of dead-air latency to the live call, degrading user experience.

### 🌐 4. Missing Per-Tenant Telnyx Configuration UI & Fields
*   **Location**: [tenants/models.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/models.py#L60-L107), [tenants/config_views.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/config_views.py), & [Settings.tsx](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/frontend/src/pages/Settings.tsx)
*   **Details**: The backend voice tenancy module (`voice/tenancy.py`) has placeholder code to read per-tenant Telnyx keys from `TenantConfig` (`getattr(cfg, "telnyx_api_key", "")` etc.). However, these fields are **not** present on the `TenantConfig` model, and there is no UI component in the dashboard to let tenants input their own Telnyx credentials. The system is currently forced to fall back on global platform env vars for Telnyx.

### 🏎️ 5. Multi-Worker Scheduler Double-Send Race Condition
*   **Location**: [crm/services/scheduler.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L189-L210)
*   **Details**: The scheduler locks execution per-process (`threading.Lock()`).
*   **Issue**: If Uvicorn runs with multiple workers, or if `manage.py run_scheduler` runs concurrently with the FastAPI relay daemon, they will execute scheduler passes simultaneously. This creates a check-then-send race condition, resulting in duplicate appointment reminders and lead dials.

---

## 3. Actionable Improvements & Recommendations

Here is the proposed implementation plan to resolve these findings:

```mermaid
graph TD
    A[Audit Findings] --> B[Fix Doc Corruption]
    A --> C[Fix Scheduler Retry Bug]
    A --> D[Optimize Meet-Link Call Latency]
    A --> E[Implement Per-Tenant Telnyx UI]
    A --> F[Scheduler Multi-Worker Safety]
    
    C --> C1[Re-schedule rather than drop if blocked by calling window]
    D --> D1[Defer Google API requests to background thread/queue]
    E --> E1[Add fields to TenantConfig & migrations + settings page]
    F --> F1[Use Redis/DB locks for Scheduler checks]
```

### 1. Fix the Scheduler Retry Window Bug
Modify `_run_due_retries` in `backend/crm/services/scheduler.py` to inspect the dialing result. If the call failed to start due to calling window restrictions, reschedule it for the next day's starting hour, instead of clearing the retry timer and stranding the lead.

### 2. Make Google Calendar Invokes Asynchronous
Defer the slow Google Calendar API and Meet-link creation to a background thread or celery queue, so it never blocks the WebSocket relay's main threat loop. This removes 2-5 seconds of potential dead-air from the middle of the call.

### 3. Implement Per-Tenant Telnyx Telephony
*   Add `telnyx_api_key` (encrypted), `telnyx_from_number`, `telnyx_texml_app_id` and `telnyx_tts_voice` fields to the `TenantConfig` model.
*   Generate and apply the database migrations.
*   Expose these fields in the `telephony_settings` API serializer.
*   Add a "Telnyx Credentials" form to `Settings.tsx` in the frontend dashboard, allowing SaaS tenants to use Telnyx as their custom voice provider.

### 4. Restore Corrupted Documents
*   Restore `PROJECT_PROGRESS_REPORT.md` to its full 212-line history.
*   Update `README.md` to be a clean, standard developer readme rather than a duplicated progress report.

---

## 4. Summary of Improvements List

| Area | Difficulty | Impact | Rationale / Mitigation |
|---|---|---|---|
| **Scheduler Retry Fix** | 🟢 Low | 🔴 High | Prevents leads from getting stuck permanently when scheduled dials fall outside the permitted calling window. |
| **Doc Restoration** | 🟢 Low | 🟡 Medium | Restores system documentation integrity and provides correct onboarding context. |
| **Google Calendar Deferral** | 🟡 Medium | 🔴 High | Removes call dead-air when booking. Moves API fetches to an async background worker. |
| **Per-tenant Telnyx UI** | 🟡 Medium | 🔴 High | Completes the multi-tenant SaaS telephony capability by letting clients choose and configure Telnyx directly. |
| **Scheduler Redis Lock** | 🟡 Medium | 🟡 Medium | Required if scaling out beyond 1 server worker to prevent double-dialing. |
