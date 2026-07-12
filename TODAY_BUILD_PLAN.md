# Today's Build Plan — Transcript · Audio Recording · Playback · Call Summary

**Date:** 2026-07-13
**Scope (user's priority):** call transcript, audio recording, recording playback, and call summary — end to end, for both inbound and outbound calls.
**Companion doc:** [CODEBASE_AUDIT_2026-07-13.md](CODEBASE_AUDIT_2026-07-13.md) — the full verified audit this plan is built from.

---

## Where we stand (verified against code)

| Feature | Status today |
|---|---|
| Transcript capture | ✅ Both roles captured live — but saved **only at hangup**; greeting missing; flat text; lost on crash or anonymous caller |
| Audio recording | ❌ **Does not exist** on the live Twilio/Telnyx paths — nothing ever starts a recording, no webhook receives one |
| Recording playback | ❌ UI has only a dead external link (`recording_url` is never populated); no player, no media endpoint |
| Call summary | ⚠️ LLM prose summary works, but disposition is hardcoded to 2 values, sentiment/collected fields never set, inbound duration ≈ 0 |

The good news: the whole data pipeline (`CallLog` model → `CallLogSerializer` → lead-detail API → `types.ts` → `CallItem` UI) already carries `transcript`, `summary`, `recording_url`, `sentiment`, `duration_seconds`. **We only need to fix capture and presentation — no new plumbing.**

---

## P0-1 · Audio recording capture (backend) — ~2.5h

**Goal:** every real call (inbound + outbound, Twilio + Telnyx) produces a playable audio file we own.

New module **`backend/voice/recording.py`**:

1. **`start_recording(session)`** — called best-effort (thread, never blocks the call) from the relay `setup` handler (`backend/voice/relay_server.py:181`). Starting at relay-setup covers **both directions** with one code path (dial-time `record` params can't cover inbound):
   - **Twilio:** `client.calls(session.call_sid).recordings.create(recording_channels="dual", recording_status_callback=f"{PUBLIC_BASE}/api/webhooks/recording/twilio")` using `tenancy.twilio_creds(tenant)`.
   - **Telnyx:** TeXML REST `POST /v2/texml/Accounts/{account_sid}/Calls/{CallSid}/Recordings.json` with `RecordingStatusCallback` (⚠️ verify exact param names against the Telnyx TeXML docs while implementing; fallback: Call Control `record_start` action).
2. **Webhook receivers** (`backend/api/`):
   - new route `POST /api/webhooks/recording/twilio`
   - extend `telnyx_webhook` (`backend/api/views.py:253`) for the recording-saved callback.
   - Handler: **download the file immediately** (Twilio media needs HTTP basic auth with account SID/token; Telnyx links expire — never hot-link either) → save to `MEDIA_ROOT/recordings/<tenant_id>/<calllog_id>.mp3`.
3. **Model change** (one migration, `0011`):
   - `CallLog.recording_file = FileField(upload_to="recordings/", blank=True)` — keep `recording_url` for legacy Retell links.
   - (Ride-along from P0-3/P1: `transcript_json` JSONField + `direction` CharField in the same migration.)
4. **Reconciliation:** match the CallLog like `save_call` does (`backend/voice/postcall.py:43`): exact `f"{provider}:{CallSid}"` first, then latest row for lead+provider — but **include `ended` rows** (the callback usually arrives after hangup).
5. **Serving endpoint:** `GET /api/calls/<int:pk>/recording` — `IsAuthenticated` + tenant check → `FileResponse`.

**Files:** `backend/voice/recording.py` (new) · `backend/voice/relay_server.py` · `backend/api/views.py` · `backend/api/urls.py` · `backend/crm/models.py` + migration.

---

## P0-2 · Playback UI (frontend) — ~1h

**Goal:** click ▶ on any call and hear it inline.

- `CallItem` (`frontend/src/pages/LeadDetail.tsx:828`): on ▶ click, fetch `/api/calls/{id}/recording` through the existing axios client (JWT attaches automatically — a bare `<audio src>` cannot send the Bearer header) → `blob` → `URL.createObjectURL` → render `<audio controls>`.
- Show `duration_seconds` (already in the payload, currently unused in the UI).
- Keep the external-link fallback for legacy Retell `recording_url` rows.
- Add `has_recording: boolean` to `CallLogSerializer` + `frontend/src/types.ts` so the button only renders when a file exists.

**Files:** `frontend/src/pages/LeadDetail.tsx` · `frontend/src/api/client.ts` · `frontend/src/types.ts` · `backend/crm/serializers.py`.

---

## P0-3 · Transcript hardening + viewer — ~2h

**Goal:** no transcript is ever lost; transcripts have structure; the UI reads like a chat.

1. **Incremental persistence** — new `postcall.update_transcript(session)` (reuses `save_call`'s row-matching) called after each final turn in the relay `prompt` branch (`relay_server.py:209`). One tiny UPDATE per turn; a relay crash no longer loses the call, and the DB row shows a live transcript mid-call.
2. **Capture the greeting** — at relay `setup`, rebuild it via `tenancy.greeting(tenant, lead)` (the same call `_twiml` makes) and append `("assistant", greeting)` to `session.transcript` **and** `session.messages`. Re-check `agent.apply_interrupt` (`backend/voice/agent.py:395`) — its guard currently assumes the greeting is absent from `messages`; with the greeting present, a barge-in during the greeting now trims correctly instead of no-opping.
3. **Timestamps + structure** — extend transcript entries to `(role, text, iso_ts)`:
   - update tuple normalization in `Session.from_json` (`backend/voice/state.py:45`), the test-flow append (`backend/tenants/test_views.py:50`), and the flat-text join in `postcall.py:19`;
   - new `CallLog.transcript_json` JSONField (same migration as P0-1) + serializer + types. Keep the flat `transcript` TextField for search/back-compat.
4. **Never drop anonymous callers** — at relay `setup`, when an inbound caller ID can't be normalized, auto-create a placeholder Lead (raw From string as phone, tenant from the dialed number, `voice_consent=False`) so `save_call`'s early return (`postcall.py:15`) never discards a conversation.
5. **Chat-style viewer** — replace the `<pre>` dump (`LeadDetail.tsx:864`) with chat bubbles from `transcript_json` (fallback: split flat text on `^(user|assistant): `), with per-turn timestamps and a copy-all button.

**Files:** `backend/voice/relay_server.py` · `backend/voice/state.py` · `backend/voice/postcall.py` · `backend/voice/agent.py` · `backend/tenants/test_views.py` · `frontend/src/pages/LeadDetail.tsx`.

---

## P0-4 · Call summary quality — ~1.5h

**Goal:** the post-call record is accurate — real disposition, sentiment, extracted qualification data, correct duration.

1. **One structured LLM call** replaces `_ai_summary` (`backend/voice/postcall.py:128`) — JSON mode, returning:
   ```json
   {
     "summary": "3-5 sentence CRM note",
     "disposition": "booked_appointment | requested_callback | interested_not_ready | do_not_contact | wrong_number | qualified_manual_followup",
     "sentiment": "positive | neutral | negative",
     "collected": {"budget_min": null, "budget_max": null, "timeline": "", "target_locations": "", "property_type": "", "financing_status": ""},
     "follow_ups": ["..."]
   }
   ```
2. **Wire the fields:**
   - `summary` → `CallLog.summary` (UI unchanged);
   - `sentiment` → `CallLog.sentiment` (UI already renders it — currently dead);
   - `collected` → `CallLog.collected_fields` **and** onto the Lead by reusing `_apply_collected_to_lead` (`backend/api/views.py:292`) — move it to a shared module (`backend/crm/services/collected.py`) so the Retell webhook and postcall share one implementation. This also makes `score_lead`'s timeline-based hot/warm buckets reachable (today it's always called with `collected={}`).
   - `disposition` → validated against `Disposition.choices`, replacing the binary hardcode at `postcall.py:21`. If `session.appointment_id` is set, `booked_appointment` stays authoritative. If the LLM says `do_not_contact`, also set `lead.is_dnc` (closes a real compliance gap — today "never call me again" is scored as *qualified*).
3. **Duration fix** — stamp `session.started_at` (ISO string) at relay `setup`; `save_call` computes `duration_seconds` from it. Fixes inbound ≈ 0 s, removes outbound ring-time inflation, and corrects call-minute usage metering.
4. Keep the existing never-raise fallback chain (agent recap → first assistant line).

**Files:** `backend/voice/postcall.py` · `backend/voice/state.py` · `backend/crm/services/collected.py` (new) · `backend/api/views.py`.

---

## P1 · If time remains today

| Item | Why | Where |
|---|---|---|
| `GET /api/calls` (tenant-scoped, paginated) + a **Calls page** with player/summary/transcript | Today, reviewing calls means opening every lead one by one | `backend/api/` + new `frontend/src/pages/Calls.tsx` |
| `CallLog.direction` field (`inbound`/`outbound`) | Session knows the direction but the stored row loses it — rides the P0-1 migration | `backend/crm/models.py`, `postcall.py` |
| LeadDetail polls every ~5 s while a call is `ongoing` | Live transcript (from P0-3 incremental writes) appears without manual refresh | `frontend/src/pages/LeadDetail.tsx` |

---

## Suggested order of work

```
1. Migration (recording_file + transcript_json + direction)      — 15 min
2. P0-4 summary/duration (pure backend, testable via TestAgent)  — 1.5 h
3. P0-3 transcript hardening                                     — 2 h
4. P0-1 recording capture + webhooks + serving                   — 2.5 h
5. P0-2 playback UI + transcript viewer UI                       — 1.5 h
6. End-to-end test with a real Telnyx call                       — 45 min
```

Each block is independently shippable; if the day runs short, everything before the cut still works on its own.

---

## Verification checklist

1. `python manage.py migrate` → run Django + relay (`uvicorn voice.relay_server:app --port 8001`) + ngrok.
2. **During a live test call:** query `CallLog` mid-call — transcript should be growing turn by turn, first turn = the greeting.
3. **After hangup:**
   - recording webhook fired → file exists under `media/recordings/<tenant>/…`;
   - `GET /api/calls/<id>/recording` streams it; LeadDetail plays it inline;
   - `summary`, `sentiment`, `disposition`, `collected_fields` all populated; a "stop calling me" test call produces `do_not_contact` + `is_dnc=True`;
   - `duration_seconds` ≈ real talk time on **both** an inbound and an outbound call;
   - `transcript_json` has timestamps; chat viewer renders bubbles.
4. Simulate the recording callback with `curl` (signed payload) for a repeatable test; add tests beside `backend/api/tests/test_pipeline.py`.

---

## Not today (verified issues — tracked in the audit doc)

The audit confirmed ~40 issues beyond today's scope. The highest-impact ones to schedule next:

- **Google Calendar busy times never block AI availability** → double-booking over real meetings (`backend/crm/services/scheduling.py:121`), and sync is manual-only.
- **Google Meet link depends on the LLM calling `confirm_booking`** — `book_appointment` alone creates no event, no confirmation, no link (`backend/voice/tools.py:231`).
- **No Outlook/Microsoft 365 integration anywhere** — a from-scratch build.
- **Inbound SMS STOP webhook parses a payload shape Twilio never sends** — opt-outs never register (`backend/api/views.py:683`). Compliance.
- **Agent prompt references six tools that don't exist** on the live path (`end_call`, `transfer_call`, `mark_dnc`, …) — the agent promises actions it cannot take.
- **Hardcoded "Jahid Khan / Coldwell Banker" branding** leaks into every tenant's SMS/email/prompt.
- 24h/2h reminders defined but never sent · no answering-machine detection · Telnyx hangup-vs-relay race can mislabel completed calls as `no_answer` · RAG inlines only `faq.md` (website knowledge effectively unused in-call).

Full list with evidence: [CODEBASE_AUDIT_2026-07-13.md](CODEBASE_AUDIT_2026-07-13.md).
