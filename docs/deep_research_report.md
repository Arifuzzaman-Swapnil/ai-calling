# AI Calling System — Deep Research Report
## What's Done · What's Missing · What Needs Finetuning

> **Branch:** `swapnil/v-1.0` · **Generated:** July 2026

---

## 1. Completed Features (What You Have)

### 1.1 Voice Agent & Telephony ✅

| Capability | Status | Key Files |
|---|---|---|
| OpenAI-powered voice agent (gpt-4o-mini) with tool-calling | ✅ Done | [agent.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/agent.py) |
| WebSocket relay (FastAPI + Twilio ConversationRelay) | ✅ Done | [relay_server.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/relay_server.py) |
| Twilio outbound dialing with per-tenant credentials | ✅ Done | [telephony.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/telephony.py) |
| Telnyx as alternate telephony provider | ✅ Done | [telephony_telnyx.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/telephony_telnyx.py) |
| Retell AI legacy path (3rd provider) | ✅ Done | [retell.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/retell.py) |
| Barge-in / interrupt handling | ✅ Done | [agent.py#L345-L371](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/agent.py#L345-L371) |
| Per-tenant TTS voice selection | ✅ Done | [tenancy.py#L67-L71](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/tenancy.py#L67-L71) |
| LLM token metering per call | ✅ Done | [agent.py#L274-L289](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/agent.py#L274-L289) |
| Transfer-to-human (primary + fallback number) | ✅ Done | Agent prompt + relay server |

### 1.2 CRM & Lead Management ✅

| Capability | Status | Key Files |
|---|---|---|
| Lead intake with phone normalization + timezone inference | ✅ Done | [views.py#L108-L161](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/views.py#L108-L161) |
| 24-hour duplicate guard | ✅ Done | [dedupe.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/utils/dedupe.py) |
| Lead scoring (rule-based: hot/warm/nurture/unqualified) | ✅ Done | [lead_score.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/lead_score.py) |
| Disposition mapping (booked/no-answer/callback/DNC/etc.) | ✅ Done | Models + lead_score.py |
| Consent gating (voice / SMS / email) with TCPA compliance | ✅ Done | [consent.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/utils/consent.py) |
| DNC (do-not-contact) suppression from calls, SMS STOP keyword | ✅ Done | consent.py + views.py |
| Calling-window enforcement (8am-9pm lead-local) | ✅ Done | [hours.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/utils/hours.py) |
| Structured field extraction post-call (timeline, budget, etc.) | ✅ Done | [views.py#L292-L306](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/views.py#L292-L306) |
| AI post-call summary generation | ✅ Done | [postcall.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/postcall.py) |

### 1.3 Scheduling & Calendar ✅

| Capability | Status | Key Files |
|---|---|---|
| Native scheduling engine (replaces Cal.com) | ✅ Done | [scheduling.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduling.py) |
| Double-book prevention with `select_for_update` | ✅ Done | [scheduling.py#L186-L200](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduling.py#L186-L200) |
| 7 event types (buyer/seller/rental/investor/mortgage/foreclosure/general) | ✅ Done | Models + scheduling.py |
| Time-off / day-off blocks availability | ✅ Done | scheduling.py + TimeOff model |
| Google Calendar OAuth integration (read + write + Meet links) | ✅ Done | [google_calendar.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/google_calendar.py) |
| Self-serve reschedule/cancel (public token-gated page) | ✅ Done | [views.py#L884-L992](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/views.py#L884-L992) |
| Unified calendar feed (appointments + tasks + day-offs + Google events) | ✅ Done | [views.py#L1121-L1207](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/views.py#L1121-L1207) |
| Voice-agent reschedule tool for returning callers | ✅ Done | [tools.py#L244-L280](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/tools.py#L244-L280) |

### 1.4 Messaging ✅

| Capability | Status | Key Files |
|---|---|---|
| Twilio SMS (confirmation / reminder / follow-up / no-answer) | ✅ Done | [twilio_sms.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/twilio_sms.py) |
| Email via Django `send_mail` (6 templates) | ✅ Done | [emails.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/emails.py) |
| 30-minute pre-appointment reminder (scheduler-driven) | ✅ Done | [scheduler.py#L114-L149](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L114-L149) |
| Consent-gated + quota-gated outbound messaging | ✅ Done | [tasks.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/tasks.py) |
| SMS STOP/UNSUBSCRIBE keyword handling | ✅ Done | [views.py#L693-L695](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/views.py#L693-L695) |

### 1.5 Knowledge Base & RAG ✅

| Capability | Status | Key Files |
|---|---|---|
| OpenAI embeddings + pure-Python cosine similarity search | ✅ Done | [rag.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/rag.py) |
| Text chunking with overlap + junk filter | ✅ Done | [rag.py#L44-L77](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/rag.py#L44-L77) |
| Website crawl + HTML→text (with JSON-LD, meta extraction) | ✅ Done | [extract.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/extract.py) |
| PDF / DOCX / Markdown file ingestion | ✅ Done | [extract.py#L60-L97](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/extract.py#L60-L97) |
| File magic-byte validation (anti-rename attack) | ✅ Done | [extract.py#L31-L57](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/extract.py#L31-L57) |
| SSRF protection for URL ingestion | ✅ Done | [url_guard.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/url_guard.py) |
| `lookup_info` tool for live RAG during calls | ✅ Done | [tools.py#L306-L314](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/tools.py#L306-L314) |
| Inline KB facts in system prompt (bypasses min-score) | ✅ Done | [agent.py#L146-L171](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/agent.py#L146-L171) |

### 1.6 Pre-Call AI Script ✅

| Capability | Status | Key Files |
|---|---|---|
| AI-generated per-lead call plan (opening/goals/questions/objections/talking points) | ✅ Done | [script.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/script.py) |
| Dashboard view/edit/regenerate + API | ✅ Done | [views.py#L767-L803](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/views.py#L767-L803) |
| Snapshot on CallLog at dial time (immutable record) | ✅ Done | [telephony.py#L63-L68](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/telephony.py#L63-L68) |
| Graceful fallback to generic script if generation fails | ✅ Done | [script.py#L94-L114](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/script.py#L94-L114) |

### 1.7 Multi-Tenancy & SaaS Infrastructure ✅

| Capability | Status | Key Files |
|---|---|---|
| Tenant model (owner, slug, status) | ✅ Done | [tenants/models.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/models.py) |
| TenantConfig (agent prompt, voice, Twilio creds, timezone) | ✅ Done | [tenants/models.py#L60-L106](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/models.py#L60-L106) |
| Subscription + Plan limits (Free/Starter/Pro) | ✅ Done | [tenants/models.py#L147-L183](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/models.py#L147-L183) |
| Usage metering (calls, SMS, email, LLM tokens, embeddings) | ✅ Done | [usage.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/usage.py) |
| Call-minute + SMS quota gates | ✅ Done | [usage.py#L59-L93](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/usage.py#L59-L93) |
| Audit logging (security-relevant actions) | ✅ Done | [audit.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/audit.py) |
| Encrypted credential storage (EncryptedTextField) | ✅ Done | [fields.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/fields.py) |
| Platform-level OpenAI key management | ✅ Done | [PlatformSetting](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/models.py#L233-L247) |
| Google Sheets auto-import (lead source) | ✅ Done | [sheets_sync.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/sheets_sync.py) |

### 1.8 Frontend Dashboard ✅

| Page | Status |
|---|---|
| Login / Signup | ✅ Done |
| Overview (metrics) | ✅ Done |
| Leads list (filter/search/paginate) | ✅ Done |
| Lead detail (full record + timeline + call/message history) | ✅ Done |
| Appointments (upcoming/past) | ✅ Done |
| Calendar (unified grid with tasks, day-offs, Google events) | ✅ Done |
| Settings (Agent / Telephony / Google Calendar / Sheets / KB) | ✅ Done |
| Test Agent (in-browser text chat simulation) | ✅ Done |
| Self-serve Manage Appointment (public) | ✅ Done |
| Public Lead Form (embeddable) | ✅ Done |
| Admin panel (staff-only: tenants, audit log, OpenAI key) | ✅ Done |

### 1.9 Automation & Scheduler ✅

| Job | Status | Key File |
|---|---|---|
| Stale-call sweep (no-answer detection) | ✅ Done | [scheduler.py#L67-L79](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L67-L79) |
| Auto-retry (2h delay, max 2 retries) | ✅ Done | [scheduler.py#L95-L111](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L95-L111) |
| 30-min appointment reminders | ✅ Done | [scheduler.py#L114-L149](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L114-L149) |
| Google Sheets periodic sync | ✅ Done | [scheduler.py#L152-L159](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L152-L159) |

---

## 2. Critical Bugs to Fix Now 🐛

### 🔴 Bug 1: Scheduler Retry Drops Calls Silently

**Location:** [retell.py#L47-L66](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/retell.py#L47-L66) → [scheduler.py#L95-L111](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L95-L111)

**Problem:** `trigger_outbound_call` silently returns `{"started": False}` when a lead is outside the calling window, but the scheduler's `_run_due_retries` clears `next_retry_at` *before* checking the result. If the retry fires at 10pm, the lead is permanently dropped — no re-queue, no fallback SMS.

**Fix:**
```python
# In _run_due_retries:
result = trigger_outbound_call(lead, call_type="follow-up")
if not result["started"] and result.get("reason", "").startswith("outside"):
    # Re-queue for next morning
    lead.next_retry_at = _next_morning(now, lead.timezone)
    lead.save(update_fields=["next_retry_at", "updated_at"])
```

### 🔴 Bug 2: Google Calendar Push Runs Synchronously in Voice Agent Path

**Location:** [tasks.py#L65-L89](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/tasks.py#L65-L89) → `notify_booking()` → `google_calendar.create_meet_event()`

**Problem:** `notify_booking` is called from `_book_appointment` in the voice tools, which runs synchronously inside the relay's thread pool. The Google Calendar API call (create Meet event + sync) adds 1-3 seconds of latency **during the live call**, causing dead air while the agent waits.

**Fix:** Move the Google Calendar push to a `@shared_task` (Celery) or a fire-and-forget thread:
```python
def notify_booking(appointment, ...):
    # Push to background — never block the voice loop
    _google_push_async.delay(appointment.id, email_kind)
    # SMS + email messaging continues synchronously (they're fast)
```

### 🟡 Bug 3: Missing Per-Tenant Telnyx Config Fields in TenantConfig Model

**Location:** [tenancy.py#L96-L110](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/tenancy.py#L96-L110)

**Problem:** `telnyx_creds()` reads `cfg.telnyx_api_key` and `cfg.telnyx_from_number` via `getattr`, but these fields **don't exist** on the `TenantConfig` model. The code silently falls back to global settings — but it means **no tenant can have their own Telnyx credentials**, breaking multi-tenant Telnyx deployments.

**Fix:** Add 3 fields to `TenantConfig`:
```python
telnyx_api_key = EncryptedTextField(blank=True, default="")
telnyx_from_number = models.CharField(max_length=32, blank=True)
telnyx_texml_app_id = models.CharField(max_length=80, blank=True)
```

---

## 3. Missing Features to Add 🚧

### 3.1 High Priority (Ship-Blocking)

#### ❌ 24-Hour Appointment Reminder
The 30-minute reminder is implemented ([scheduler.py#L114](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L114)), but the email template for `_reminder_24h` exists in [emails.py#L51](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/emails.py#L51) and is **never triggered**. No scheduler job sends 24h reminders.

> **Action:** Add a `_send_24h_reminders(now)` job to the scheduler that mirrors `_send_30min_reminders` with a 24h window and `Message.Kind.REMINDER_24H` as the idempotency guard.

#### ❌ Stripe Billing Integration
The `Subscription` model has `stripe_customer_id` and `stripe_subscription_id` fields ([models.py#L170-L171](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/tenants/models.py#L170-L171)), but no Stripe webhook handler or checkout flow exists. Plans are set manually.

> **Action:** Wire up Stripe Checkout + webhooks (subscription.created/updated/deleted) to automate plan changes and enforce billing.

#### ❌ Password Reset / Forgot Password
The auth system has login and signup but **no password reset flow**. The frontend has no "Forgot password?" link.

> **Action:** Add `POST /api/auth/reset-password` (sends email with token) and `POST /api/auth/reset-password/confirm`.

#### ❌ Production WSGI/ASGI Deployment Config
No `Dockerfile`, no `docker-compose.yml`, no Gunicorn/Uvicorn config. The `RUNBOOK.md` describes manual steps but there's no reproducible deployment artifact.

> **Action:** Create a `Dockerfile` (multi-stage) + `docker-compose.yml` (Django + FastAPI relay + Postgres + Redis + Celery worker + nginx).

### 3.2 Medium Priority (Post-Launch)

#### ❌ Webhook Signature Verification for Retell
The `verify_retell_webhook()` function exists in [api/auth.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/auth.py) but many implementations are stubs that **always return True** in dev mode. The Retell webhook needs proper HMAC verification using the Retell signing secret.

#### ❌ CSV/Excel Lead Export
No bulk export capability. The Leads page shows data but there's no download button for CSV/Excel.

> **Action:** Add `GET /api/leads/export?format=csv` that streams a CSV with all lead fields.

#### ❌ Webhook for External CRM Integration
No outgoing webhooks. When a lead status changes or an appointment is booked, there's no way to push that event to Zapier/HubSpot/Salesforce.

> **Action:** Add a `TenantWebhook` model (URL + events + secret) and fire POST requests on key events.

#### ❌ Voicemail Detection
The stale-call sweep ([scheduler.py#L67](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L67)) treats every unanswered call the same. There's no AMD (Answering Machine Detection) — the agent might be talking to a voicemail recording for 3 minutes.

> **Action:** Enable Twilio's AMD (`MachineDetection: Enable`) on outbound calls and handle the `AnsweredBy: machine_start` callback to hang up immediately and mark `no_answer`.

#### ❌ Call Recording Playback in Dashboard
`recording_url` is saved on CallLog, but the frontend LeadDetail page doesn't render an audio player for it.

> **Action:** Add an `<audio>` player in the call timeline when `recording_url` is present.

#### ❌ Real-time Call Status in Dashboard
When a call is ongoing, the dashboard just shows "calling" as a status string. There's no live indicator, no real-time updates via WebSocket/SSE.

> **Action:** Push `call.started` / `call.ended` events via Server-Sent Events (SSE) to the frontend.

### 3.3 Lower Priority (Roadmap)

| Feature | Notes |
|---|---|
| **Role-Based Access Control (RBAC)** | `TenantMembership.Role` exists (owner/admin/member) but is **never enforced** — all members get full access |
| **Team member management** | No invite flow, no member list page, no "add user" UI |
| **Email template builder** | Emails are hardcoded in Python ([emails.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/emails.py)) — should be editable per-tenant from the dashboard |
| **SMS template customization** | Same issue — SMS templates in `templates_sms/messages.py` are hardcoded |
| **A/B testing for agent prompts** | No way to run two prompt variants and compare booking rates |
| **Analytics / reporting dashboard** | Overview page shows basic metrics but no time-series charts, no conversion funnel |
| **Inbound call routing** | `TenantPhoneNumber` model exists for mapping inbound numbers → tenants, but there's no Twilio TwiML endpoint that routes inbound calls to the relay |
| **Multi-language support** | Agent prompt, templates, and UI are English-only |
| **WhatsApp channel** | No WhatsApp integration for messaging |
| **Custom branding per tenant** | No logo, color, or email footer customization |

---

## 4. What Needs Finetuning 🔧

### 4.1 Voice Agent Quality

| Area | Issue | Recommended Fix |
|---|---|---|
| **Slot presentation** | Agent sometimes reads 3+ time slots despite the prompt saying "never read a list" | Reduce `limit=3` to `limit=2` in [agent.py#L88](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/agent.py#L88) and add stronger instruction: "List MAXIMUM two times, and only if the caller asks" |
| **Empty-response fallback** | When the model returns empty content, the agent says "I didn't catch that" which confuses the caller since they spoke fine | Change to: "Give me just a second..." and re-prompt with a nudge |
| **Tool-hop limit** | `_MAX_TOOL_HOPS = 5` ([agent.py#L21](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/agent.py#L21)) — if the agent gets stuck in a tool loop, it exhausts 5 hops then says a hard fallback | Add loop detection: if the same tool is called 3x in a row with identical args, break early |
| **Hardcoded "Jahid" references** | `lookup_info` returns `"No approved info found. Say you'll have Jahid..."` ([tools.py#L311](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/voice/tools.py#L311)) — this leaks a specific client's name for ALL tenants | Replace with `cfg.business_name or "the team"` |
| **Returning caller over-qualification** | History context says "don't re-qualify from scratch" but the script module still generates generic qualifying questions | Skip `questions` section in `_script_context` when `_history_context` is non-empty |

### 4.2 Scheduling Precision

| Area | Issue | Recommended Fix |
|---|---|---|
| **Lead-time buffer** | 120-minute buffer is hardcoded — some businesses want same-day bookings 30 min out | Make configurable per-tenant: `TenantConfig.lead_time_buffer_minutes` |
| **Weekend support** | Workdays are `[0,1,2,3,4]` (Mon-Fri) — real estate agents often work Saturday | Make configurable per-tenant: `TenantConfig.workdays` (JSON array) |
| **Per-event-type working hours** | All event types share the same 9-18 window — mortgages might only be 10-14 | Add per-event-type hour overrides |
| **Google Calendar busy-time blocking** | Google Calendar events are imported and displayed, but **NOT used** to block availability. The scheduling engine only checks native Appointments + TimeOff, not imported Google events | Add `_google_busy_intervals()` to `scheduling.py` that queries `GoogleCalendarEvent` |

### 4.3 Reliability & Ops

| Area | Issue | Recommended Fix |
|---|---|---|
| **Scheduler single-threaded lock** | `_lock = threading.Lock()` ([scheduler.py#L190](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/crm/services/scheduler.py#L190)) — safe for a single relay process, but if you scale to 2+ relay workers, they both run the scheduler and can double-dial retries | Use a DB-level advisory lock or move to Celery Beat |
| **Celery ALWAYS_EAGER** | `CELERY_TASK_ALWAYS_EAGER = True` is likely set in dev settings, meaning all tasks run synchronously. This hides timing bugs. | Ensure production settings set `ALWAYS_EAGER = False` with a real Redis broker |
| **No health check for relay** | The Django backend has `GET /api/health`, but the FastAPI relay server has no liveness probe | Add `GET /health` to the relay |
| **No structured logging** | Logs are plain `logging.info/warning` — no JSON, no correlation IDs, no request tracing | Switch to `structlog` with `call_id` / `lead_id` / `tenant_id` context |
| **No rate-limiting on the relay WebSocket** | A misbehaving Twilio call could flood the relay with rapid `mark` events | Add per-connection message rate limiting |

### 4.4 Security Hardening

| Area | Issue | Recommended Fix |
|---|---|---|
| **JWT refresh not implemented** | The frontend stores tokens and redirects on 401, but there's no refresh-token rotation — the user must re-login on every access token expiry | Implement a `POST /api/auth/refresh` endpoint using `djangorestframework-simplejwt` refresh tokens |
| **CORS not locked down** | Likely using `CORS_ALLOW_ALL_ORIGINS = True` in dev | Restrict to `FRONTEND_BASE_URL` in production |
| **Webhook signature stubs** | `verify_function_token`, `verify_twilio_webhook` may be stubs returning `True` in dev | Audit all 4 verify functions in [api/auth.py](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/backend/api/auth.py) and ensure they enforce signatures in production |
| **No CSRF protection on public form** | `PublicLeadForm` submits via AJAX with `AllowAny` — fine, but add rate limiting beyond the current 20/min tenant throttle | Add IP-based throttling + CAPTCHA integration (reCAPTCHA v3) |
| **Encryption key rotation** | `EncryptedTextField` uses `settings.FIELD_ENCRYPTION_KEY` but there's no key-rotation mechanism | Plan for key rotation: decrypt-reencrypt migration script |

### 4.5 Frontend Polish

| Area | Issue | Recommended Fix |
|---|---|---|
| **No loading states** | Many API calls have no skeleton/spinner in the UI | Add consistent loading states with shimmer placeholders |
| **No error toasts** | API failures are often silently caught | Add a global error toast/notification system |
| **Calendar mobile responsiveness** | The Calendar page (26KB of TSX) is complex but may not render well on mobile | Test and fix mobile breakpoints |
| **Settings page size** | [Settings.tsx](file:///c:/Users/AbedinTech/.gemini/antigravity/scratch/ai_calling/frontend/src/pages/Settings.tsx) is 26KB / 700+ lines — too large for maintainability | Break into sub-components: `AgentSettings`, `TelephonySettings`, `CalendarSettings`, `KBSettings` |
| **No dark mode** | The app is light-only | Add a dark mode toggle (CSS custom properties already partially in place) |

---

## 5. Test Coverage Gaps 🧪

| Area | Current | Needed |
|---|---|---|
| **Pipeline tests** | 3 test files, ~200 lines total | Solid for booking/scheduling, needs expansion |
| **Voice agent** | ❌ No tests | Unit tests for `agent.respond()` with mocked OpenAI + tool calls |
| **RAG** | ❌ No tests | Test `chunk_text`, `html_to_text`, `search` with fixture embeddings |
| **Scheduler** | ✅ Partial | Add test for the retry-drop bug (calling window rejection) |
| **Consent** | ❌ No tests | Test `can_call/sms/email` + `revoke_all` + DNC flow |
| **API endpoints** | ✅ Partial (isolation tests) | Add end-to-end intake→call→webhook→score flow test |
| **Frontend** | ❌ No tests at all | Add Vitest + React Testing Library for key components |
| **Integration** | ❌ None | Add a smoke test that boots Django + FastAPI relay together |

---

## 6. Prioritized Roadmap

### Phase 1 — Bug Fixes (This Week)

- [ ] Fix scheduler retry-drop bug (re-queue when outside calling window)
- [ ] Async-ify Google Calendar push in `notify_booking`
- [ ] Add missing Telnyx fields to `TenantConfig` model + migration
- [ ] De-hardcode "Jahid" from tool fallback messages
- [ ] Add 24-hour appointment reminder scheduler job

### Phase 2 — Production Readiness (Next 2 Weeks)

- [ ] Dockerfile + docker-compose
- [ ] Production settings (CORS, CSRF, debug=False, HTTPS)
- [ ] Webhook signature enforcement audit
- [ ] Password reset flow
- [ ] Structured logging with correlation IDs
- [ ] Health check for relay server
- [ ] Google Calendar events blocking availability

### Phase 3 — Core Missing Features (Month 2)

- [ ] Stripe billing integration
- [ ] CSV lead export
- [ ] Call recording playback in dashboard
- [ ] Voicemail detection (AMD)
- [ ] JWT refresh token rotation
- [ ] Frontend error handling + loading states

### Phase 4 — Scale & Polish (Month 3+)

- [ ] RBAC enforcement + team management UI
- [ ] Outgoing webhooks for CRM integration
- [ ] Editable email/SMS templates per tenant
- [ ] Real-time call status in dashboard (SSE)
- [ ] Analytics dashboard with time-series charts
- [ ] Inbound call routing
- [ ] A/B testing for agent prompts
- [ ] Dark mode
- [ ] Mobile responsiveness audit

---

## 7. Architecture Summary

```mermaid
graph TB
    subgraph "Frontend (React/Vite)"
        UI["Dashboard UI"]
        PF["Public Forms"]
        MA["Manage Appointment"]
    end

    subgraph "Backend (Django)"
        API["REST API (DRF)"]
        AUTH["JWT Auth"]
        CRM["CRM Models"]
        SCH["Scheduler Thread"]
        SMS["Twilio SMS"]
        EMAIL["Email Service"]
        GCAL["Google Calendar"]
        KB["Knowledge Base"]
        SCORE["Lead Scoring"]
    end

    subgraph "Voice Relay (FastAPI)"
        WS["WebSocket Server"]
        AGENT["OpenAI Agent"]
        TOOLS["Voice Tools"]
        RAG["RAG Search"]
        POST["Post-call"]
    end

    subgraph "External Services"
        TWILIO["Twilio"]
        TELNYX["Telnyx"]
        RETELL["Retell AI"]
        OPENAI["OpenAI API"]
        GAPI["Google Calendar API"]
        SHEETS["Google Sheets"]
    end

    UI --> API
    PF --> API
    MA --> API
    API --> CRM
    API --> AUTH
    API --> SCORE
    API --> SMS
    API --> EMAIL
    API --> GCAL
    API --> KB

    TWILIO --> WS
    TELNYX --> WS
    WS --> AGENT
    AGENT --> OPENAI
    AGENT --> TOOLS
    TOOLS --> RAG
    TOOLS --> CRM
    RAG --> OPENAI
    POST --> CRM
    POST --> OPENAI

    SCH --> CRM
    SCH --> SMS
    GCAL --> GAPI

    CRM --> TWILIO
    CRM --> TELNYX
    CRM --> RETELL
    CRM --> SHEETS
```

> [!IMPORTANT]
> The relay server imports `django.setup()` directly — it shares the same database connection pool as Django. This is a deliberate design choice that avoids HTTP overhead but means **the relay and Django must share the same `DATABASES` config and be deployed from the same codebase.**
