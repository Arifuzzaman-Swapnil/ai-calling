# Changelog — recent build session (2026-06-28)

In-depth log of recent changes. **Dating note:** every source file on disk carries today's
date (2026-06-28, 03:39–05:08), and the `ai-calling` folder is **untracked in git**, so there is
no separate "yesterday" snapshot or diff baseline to reconstruct. This document therefore covers
everything from the current/most-recent work session, organized **by feature area** rather than by
calendar day. Items I implemented or read directly are described precisely; where a per-line diff
isn't recoverable (no VCS baseline), that's called out.

## Overview — what this session delivered
1. **Telnyx voice provider** — a real second `VOICE_PROVIDER` beside Twilio (same OpenAI brain).
2. **Pre-call AI call-script** — a per-lead Q&A plan generated/edited before dialing and injected into the live agent.
3. **Manual SMS/email to a lead** — consent-gated, from the dashboard.
4. **Schema + migration 0008** — `CallLog.provider`, `CallLog.script`, `Lead.call_script`, `Appointment.is_test`.
5. **Research & decision docs** — Grasshopper feasibility + best-calling-app analysis (4 `.md` files).
6. **Relay hardening + frontend pass** (see §6–§7).

---

## 1 — Telnyx voice provider

Telnyx is now selectable via `VOICE_PROVIDER=telnyx`, configured by its **own settings block**
separate from Twilio. The same relay server + OpenAI agent serve both; only dialing and the TeXML
markup differ. (Telnyx Conversation Relay speaks the *same* text-WebSocket protocol as Twilio —
`setup` / `prompt`+`voicePrompt` / `interrupt` in, `text`+`token` out — so the WS handler is shared.)

**New file — [backend/crm/services/telephony_telnyx.py](backend/crm/services/telephony_telnyx.py)**
Mirrors the Twilio path in [telephony.py](backend/crm/services/telephony.py):
- Same `can_call` compliance gate + `usage.within_call_quota` quota gate.
- Dials via `POST https://api.telnyx.com/v2/texml/calls/{app_id}` with `{From, To, Url}`, where
  `Url` → `…/voice/twiml?lead_id=…&tenant_id=…&provider=telnyx`.
- **Missing-call-id guard:** if the response has no call id, logs a `failed` CallLog and returns an
  error instead of an unmatchable "ongoing" row.
- On success: snapshots the call-script (`voice.script.script_for_dial`), creates `CallLog` with
  `provider="telnyx"`, `retell_call_id="telnyx:{id}"`, `script=…`; records usage + audit; sets `lead.status="calling"`.

**Modified**
- [config/settings.py](backend/config/settings.py) — new `TELNYX` dict (`API_KEY`, `FROM_NUMBER`,
  `TEXML_APP_ID`, `TTS_VOICE`=`Telnyx.Natural.abbie`, `TRANSCRIPTION_PROVIDER`=`deepgram`,
  `LANGUAGE`=`en`, `PUBLIC_KEY`); `VOICE["PROVIDER"]` comment now `twilio | telnyx | retell`.
- [.env.example](backend/.env.example) — new Telnyx env block + updated `VOICE_PROVIDER` note.
- [voice/tenancy.py](backend/voice/tenancy.py) — `telnyx_creds()` and `telnyx_voice()` (per-tenant
  override via `getattr` → global `settings.TELNYX` fallback, mirroring `twilio_creds`).
- [crm/services/retell.py](backend/crm/services/retell.py) — provider switch gained a `telnyx` branch.
- [voice/relay_server.py](backend/voice/relay_server.py) — `_twiml(..., provider)` emits **Telnyx
  TeXML** (Telnyx voice + `transcriptionProvider` + `language`; omits Twilio's `interruptSensitivity`);
  `/voice/twiml` reads `provider`; a `provider` `<Parameter>` is threaded into the session.
- [voice/postcall.py](backend/voice/postcall.py) — CallLog key is **provider-aware** (`telnyx:` /
  `twilio:`) so the dial-time row and post-call `update_or_create` match (no duplicate rows).
- [api/auth.py](backend/api/auth.py) — `verify_telnyx_webhook()` (Ed25519 over `"{timestamp}|{body}"`,
  headers `telnyx-signature-ed25519` + `telnyx-timestamp`); Retell dev fail-open also tightened.
- [api/views.py](backend/api/views.py) — `telnyx_webhook` view (verify → ack → mark CallLog `ended` on hangup).
- [api/urls.py](backend/api/urls.py) — route `webhooks/telnyx`.
- [requirements.txt](backend/requirements.txt) — added `requests==2.32.3`.

---

## 2 — Pre-call AI call-script

**New file — [backend/voice/script.py](backend/voice/script.py).** Before dialing, builds a structured,
per-lead call plan grounded in the lead profile + the tenant's approved knowledge base (RAG):
- `generate_call_script(lead, tenant)` → OpenAI (JSON mode) producing `{opening, goals[],
  questions[], objections[{trigger,response}], talking_points[]}`; `_normalize()` coerces/clamps the
  shape; `_fallback_script()` guarantees a usable plan so a call is **never blocked** by a failure.
- `script_for_dial(lead, tenant)` → returns the lead's saved draft if present (human-reviewed), else
  generates one and saves it back to `Lead.call_script`.
- Persisted on `Lead.call_script` (editable draft), snapshotted onto `CallLog.script` at dial time,
  and injected into the live agent via `voice/agent.init_session → system_prompt(..., script=…)`.

**Endpoints (in [api/views.py](backend/api/views.py), routes in [api/urls.py](backend/api/urls.py))**
- `GET/PATCH /api/leads/<id>/script` — view or edit the draft (`lead_script`).
- `POST /api/leads/<id>/script/generate` — (re)generate with AI (`lead_script_generate`).

---

## 3 — Manual SMS / email to a lead

- `POST /api/leads/<id>/message` (`lead_send_message` in [api/views.py](backend/api/views.py)) — send a
  one-off SMS or email to a lead, **consent-gated** via `can_sms` / `can_email`, logged as
  `Message.Kind.MANUAL`. Routes through existing `crm/services/twilio_sms.send_sms` /
  `crm/services/email_send.send_email`.

---

## 4 — Research & decision docs (4 `.md` files)

| File | Purpose |
|---|---|
| [grasshopperUsing.MD](grasshopperUsing.MD) | **Grasshopper has no public API** → cannot run our AI calling flow; maps our 4 requirements (fails 2–4). |
| [callingProviders.MD](callingProviders.MD) | Twilio alternatives; introduces **text-relay vs raw-audio**; recommends Telnyx, then SignalWire. |
| [bestCallingApp.MD](bestCallingApp.MD) | Code-grounded ranking of **all** apps for "our AI is the backend"; Telnyx #1, Retell #2, Vapi #3; Bland/Synthflow ruled out. |
| **CHANGES_TODAY.md** | This changelog. |

---

## 5 — Data model & migration

[backend/crm/models.py](backend/crm/models.py)
- `CallLog.provider` — `CharField` (`twilio` / `telnyx` / `retell`): which carrier placed the call.
- `CallLog.script` — `JSONField`: pre-call script snapshot taken at dial time.
- `Lead.call_script` (`JSONField`) + `Lead.call_script_updated_at` — the editable per-lead draft.
- `Appointment.is_test` — flags sandbox/test bookings.

**Migration — [backend/crm/migrations/0008_appointment_is_test_calllog_provider_calllog_script_and_more.py](backend/crm/migrations/0008_appointment_is_test_calllog_provider_calllog_script_and_more.py)** adds the above.
**Run `python manage.py migrate` before using the Telnyx provider or call-script.**

---

## 6 — Relay / agent hardening (both providers)
- [voice/relay_server.py](backend/voice/relay_server.py): tolerates **interim transcripts** (buffers
  `prompt` frames with `last:false`, responds only on the final utterance, falling back to the best
  partial if the final is empty); ignores `prompt` before `setup`; threads `provider` into the session.
- The agent's system prompt now incorporates the call-script (see §2).

---

## 7 — Frontend pass (transparency note)

Every file under `frontend/src` carries today's timestamp (03:57–05:07) — i.e. the frontend was
written/updated in the same batch — so **per-file diffs aren't recoverable without a VCS baseline.**
Areas present/touched (roles, not diffs):
- **Pages** — `Leads`, `LeadDetail` (call logs, transcripts, and the call-script/manual-message UI),
  `Overview`, `Appointments`, `Calendar`, `Settings`, `Admin`, `Login`, `Signup`, `PublicLeadForm`,
  `ManageAppointment`, `TestAgent`.
- **Components** — `Layout`, `Sidebar`, `TopBar`, `SystemStatus`, calendar (`CalendarBoard`,
  `MonthCalendar`), and UI primitives (`Modal`, `Toast`, `Spinner`, `Skeleton`, badges, states).
- **API/types** — `src/api/client.ts`, `src/types.ts` (new endpoints: lead script get/patch/generate,
  send-message; new `CallLog.provider`/`script` fields surfaced in types).
- Backend support for the dashboard: `crm/serializers.py`, `tenants/config_views.py`.
- **Tests** — `backend/api/tests/test_pipeline.py`, `backend/api/tests/test_isolation.py` touched.

---

## Configuration — turn Telnyx on
```bash
VOICE_PROVIDER=telnyx
TELNYX_API_KEY=KEY...
TELNYX_FROM_NUMBER=+1XXXXXXXXXX
TELNYX_TEXML_APP_ID=...        # {app_id} in /v2/texml/calls/{app_id}
TELNYX_PUBLIC_KEY=...          # Ed25519 webhook key
# optional: TELNYX_TTS_VOICE / TELNYX_TRANSCRIPTION_PROVIDER / TELNYX_LANGUAGE
```
Twilio stays the default — flip `VOICE_PROVIDER` back anytime. `VOICE_PUBLIC_BASE` is shared. In the
Telnyx portal: create a TeXML Application, buy/assign a number, point its webhook at `…/api/webhooks/telnyx`, create a v2 API key.

## Call flow (shared brain, swappable carrier)
```
Lead form → trigger_outbound_call() → [VOICE_PROVIDER]
  twilio → telephony.start_outbound_call        → Twilio dials → TwiML  <ConversationRelay>
  telnyx → telephony_telnyx.start_outbound_call → Telnyx dials → TeXML <ConversationRelay>
        (dial-time: snapshot Lead.call_script → CallLog.script)
                                   │
                    wss://…/voice/relay  (same handler, text in/out)
                                   │
        agent.respond() → OpenAI + tools (RAG, booking), guided by the call-script  ← unchanged brain
                                   │
        call ends → postcall.save_call() → CallLog (provider-aware key) + scoring
```

## Verification done
- `py_compile` on all changed Python files — **pass**.
- Telnyx TeXML rendered + parsed as well-formed XML; omits `interruptSensitivity` — **pass**.
- Ed25519 webhook scheme round-trip: valid accepted; tampered/wrong-timestamp rejected — **pass**.
- Full `manage.py check` / live call **not run here** (workspace lacks the project venv/deps).

## To run end-to-end (your environment)
1. `pip install -r backend/requirements.txt`
2. `python manage.py migrate`  (applies 0008)
3. `python manage.py check`
4. `uvicorn voice.relay_server:app --port 8001` + `ngrok http 8001` → set `VOICE_PUBLIC_BASE`.
5. `VOICE_PROVIDER=telnyx`, trigger a call ("Call now" or `POST /api/leads/intake` with `call_now=true`).
6. On the first Telnyx call, confirm `setup.callSid` + `interrupt.utteranceUntilInterrupt` arrive as expected
   (the documented `prompt`/`text` frames already match ours).

## Open follow-ups
- Per-tenant Telnyx fields on `TenantConfig` + Settings-UI toggle (currently global, with `getattr`-based overrides ready).
- One live Telnyx test call to confirm the (publicly undocumented) `setup`/`interrupt` field names.

---

### Files touched (recent session)
| Area | Files |
|---|---|
| Docs | grasshopperUsing.MD, callingProviders.MD, bestCallingApp.MD, CHANGES_TODAY.md |
| New code | backend/crm/services/telephony_telnyx.py, backend/voice/script.py, backend/crm/migrations/0008_…py |
| Backend modified | config/settings.py, .env.example, voice/tenancy.py, voice/relay_server.py, voice/postcall.py, voice/agent.py, crm/services/retell.py, crm/models.py, crm/serializers.py, api/auth.py, api/views.py, api/urls.py, requirements.txt, crm/tasks.py, voice/tools.py, voice/ingest.py, crm/services/{twilio_sms,email_send,google_calendar,sheets_sync}.py, tenants/config_views.py |
| Tests | backend/api/tests/test_pipeline.py, backend/api/tests/test_isolation.py |
| Frontend | src/api/client.ts, src/types.ts, src/pages/*, src/components/* (batch-written today) |
