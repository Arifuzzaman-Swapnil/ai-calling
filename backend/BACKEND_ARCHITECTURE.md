# Backend Architecture — Deep Dive

> **Historical deep-dive.** Written in the two-voice-path era (Retell + Twilio); the
> system now has three provider paths (Twilio, Telnyx, Retell) and additional
> subsystems. The maintained description with per-subsystem status tags is
> `../docs/ARCHITECTURE_CURRENT.md`.

**Project:** Jahid Khan — AI Calling System (backend)
**Stack:** Django 5 + DRF · FastAPI (voice relay) · Celery (optional) · SQLite/Postgres
**Telephony/AI:** Retell AI **or** self-hosted Twilio ConversationRelay + OpenAI · Twilio SMS · native calendar
**Spec source:** `../jahid_khan_ai_calling_system_dev_requirements.docx`

> This document explains **how the whole backend works today**, end to end, and **what changed**
> from the original spec stack. It reflects a full read of the current code (not the README only).

---

## 0. TL;DR — what this backend is

It is the **system of record + integration brain** for an AI that phones real-estate leads,
qualifies them, books consultations on our **own calendar**, and follows up by SMS/email — all
behind a hard **TCPA compliance gate**.

There are **two interchangeable "voice brains"**, and the rest of the system (CRM, scheduling,
booking, scoring, messaging, dashboard) is shared by both:

1. **Managed (Retell AI)** — the conversation runs in Retell's cloud; our backend exposes REST
   *function* + *webhook* endpoints that Retell calls during/after the call.
2. **Self-hosted (Twilio + OpenAI)** — we run the conversation ourselves: Twilio handles the
   phone + speech, a **FastAPI WebSocket server** runs an OpenAI tool-calling loop, and it calls
   our services **directly in-process** (no HTTP self-calls). Selected via `VOICE_PROVIDER`.

---

## 1. The big architectural changes (vs. the original spec)

The requirements doc assumed **n8n + Cal.com + Google Sheets**. This build replaced all three and
then went **further** than the spec:

| Original (spec) | Built instead | Where |
|---|---|---|
| n8n no-code flows | **Django + DRF** real code | `api/`, `crm/` |
| Cal.com external calendar | **Native calendar** (own slot engine, conflict guard, reschedule/cancel) | `crm/services/scheduling.py` |
| Google Sheets as the CRM | **Django admin** CRM dashboard | `crm/admin.py` |
| (single voice vendor) | **Two voice paths** — Retell *and* self-hosted Twilio+OpenAI | `voice/`, `crm/services/telephony.py` |
| (none) | **RAG knowledge base** so the agent answers only from approved facts | `voice/rag.py`, `KnowledgeChunk` |
| (none) | **Email channel** + **self-serve reschedule/cancel** links (token-gated) | `crm/emails.py`, `crm/services/email_send.py`, `manage_*` views |
| Manual Sheet exports | **Live Google Sheet → leads importer** (admin-configured) | `crm/services/sheets_sync.py`, `SheetSource` |

> Vestige: `Appointment.calcom_booking_id` is kept (nullable) only for backward-compat; the
> native calendar does not use it.

---

## 2. Process & runtime topology

Three processes (only the first is mandatory):

```
┌───────────────────────────┐        ┌──────────────────────────────┐
│ Django (gunicorn/runserver)│       │ FastAPI relay (uvicorn :8001)│
│  :8000                     │       │  voice.relay_server:app      │
│  • REST API + admin CRM    │       │  • Twilio ⇄ OpenAI bridge    │
│  • Retell functions/webhook│       │  • shares Django DB & models │
└────────────┬──────────────┘        └───────────────┬──────────────┘
             │  same DB (SQLite dev / Postgres prod)  │
             └───────────────────┬────────────────────┘
                                 │
                        ┌────────▼─────────┐
                        │ Celery worker+beat│  (optional; eager when CELERY_ENABLED=False)
                        │  retries/reminders│
                        └───────────────────┘
```

- The FastAPI server calls `django.setup()` on boot, so it imports the **same ORM models and
  services** as Django — both processes operate on one database.
- With `CELERY_ENABLED=False` (default), `@shared_task` functions run **synchronously inline**
  (`CELERY_TASK_ALWAYS_EAGER=True`) — no Redis/worker needed for local dev.

**Dependencies** (`requirements.txt`): Django/DRF/cors/environ · `retell-sdk` · `twilio` ·
`openai` + `fastapi` + `uvicorn` + `websockets` (self-hosted voice) · `beautifulsoup4` (KB HTML→text)
· `phonenumbers` · `google-api-python-client` + `google-auth` (Sheets) · `celery` + `redis` ·
`psycopg2-binary` + `gunicorn` (prod).

---

## 3. Data model (`crm/models.py`) — the system of record

Seven models. Times are stored **UTC** (`USE_TZ=True`), default project tz `America/New_York`.

- **`Lead`** — the prospect. Identity (name/phone/email), `phone_hash` (auto sha256 of phone for
  dedupe, set in `save()`), intent/routing (service interest, source, UTM, property/listing),
  qualification (locations/budget/timeline/financing), **consent flags** (voice/sms/email +
  `is_dnc`), and workflow (`status`, `urgency_score`, `disposition`, `next_action`,
  `callback_datetime`, `call_attempts`).
- **`Consent`** — append-only **audit trail** (channel × granted/revoked × source/note). TCPA
  defensibility; every STOP/DNC writes rows here.
- **`CallLog`** — one call attempt + result: `retell_call_id` (also stores `twilio:<sid>` for the
  self-hosted path), status, disposition, transcript, summary, recording URL, sentiment, duration,
  and raw `collected_fields` JSON.
- **`Appointment`** — a native-calendar consultation. Has `event_type`, `start_time` (UTC),
  `timezone`, `status` (booked/cancelled/completed), and a unique **`reschedule_token`** (UUID).
  `manage_url` property → `FRONTEND_BASE_URL/manage/<token>` (the self-serve page).
- **`Message`** — every SMS/email sent (channel, kind, destination, body, provider SID, status).
- **`SheetSource`** — an admin-configured Google Sheet that feeds leads: spreadsheet id, worksheet,
  service-account JSON, optional `column_map` (else header auto-detect), `auto_call`, a `last_row`
  cursor, `last_synced`, `enabled`.
- **`KnowledgeChunk`** — a retrievable text chunk + its embedding (`JSONField` list of floats) for
  the RAG store. Built by the `ingest_knowledge` command.

**Enums:** `ServiceInterest`, `LeadStatus`, `UrgencyScore` (hot/warm/nurture/unqualified/unknown),
`Disposition` (call outcomes), `LeadSource`, `EventType` (consultation types).

**Migrations:** `0001_initial` → `0002_alter_appointment_event_type` →
`0003_sheetsource_appointment_reschedule_token` → `0004_knowledgechunk` (shows the build order:
core CRM → event types → Sheets+self-serve tokens → RAG).

---

## 4. End-to-end flows (how a request actually moves)

### 4.1 Lead intake → (optional) call
`POST /api/leads/intake` ([api/views.py](api/views.py) `leads_intake`):
1. `IntakeSerializer` validates; phone is **normalized to E.164** (`crm/utils/validate.normalize_phone`).
2. **Dedupe** (`crm/utils/dedupe.find_recent_duplicate`): if the same phone hash was created in the
   last 24h, return that lead with `deduped:true` instead of re-creating.
3. Create the `Lead`; infer timezone from area code (`infer_timezone`).
4. If `call_now` (and consent present), call `trigger_outbound_call(lead)`.

Alternative intake: **Google Sheets** (`crm/services/sheets_sync.py`) — reads new rows past the
`last_row` cursor, normalizes/dedupes by phone, creates leads (`lead_source=crm`), and optionally
auto-calls each. Triggered by the `sync_sheets` command or the `sync_sheets_task` Celery task.

### 4.2 Outbound call — two implementations behind one idea
Both enforce the **same compliance gate** (`can_call`) and write a `CallLog`, then set the lead to
`calling` and bump `call_attempts`.

- **Retell path** — `crm/services/retell.py` `trigger_outbound_call`: builds **dynamic variables**
  (`build_dynamic_variables`: name/phone/email/summary aliases + transfer numbers + `lead_id`),
  calls `client.call.create_phone_call(...)`, passing `metadata.lead_id` so the webhook can resolve
  the lead later.
- **Self-hosted path** — `crm/services/telephony.py` `start_outbound_call`: dials via the Twilio
  REST API with `url={VOICE_PUBLIC_BASE}/voice/twiml?lead_id=<id>` so the answered call connects to
  our ConversationRelay server.

### 4.3 During the call — the agent's "tools"
The agent has the **same four/five capabilities** in both paths; only the transport differs.

**Retell path (REST function endpoints, bearer-token auth):**
| Function | Endpoint | What it does |
|---|---|---|
| check availability | `POST /api/functions/check-availability` | 3 cases: exact date+time → is_free?; date only → list that day; nothing → next open slots. Returns spoken text + ISO list. **Never** claims a time is free without checking. |
| book | `POST /api/functions/book-appointment` | resolve/create lead by phone, save confirmed name/email, `scheduling.create_booking` (conflict re-checked). Asks for missing phone/date instead of failing. |
| confirm | `POST /api/functions/appointment-booking` | mark booked + `notify_booking` (SMS + email). |
| log summary | `POST /api/functions/send-notification` | store the chat/summary as a `CallLog`. |
| callback | `POST /api/functions/log-callback` | store callback time/reason. |
| DNC | `POST /api/functions/mark-dnc` | `revoke_all` (suppress + audit). |

`_function_args` accepts both Retell's `{call, name, args}` envelope **and** a flat body (for curl),
and back-fills identity from dynamic variables/metadata. Shared helpers do the heavy lifting:
`_resolve_lead` (by id → phone → create), `_norm_time` ("2 PM"/"14:00"→"HH:MM"), `_compose_start_iso`,
`_day_slots`, `_pretty_date`, `_fmt_time`, `_slots_response`, `_event_type_for_lead`.

**Self-hosted path (OpenAI tools, `voice/tools.py`):** the same capabilities are declared as
OpenAI function-calling tools (`check_availability`, `book_appointment`, `confirm_booking`,
`send_notification`, **`lookup_info`**) whose handlers **import and reuse the very same helpers and
services** — no HTTP round-trip. `lookup_info` is the RAG tool (see §6).

### 4.4 Native scheduling internals (`crm/services/scheduling.py`)
This is the replacement for Cal.com — a pure-Python slot engine over the `Appointment` table:
- **Durations** per `EventType` (`_DURATIONS`, e.g. buyer 45m, mortgage 20m; default 30m).
- **Working window** from `settings.SCHEDULING` (Mon–Fri, OPEN_HOUR..CLOSE_HOUR).
- `get_slots()` walks days within the range, steps through the working window in `SLOT_STEP_MINUTES`,
  skips anything before `now + LEAD_TIME_BUFFER_MINUTES` (default 120m), and excludes overlaps with
  `_booked_intervals` (existing booked appointments, expanded by their per-type duration). Returns
  tz-aware starts in the lead's timezone.
- `is_free()` validates one specific requested start (future-past-buffer, inside hours, no overlap).
- `create_booking()` re-checks for conflicts (**double-book guard**) before writing.
- `reschedule_booking()` (conflict-checked move) and `cancel_booking()` (frees the slot).
- All math is done in **UTC**; display/window checks convert to the target tz via `zoneinfo`.

### 4.5 After the call — scoring + side effects
- **Retell path** — `POST /api/webhooks/retell` (`retell_webhook`): verifies the signature, acts on
  `call_analyzed`, resolves the lead from `metadata.lead_id`, upserts a `CallLog`, maps structured
  fields onto the lead (`_apply_collected_to_lead`), **scores** (`score_lead`), updates
  status/disposition, then `_post_call_messaging` fires the right follow-up.
- **Self-hosted path** — `voice/postcall.save_call`: builds the transcript from the session, sets
  disposition (booked vs qualified-manual), writes a `CallLog` keyed `twilio:<sid>`, and reuses the
  **same `score_lead`** to update the lead.

**Scoring (`crm/services/lead_score.py`)** is deliberately **rule-based** (tunable, no ML): hard
dispositions win first (booked→HOT/booked, DNC→unqualified, no-answer→retry), otherwise it buckets
the **timeline** phrase ("asap/this week"→hot, "few months"→warm) and appointment interest into
hot/warm/nurture + a recommended `next_action`.

**Post-call messaging (`_post_call_messaging`)** by disposition:
- `booked` → confirmation SMS for the latest appointment.
- `no_answer` → `retry_call_task` (retry sequence).
- `qualified_manual` / `not_ready` / `callback` → follow-up SMS.

### 4.6 Messaging (SMS + email) and the retry/reminder engine
- `crm/tasks.py`:
  - `send_sms_task` — **consent-gated** (`can_sms`), renders from `templates_sms/messages.py`, sends
    via `crm/services/twilio_sms.send_sms` (always logs a `Message`).
  - `send_email_task` — **consent-gated** (`can_email`), renders subject+body from `crm/emails.py`,
    sends via `crm/services/email_send.send_email` (Django email backend; console in dev, SMTP prod).
  - **`notify_booking(appointment, kind, email_kind)`** — the central helper so every booking path
    sends **both** SMS and email consistently (confirmation / reschedule / cancel), passing the
    `manage_url`.
  - `retry_call_task` — the **no-answer sequence**: re-dials up to 3 attempts, then switches to an
    SMS follow-up; aborts if DNC.
  - `sync_sheets_task` — periodic Sheet import (wire to Celery beat).
- **SMS copy** ends with "Reply STOP to opt out" (TCPA). **Email copy** includes the self-serve
  manage link. Both have safe defaults so a missing context key never crashes a send.

### 4.7 Self-serve reschedule / cancel (token-gated, public)
`Appointment.reschedule_token` (UUID) powers a public flow (no login), consumed by the frontend
`/manage/<token>` page:
- `GET  /api/appointments/manage/<token>` → **masked** booking info (`_mask_email`, `_mask_phone`).
- `POST .../verify` → light identity check (`_verify_identity`: email match or phone last-4).
- `GET  .../slots` → open slots to move to.
- `POST .../reschedule` → identity-checked `reschedule_booking` + `notify_booking(...,
  email_kind="reschedule_confirm")`.
- `POST .../cancel` → identity-checked `cancel_booking` + cancellation email.

---

## 5. The self-hosted voice server (`voice/`) in detail

`voice/relay_server.py` (FastAPI, run with `uvicorn voice.relay_server:app --port 8001`):
- `GET/POST /voice/twiml` — returns TwiML that opens a `<ConversationRelay>` to our `wss://…/voice/relay`,
  with a **personalized welcome** (looks up the lead's first name) and the `lead_id` parameter.
- `WS /voice/relay` — the conversation socket. Handles Twilio messages:
  - `setup` → create/lookup a `state.Session` (keyed by callSid), seed the system prompt.
  - `prompt` (final) → run one agent turn, send back `{type:text, token, last:true}`.
  - `interrupt` → caller barged in (TTS stops; nothing server-side).
  - on disconnect/close → `_finalize` → `voice/postcall.save_call`.
- `GET /voice/health` — liveness (also echoes the derived wss URL).

`voice/agent.py` — the "brain": an OpenAI chat-completions **tool-calling loop** (up to 5 tool hops
per turn, `temperature=0.5`). `system_prompt()` = the same `knowledge/agent_prompt_realestate.md`
+ injected known-caller context + a rule to **call `lookup_info` before any factual answer** and
give no legal/tax/valuation/price advice.

`voice/state.py` — in-memory `Session` dataclass (messages, transcript, lead_id, appointment_id) in
a process-local dict. (Note: single-process/in-memory — fine for one uvicorn worker; would need
shared state for multi-worker scale.)

`voice/tools.py` — OpenAI tool schemas + handlers that **reuse `api.views` helpers and
`crm.services`** directly; `get_lead` resolves by id → phone → creates (voice-consented, since live
on a call).

`voice/postcall.py` — transcript + disposition + score persisted after the call (mirrors the Retell
webhook's CRM update).

---

## 6. Knowledge base / RAG (`voice/rag.py` + `KnowledgeChunk`)

So the agent answers **only from approved facts** (no hallucinated availability, services, or claims):
- `ingest_knowledge` command reads `knowledge/*.md` (and optionally **crawls** `KB_WEBSITE_URLS` with
  BeautifulSoup → text), **chunks** (~600 chars, 80 overlap, paragraph-aware), **embeds** with OpenAI
  (`text-embedding-3-small`, batched 64), and bulk-stores `KnowledgeChunk` rows (clears + rebuilds).
- At call time, `lookup_info` → `rag.context_for(query)` → `search()`: embeds the query and ranks all
  chunks by **pure-Python cosine similarity**, returns top-K (`KB_TOP_K=4`) above `KB_MIN_SCORE=0.25`.
  No external vector DB — appropriate for a small curated KB. The tool result tells the model to
  answer **only** from the returned snippets or offer a human follow-up.

---

## 7. Compliance architecture (enforced in code, not just the prompt)

Single chokepoint in `crm/utils/consent.py`:
- `can_call` = not DNC **and** voice consent **and** within the **local calling window**
  (`crm/utils/hours.is_within_calling_window`, using the lead's phone-area-code timezone,
  `CALL_WINDOW_START_HOUR..END_HOUR`, default 9–20).
- `can_sms` / `can_email` = not DNC **and** the matching consent **and** a destination on file.
- `revoke_all` (STOP / `mark_dnc` / dashboard DNC) flips **all** consent flags, sets status `dnc`,
  and writes an audit row per channel.
- `POST /api/messages/send` treats inbound `STOP/STOPALL/UNSUBSCRIBE/CANCEL` as instant DNC.
- The agent is barred (via `knowledge/compliance.md`) from legal/financial/valuation advice and
  protected-characteristic questions.

**Inbound-request auth (`api/auth.py`):** Retell webhooks verified by **signature**; custom-function
calls verified by a **constant-time bearer-token** compare. Both fail safe in dev (allow + warn if no
secret set) and enforce in prod. DRF is configured with no session auth (`AllowAny`) precisely
because these shared-secret checks guard the integration endpoints.

---

## 8. CRM dashboard (`crm/admin.py`)

Django admin **is** the CRM (replaces Google Sheets): color-coded status badges, consent-flag icons,
inline call logs / appointments / messages / consent, recording links, rich search/filter, and a
one-click **"Call now / Re-engage"** bulk action that runs through the same compliance gate. The
React app's read/action API (`/api/leads`, `/leads/<id>`, `/appointments`, `/metrics`, etc.) is the
other consumer of the same models.

---

## 9. Configuration (`config/settings.py` + `.env`)

Env-driven (`django-environ`). Key blocks: `RETELL`, `TWILIO`, `SCHEDULING`, **`VOICE`**
(`PROVIDER`, `OPENAI_API_KEY/MODEL`, `PUBLIC_BASE`, `TTS_VOICE`, `WELCOME`), **`KB`**
(`EMBED_MODEL`, `FILES`, `WEBSITE_URLS`, `TOP_K`, `MIN_SCORE`), email (console dev / SMTP prod),
`CALL_WINDOW_*`, transfer numbers, `CELERY_*`. DB is SQLite unless `DATABASE_URL` (Postgres) is set.
`FRONTEND_BASE_URL` builds the self-serve `manage_url`.

---

## 10. Management commands (`crm/management/commands/`)

- **`test_call --phone +1… | --lead-id N`** — end-to-end outbound test via Retell; creates/forces a
  voice-consented lead and reports started/skip reason.
- **`ingest_knowledge [--website]`** — (re)build the RAG store from markdown (+ optional site crawl).
- **`sync_sheets`** — import new leads from configured `SheetSource`s.

---

## 11. Endpoint reference

**Write / Retell-facing:** `POST /api/leads/intake`, `/calls/start`, `/webhooks/retell`,
`/functions/check-availability`, `/functions/book-appointment`, `/functions/appointment-booking`,
`/functions/send-notification`, `/functions/log-callback`, `/functions/mark-dnc`, `/messages/send`.

**Frontend read/action:** `GET /api/leads`, `GET /api/leads/<id>`, `POST /api/leads/<id>/call`,
`POST /api/leads/<id>/dnc`, `GET|POST /api/appointments`, `GET /api/availability`, `GET /api/metrics`,
`GET /api/health`.

**Self-serve manage (token-gated):** `GET /api/appointments/manage/<token>` (+ `/verify`, `/slots`,
`/reschedule`, `/cancel`).

**Voice server (separate FastAPI process):** `GET/POST /voice/twiml`, `WS /voice/relay`,
`GET /voice/health`.

---

## 12. How to run / verify locally

```bash
# Django API + admin CRM
python manage.py migrate && python manage.py createsuperuser
python manage.py runserver                         # :8000  → /admin, /api/health

# (self-hosted voice only) the Twilio⇄OpenAI bridge
uvicorn voice.relay_server:app --port 8001         # :8001  → /voice/health
ngrok http 8001                                    # set VOICE_PUBLIC_BASE

# build the RAG store (self-hosted voice)
python manage.py ingest_knowledge                  # +--website to crawl pages

# end-to-end outbound test
python manage.py test_call --phone +1YOURNUMBER
```
Works with **zero external accounts** up to: intake → dedupe → CRM → scoring → native booking →
dashboard (curl the webhook to simulate a post-call). Real **voice** needs Retell *or*
Twilio+OpenAI; **SMS** needs Twilio; **email** needs SMTP (console backend in dev); **RAG** and
**Sheets** need OpenAI / Google service-account keys respectively.

---

*Generated from a full read of the backend on 2026-06-22.*
</content>
