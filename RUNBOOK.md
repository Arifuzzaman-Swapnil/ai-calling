# AI Calling System — Run & Live‑Call Runbook

How to run the platform locally and place a **real end‑to‑end AI call** (Telnyx **or** Twilio).
The system is: **Django/DRF** (CRM + API + webhooks, port **8000**) + a **FastAPI relay**
(`voice/relay_server.py`, port **8001**) that bridges the carrier's ConversationRelay ⇄ the OpenAI
brain ⇄ the native calendar. The same OpenAI brain drives every provider.

---

## 1. Prerequisites

- Python venv already provisioned at `backend/venv`, Node modules at `frontend/node_modules`.
- An **OpenAI API key** (required for the live brain, RAG, and pre‑call script generation).
- A carrier account: **Telnyx** (TeXML app + number) *or* **Twilio** (number).
- **ngrok** (or any public HTTPS tunnel) — the carrier must reach the relay and webhooks.

## 2. Configure `backend/.env`

Copy `backend/.env.example` → `backend/.env` and fill in. The minimum for a live call:

```bash
OPENAI_API_KEY=sk-...
VOICE_PROVIDER=telnyx           # or: twilio
VOICE_PUBLIC_BASE=https://<relay-ngrok-id>.ngrok-free.app   # the :8001 tunnel (https)
PUBLIC_BASE_URL=https://<api-ngrok-id>.ngrok-free.app        # the :8000 tunnel (https)

# Telnyx path (VOICE_PROVIDER=telnyx)
TELNYX_API_KEY=...
TELNYX_FROM_NUMBER=+1XXXXXXXXXX
TELNYX_TEXML_APP_ID=...          # TeXML Application id
TELNYX_PUBLIC_KEY=...            # base64 Ed25519 key for webhook verification

# Twilio path (VOICE_PROVIDER=twilio) — set these on the tenant in Settings → Telephony,
# or globally here:
TWILIO_ACCOUNT_SID=...
TWILIO_AUTH_TOKEN=...
TWILIO_FROM_NUMBER=+1XXXXXXXXXX

# Optional: a dedicated (often cheaper) model for pre-call script generation
SCRIPT_MODEL=                    # blank → uses OPENAI_MODEL
```

> Secrets have safe dev defaults and fail‑open only in `DJANGO_DEBUG=True` with no secret set;
> in production unsigned webhooks are rejected.

## 3. Start the services (4 terminals)

```bash
# 1) Django API (port 8000)
cd backend && ./venv/Scripts/python.exe manage.py migrate
./venv/Scripts/python.exe manage.py runserver 0.0.0.0:8000

# 2) FastAPI relay (port 8001) — does the live text↔LLM↔tools loop
#    Run from backend/ — relay_server.py calls django.setup() and needs this CWD.
cd backend && ./venv/Scripts/python.exe -m uvicorn voice.relay_server:app --port 8001

# 3) Frontend dashboard (port 5173)
cd frontend && npm run dev

# 4) Public tunnels — expose BOTH ports
ngrok http 8001     # → set VOICE_PUBLIC_BASE to this https URL  (TwiML/TeXML + /voice/relay)
ngrok http 8000     # → set PUBLIC_BASE_URL to this https URL    (/api/webhooks/telnyx, status)
```

Sanity checks: open `https://<relay-ngrok>/voice/health` → `{"status":"ok","wss":"wss://…/voice/relay"}`,
and the dashboard top bar shows a green **Live · Telnyx/Twilio** pill.

## 4. Point the carrier at us

- **Telnyx:** create a **TeXML Application**, set its **Voice webhook** to
  `https://<api-ngrok>/api/webhooks/telnyx`, assign your number to the app, and put the app id in
  `TELNYX_TEXML_APP_ID`. Outbound dialing fetches TeXML from `VOICE_PUBLIC_BASE/voice/twiml` automatically.
- **Twilio:** the outbound call sets the TwiML URL to `VOICE_PUBLIC_BASE/voice/twiml` automatically; no
  number webhook is needed for outbound. (For inbound, point the number's Voice webhook at the same URL.)

## 5. Place the test call

Either:

- **Dashboard:** create/open a lead (give it `voice_consent`), optionally open the **Call script**
  panel and **Generate** (or edit) the pre‑call Q&A, then click **Call now**. — or —
- **CLI:**
  ```bash
  cd backend && ./venv/Scripts/python.exe manage.py test_call --tenant-slug <slug> --phone +1XXXXXXXXXX
  ```

### What happens (the full flow)
1. Dialer (`crm/services/telephony*.py`) places the call, **snapshots the pre‑call script** onto the
   `CallLog`, and connects the call to `/voice/twiml` → `<ConversationRelay>` → `wss://…/voice/relay`.
2. The relay `setup` creates a session (carrying `provider`), `agent.init_session` injects the script
   into the system prompt, and the greeting is spoken.
3. Each caller utterance → STT → relay → `agent.respond` (OpenAI + tools: `check_availability`,
   `book_appointment`, `confirm_booking`, `lookup_info` via RAG) → reply → TTS.
4. Booking checks the native calendar, is conflict‑safe (atomic + locked), confirms verbally, and
   sends SMS/email.
5. On hangup, `voice/postcall.save_call` writes the transcript, disposition, duration, and lead score
   to the **same** `CallLog` row (matched by `provider:call_sid`).

### Watch it land
- **Lead detail** → call history (transcript, disposition, recording), the booked **appointment**, and
  any **messages** sent. `CallLog.status` moves `ongoing → ended`.

---

## 6. What was verified without a live call

- `cd backend && python manage.py test` → **19 pass** (incl. new tests: test‑mode bookings excluded
  from availability, double‑book guard, script shaping/injection, tenant isolation).
- **Relay protocol simulation** (mocked brain, no key needed): confirmed `setup` carries the provider,
  `last=false` partial prompts are **buffered** (not dropped), the final prompt is processed, interrupt
  is handled, and `postcall.save_call` runs on close.
- `cd frontend && npm run build` → clean `tsc` + production bundle; repo‑wide sweep confirms **zero
  emojis** and **zero light‑theme classes** in `src/`.

## 7. Pre‑call AI Q&A script API (new)

- `POST /api/leads/<id>/script/generate` — AI‑generate + save the draft.
- `GET|PATCH /api/leads/<id>/script` — view / edit the draft.
- The draft is snapshotted onto `CallLog.script` at dial time and injected into the live agent
  (`voice/script.py` → `voice/agent.init_session`). Editable from the **Call script** panel on Lead detail.
