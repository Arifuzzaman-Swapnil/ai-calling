# AI Calling System — Detailed Change / Build Note

**Project:** Jahid Khan — AI Calling System (Real Estate lead calling, qualification, booking & CRM)
**Client:** Jahid Khan / Coldwell Banker American Homes (NY area)
**Stack:** Django + DRF (backend) · React + Vite + Tailwind (frontend) · Retell AI (voice) · Twilio (SMS) · native calendar
**Spec source:** `jahid_khan_ai_calling_system_dev_requirements.docx`

---

## 0. The big picture — what this system is

It is **middleware + a system of record** that sits between a Retell AI voice agent and the
real world. The phone *conversation* itself runs inside Retell (a hosted agent). This codebase
is everything around it:

```
Website/manual → /api/leads/intake → /calls/start → RETELL agent ──(mid-call)──► /api/functions/*
                                                          │                     (native calendar)
                                                          └──(post-call)──► /api/webhooks/retell
                                                                              → score → CRM → SMS
```

- **Backend** = lead intake, outbound-call triggering, native-calendar booking, post-call
  scoring, SMS, compliance gating, and the CRM (Django admin).
- **Frontend** = a React dashboard (Overview / Leads / Lead detail / Appointments) **plus** a
  public lead-capture form at `/apply`.

---

## 1. The most important architectural changes (vs. the original spec stack)

The original requirements doc assumed an **n8n + Cal.com + Google Sheets** stack. This build
**replaced all three** with a self-contained Django app. These are the headline changes:

| Original (spec) | What was built instead | Why it matters |
|---|---|---|
| **n8n** workflow automation | **Django + DRF** backend | All logic now lives in real, testable, version-controlled code instead of a no-code tool. |
| **Cal.com** external calendar | **Native calendar** (`crm/services/scheduling.py`) | No external API/account, no per-booking cost, full control of working hours, durations, double-book prevention. |
| **Google Sheets** as CRM | **Django admin** (`crm/admin.py`) | Real relational DB, search/filter, call transcripts, recordings, consent audit, one-click "Call now". |
| (none) | **React SPA dashboard + public lead form** | A real ops dashboard + a branded intake page. |

> Vestige to be aware of: the `Appointment` model still has a nullable `calcom_booking_id`
> field, kept only for backward-compat. It is unused by the native calendar.

It was also wired to support a **Single-Prompt** Retell agent where **phone number is the
primary identifier** — the function endpoints resolve/create a lead by phone, not just by an
internal `lead_id`. This is the "Part D" work and makes the backend work with an existing
"Legacy Solution" Retell template.

---

## 2. Backend — module by module

### `backend/config/settings.py` — configuration
- Env-driven via `django-environ` (reads `.env` in dev; real env vars in prod).
- DB: **SQLite by default**, switches to **Postgres** automatically if `DATABASE_URL` is set.
- Timezone fixed to **America/New_York** (client serves NY).
- DRF is configured with **no session auth / AllowAny** — integration endpoints authenticate
  via **shared secrets** instead (webhook signature + bearer token).
- **CORS** open to the Vite dev server (`localhost:5173`).
- Three config blocks read by the services: `RETELL`, `TWILIO`, and `SCHEDULING`
  (working hours = Mon–Fri 9–18, 30-min default slots, 120-min lead-time buffer).
- **Calling window** `CALL_WINDOW_START_HOUR..END_HOUR` (default 9–20) for TCPA hours.
- **Celery is optional**: `CELERY_ENABLED=False` → tasks run synchronously (eager), so no
  Redis/worker is needed for local testing.

### `backend/crm/models.py` — the data model (system of record)
Five core models + several choice enums:
- **`Lead`** — the prospect. Holds identity, intent/routing (service interest, source, UTM,
  property/listing), qualification fields collected on the call (locations, budget, timeline,
  financing), **consent flags** (voice/sms/email + `is_dnc`), and scoring/workflow fields
  (`status`, `urgency_score`, `disposition`, `next_action`, `call_attempts`).
  - On save it auto-computes a **`phone_hash`** (sha256 of phone) used for dedupe.
- **`Consent`** — append-only **audit trail** of granted/revoked consent per channel (TCPA
  defensibility). Every STOP/DNC writes rows here.
- **`CallLog`** — one call attempt + its post-call result (transcript, summary, recording URL,
  sentiment, duration, raw `collected_fields` JSON).
- **`Appointment`** — a booked consultation (event type, start time, tz, status).
- **`Message`** — every SMS/email sent (confirmations, reminders, follow-ups) with Twilio SID
  and status.
- **Enums** define the controlled vocabularies: `ServiceInterest`, `LeadStatus`, `UrgencyScore`
  (hot/warm/nurture/unqualified/unknown), `Disposition` (call outcomes), `LeadSource`,
  `EventType` (the consultation types).

### `backend/api/views.py` — all the HTTP endpoints (the heart)
Three groups:

**(A) Write / Retell-facing**
- `POST /api/leads/intake` — normalize phone → **dedupe** (reuse a lead created in last 24h)
  → create `Lead` → optionally trigger an outbound call.
- `POST /api/calls/start` — manually dial an existing lead.
- `POST /api/webhooks/retell` — the **post-call brain**. On `call_analyzed`: verify signature,
  extract structured fields, persist a `CallLog`, map fields onto the lead, **score the lead**,
  update status, and fire the right SMS (confirmation / follow-up / retry).

**(B) Custom-function endpoints (called by the agent mid-call)** — all bearer-token protected:
- `check-availability` — checks a requested slot; if taken/out-of-hours, returns the nearest
  free slots as **spoken text** + ISO list. Never assumes a time is free.
- `book-appointment` — resolves/creates lead by phone, saves confirmed name/email, books on the
  native calendar (with conflict re-check).
- `appointment-booking` — the confirmation step; marks booked + fires confirmation SMS.
- `send-notification` — logs the full chat/summary as a `CallLog` note.
- `log-callback` — stores a requested callback time/reason.
- `mark-dnc` — suppresses the lead (full `revoke_all`).

**(C) Frontend read/action API**
- `GET /api/leads` (filter by status/interest/score + search, paginated),
  `GET /api/leads/<id>` (full nested record), `POST /api/leads/<id>/call`,
  `POST /api/leads/<id>/dnc`.
- `GET/POST /api/appointments`, `GET /api/availability`, `GET /api/metrics` (KPI aggregates
  for the Overview dashboard).

Helper logic worth noting: `_function_args` accepts both Retell's `{call, name, args}` shape
**and** a flat body (easy curl testing), and back-fills identity from dynamic variables/metadata.
`_resolve_lead` finds by `lead_id` → else by phone → optionally creates. `_norm_time` /
`_compose_start_iso` parse loose time strings ("2 PM", "14:00") into ISO.

### `backend/crm/services/` — the integration logic
- **`retell.py`** — `trigger_outbound_call()` is the single entry point for all dialing. It
  **gates on compliance first** (`can_call`), then places the call via the Retell SDK (lazily
  imported so the app runs without creds), records a `CallLog`, and bumps `call_attempts`.
  `build_dynamic_variables()` builds the context handed to the agent (name/phone/email/summary
  aliases + transfer numbers).
- **`scheduling.py`** — the **native calendar**. Computes free slots from working-hours config
  minus already-booked appointments, respecting per-event-type durations and a lead-time buffer.
  `create_booking()` does a **conflict re-check** to prevent double-booking and raises
  `BookingError` on conflict. All times handled tz-aware (UTC internally, lead's tz for display).
- **`twilio_sms.py`** — low-level `send_sms()`; always records a `Message` row regardless of
  success/failure (lazy Twilio import).
- **`lead_score.py`** — **rule-based scoring** (deliberately simple so the team can tune it
  without ML). Hard dispositions win first (booked→HOT, DNC→unqualified, etc.); otherwise it
  buckets the **timeline** phrase (asap/this week → hot; few months → warm) and appointment
  interest into hot/warm/nurture + a recommended `next_action`.

### `backend/crm/tasks.py` — async/background work
- `send_sms_task` — **consent-gated** SMS send used by every messaging flow.
- `retry_call_task` — the **no-answer retry sequence** (immediate → follow-ups → after 3
  attempts switch to an SMS). Stops if lead is DNC.
- Run eagerly when Celery is off; with Celery+beat in prod for real reminder/retry timing.

### `backend/crm/utils/` — guards & normalization
- **`consent.py`** — the single compliance chokepoint: `can_call` (DNC + voice consent +
  calling window), `can_sms` (DNC + sms consent + phone), and `revoke_all` (STOP/DNC → flip all
  flags + write audit rows).
- **`hours.py`** — `is_within_calling_window` using the lead's phone-area-code timezone.
- **`validate.py`** — `normalize_phone` → E.164, `infer_timezone` from area code,
  `normalize_email`.
- **`dedupe.py`** — `find_recent_duplicate` via phone hash within N hours.

### `backend/api/auth.py` — security on inbound requests
- `verify_retell_webhook` — verifies the **Retell signature** on post-call webhooks.
- `verify_function_token` — **constant-time** bearer-token check on custom-function calls.
- Both fail safe in dev (allow through with a warning if no secret configured) but enforce in prod.

### `backend/crm/admin.py` — the CRM (replaces Google Sheets)
Rich Django admin: color-coded **status badges**, **consent flag icons**, inline call
logs/appointments/messages/consent, recording links, search/filter, and a one-click
**"Call now / Re-engage"** bulk action that runs through the same compliance gate.

### `backend/templates_sms/messages.py` — SMS copy
Centralized templates (confirmation, follow-up, 24h/2h/30m reminders, no-answer). Every message
identifies the business and ends with **"Reply STOP to opt out"** (TCPA). `render()` has safe
defaults so a missing context key never crashes.

### `backend/knowledge/` — agent content
`agent_prompt_realestate.md` (system prompt), `compliance.md` (guardrails — no legal/price/
valuation advice, no protected-characteristic questions), `faq.md`. These are pasted/uploaded
into the Retell dashboard.

---

## 3. Frontend — what was built

React + Vite + TypeScript + Tailwind SPA (`frontend/`):
- **Routing** (`App.tsx`): public `/apply` form (standalone, no dashboard chrome) + dashboard
  routes `/` (Overview), `/leads`, `/leads/:id`, `/appointments` under a shared `Layout`.
- **Pages**: `Overview` (KPI cards from `/api/metrics`), `Leads` (filterable/searchable list),
  `LeadDetail` (full record + actions), `Appointments` (list + manual booking), `PublicLeadForm`
  (branded intake form posting to `/api/leads/intake` with consent checkboxes).
- **Components**: `KpiCard`, `ScoreBadge`, `StatusBadge`, `Sidebar`, `TopBar`, `Spinner`,
  `EmptyState`, `Layout`.
- Uses **@tanstack/react-query** for data fetching; an `api/client.ts` wrapper; `lib/format.ts`
  helpers; typed via `types.ts`.

---

## 4. Compliance — enforced in code (not just the prompt)

This is a recurring theme and a deliberate design choice:
- **Every** outbound call passes `can_call`; **every** SMS passes `can_sms`.
- DNC / STOP / `mark_dnc` → `revoke_all` flips all consent flags **and writes an audit row**.
- Calling-window guard respects local hours by phone-area-code timezone.
- Inbound `STOP/UNSUBSCRIBE/CANCEL` keywords on `/api/messages/send` → instant DNC.
- The agent is barred (via `compliance.md`) from legal/financial/valuation advice and protected
  characteristics.

---

## 5. What works today vs. what needs accounts

- **Works with zero external accounts:** lead intake → dedupe → CRM → scoring →
  native-calendar booking → dashboard, all locally. You can curl the webhook to simulate a
  post-call and watch a lead get scored.
- **Needs credentials:** real outbound **voice calls** (Retell account + number + ngrok tunnel)
  and **SMS** (Twilio + A2P registration).

---

## 6. Open items before production (from the spec §17 + READMEs)

- Confirm final **transfer number** + office hours; align the prompt's "10 AM–6 PM" with the
  `SCHEDULING` config (currently 9–18).
- Twilio number + **A2P registration**; native-calendar durations per consultation type.
- TCPA consent copy + call-recording approval.
- Set `DJANGO_DEBUG=False`, a real secret key, Postgres `DATABASE_URL`, run **Celery worker +
  beat**, serve via gunicorn behind HTTPS, and keep `RETELL_WEBHOOK_SECRET` +
  `RETELL_FUNCTION_TOKEN` set.
- **Do not** wire live MLS/IDX answers until an approved API exists.

---

*Note generated from a full read of the codebase on 2026-06-17.*
</content>
</invoke>
