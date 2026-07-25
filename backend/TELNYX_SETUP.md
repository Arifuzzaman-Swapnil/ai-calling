# Telnyx Integration Guide

Wire your **Telnyx account** to this AI calling platform. The Telnyx provider is **already coded and
verified** — outbound dialing (`crm/services/telephony_telnyx.py`), the TeXML `<ConversationRelay>`
builder + WebSocket loop (`voice/relay_server.py`), Ed25519 webhook verification (`api/auth.py`), and
the call‑events webhook (`api/views.py` → `/api/webhooks/telnyx`). Telnyx's Conversation Relay protocol
and webhook signing **match this backend exactly**, so this is purely **account configuration + wiring**.

---

## 1. Architecture — how your website talks to Telnyx

```
Your website form ──POST /api/leads/intake (call_now=true)──►  Django :8000
                                                                  │ trigger_outbound_call()
                                                                  ▼
                        POST https://api.telnyx.com/v2/texml/calls/{TEXML_APP_ID}
                              {From, To, Url=<relay>/voice/twiml?...&provider=telnyx}
                                                                  │
                              Telnyx dials the lead, then fetches your TeXML from:
                                                                  ▼
                        Relay :8001  /voice/twiml → <Connect><ConversationRelay url="wss://relay/voice/relay">
                                                                  │  (Telnyx does STT + TTS)
                        Relay :8001  /voice/relay (WebSocket) ◄───┤  in:  {type:"prompt", voicePrompt}
                              agent.respond() → OpenAI + tools  ──►  out: {type:"text", token}
                                                                  │
                        Call ends → Telnyx → Django :8000  POST /api/webhooks/telnyx (call.hangup)
                              + relay postcall.save_call() → CallLog + transcript + scoring
```

**You need two public HTTPS URLs:** one for the **relay (:8001)** and one for **Django (:8000)**.

---

## 2. Collect 4 values from the Telnyx portal

### 2a. API Key → `TELNYX_API_KEY`
**Account Settings → Keys & Credentials → API Keys → Create API Key** (use **V2**). Copy it now
(shown once; starts with `KEY...`).

### 2b. A voice phone number → `TELNYX_FROM_NUMBER`
**Numbers → Buy Numbers** → search a number, ensure it's **Voice**-capable → buy. Store in **E.164**
(e.g. `+12025550123`). This is your caller‑ID "From".

### 2c. TeXML Application → `TELNYX_TEXML_APP_ID`
**Voice → Programmable Voice → Call Control / TeXML Applications → Create TeXML App**:
- Name it (e.g. "AI Calling Relay").
- **"Send a TeXML webhook to the URL"** → `https://<your-django-ngrok>/api/webhooks/telnyx`
  (you get this URL in Step 3 — come back and paste it). Method **POST**.
- **Outbound Settings → assign an Outbound Voice Profile** (required for outbound calls). None yet?
  **Voice → Outbound Voice Profiles → New**, name it, attach your number/connection, save — then pick it here.
- Save, open the app, copy its **Application ID** (this is the `{connection_id}` in the dial URL).
- **Assign your number to this app:** **Numbers → My Numbers → (your number) → Voice/Connection →
  Connection = this TeXML Application.**

### 2d. Webhook signing Public Key → `TELNYX_PUBLIC_KEY`
**Account Settings → Keys & Credentials → Public Key** tab → copy the base64 **Ed25519** public key.
The backend verifies `telnyx-signature-ed25519` over `"{timestamp}|{body}"` with it.

---

## 3. Expose your backend publicly (two tunnels)

Telnyx must reach **both** services. With ngrok (two terminals):

```bash
ngrok http 8001     # → https URL → VOICE_PUBLIC_BASE  (relay: TeXML + WebSocket)
ngrok http 8000     # → https URL → PUBLIC_BASE_URL     (Django: webhooks)
```

Then set the **TeXML app webhook (Step 2c)** to `https://<8000-url>/api/webhooks/telnyx`.

> Free ngrok URLs change on every restart — re‑paste them into `.env` **and** the TeXML app each time,
> or reserve a static domain (ngrok paid / a real host).

---

## 4. Fill `backend/.env`

```bash
OPENAI_API_KEY=sk-...                 # required — the live brain + RAG + script generation
VOICE_PROVIDER=telnyx                 # flip the system to Telnyx
VOICE_PUBLIC_BASE=https://<8001-ngrok>.ngrok-free.app    # relay (no trailing slash)
PUBLIC_BASE_URL=https://<8000-ngrok>.ngrok-free.app      # Django webhooks

TELNYX_API_KEY=KEY...
TELNYX_FROM_NUMBER=+1XXXXXXXXXX
TELNYX_TEXML_APP_ID=...               # the TeXML Application ID from 2c
TELNYX_PUBLIC_KEY=...                 # base64 Ed25519 from 2d
# optional (defaults are fine):
TELNYX_TTS_VOICE=Telnyx.Natural.abbie
TELNYX_TRANSCRIPTION_PROVIDER=deepgram
TELNYX_LANGUAGE=en
```

---

## 5. Run everything (4 processes + the 2 tunnels)

```bash
# Django API
cd backend && ./venv/Scripts/python.exe manage.py migrate
./venv/Scripts/python.exe manage.py runserver 0.0.0.0:8000
# FastAPI relay (the live loop) — run from backend/, relay_server.py calls django.setup()
cd backend && ./venv/Scripts/python.exe -m uvicorn voice.relay_server:app --port 8001
# Frontend dashboard
cd frontend && npm run dev
```

Sanity check: `https://<8001-ngrok>/voice/health` → `{"status":"ok",...}`, and the dashboard top bar
shows a green **Live · Telnyx** pill.

---

## 6. How your website triggers a call

- **Built-in public form:** the `/apply` page POSTs to `POST /api/leads/intake`. With **voice consent
  checked** and `call_now=true`, it auto‑dials via Telnyx.
- **Your own website form:** POST to `https://<8000-ngrok>/api/leads/intake` with
  `{ tenant: "<your-tenant-slug>", first_name, phone, voice_consent: true, call_now: true, ... }`.
- **Manual:** dashboard → Lead detail → (optionally **Generate** the pre‑call script) → **Call now**.
  Or CLI: `python manage.py test_call --tenant-slug <slug> --phone +1XXXXXXXXXX`.

---

## 7. Place a test call & watch it

Trigger a call to **your own phone**: you should be dialed, hear the greeting, talk, and have the agent
respond / book. In the dashboard → **Lead detail** see the transcript, disposition, and any appointment;
`CallLog.status` goes `ongoing → ended`.

---

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `"VOICE_PUBLIC_BASE or … from-number not configured"` | `VOICE_PUBLIC_BASE` or `TELNYX_FROM_NUMBER` blank in `.env`. |
| Call never places / 4xx from Telnyx | No **Outbound Voice Profile** on the TeXML app, number not assigned to the app, or **no account balance**. |
| Webhook **401 invalid signature** | Wrong/empty `TELNYX_PUBLIC_KEY`, or the TeXML app webhook URL isn't your `:8000` tunnel. |
| Dialed but **silent / no AI** | Relay `:8001` not reachable — `VOICE_PUBLIC_BASE` must be the **:8001** tunnel and the relay must be running (`/voice/health`). |
| `"Voice call skipped … consent/window"` | Lead needs `voice_consent=true` and the call must be inside `CALL_WINDOW_START_HOUR..END_HOUR`. |
| General | Use Telnyx's **Debugging** section in the portal to inspect each call's events + delivery failures. |

---

## 9. Good to know

- **Compliance enforced**: DNC/consent gates + calling‑window guard (TCPA) — keep `voice_consent` honest.
- **Cost**: ~$0.007/min voice on Telnyx + your OpenAI usage; keep a small balance on the account.
- **Per-tenant**: config falls back to the global `.env`; per‑tenant Telnyx fields can be added later
  (the code reads them via `getattr`).
- **Switch back to Twilio** anytime with `VOICE_PROVIDER=twilio`; `VOICE_PUBLIC_BASE` is shared.

### Reference docs
- Telnyx Conversation Relay — https://telnyx.com/products/conversation-relay
- Conversation Relay release notes — https://telnyx.com/release-notes/conversation-relay-stream-text-websockets
- Configuring TeXML Applications — https://support.telnyx.com/en/articles/4374050-configuring-call-control-texml-applications-voice-api
- Initiate an outbound TeXML call API — https://developers.telnyx.com/api/call-scripting/initiate-texml-call
- API Keys — https://support.telnyx.com/en/articles/4305158-api-keys-and-how-to-use-them
- Webhook signature / Public Key — https://support.telnyx.com/en/articles/4334722-how-to-leverage-webhooks
