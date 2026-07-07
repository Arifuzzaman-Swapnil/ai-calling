# Self-hosted AI Voice — Twilio ConversationRelay + OpenAI (no Retell)

The voice agent runs in **our own system**: Twilio handles the phone + speech (STT/TTS), our
FastAPI server runs the conversation with **OpenAI**, and it books on our native calendar. All the
CRM / scheduling / booking / dashboard code is reused.

```
Outbound: test_call / admin / intake → Twilio dials → /voice/twiml → <ConversationRelay wss://…/voice/relay>
          Twilio ⇄ wss ⇄ FastAPI(voice) ⇄ OpenAI(tools) ⇄ scheduling/booking → CRM
```

## What you need
1. **Twilio**: account + a **Voice-capable phone number** → Account SID, Auth Token.
2. **OpenAI**: an API key (platform.openai.com) with a little billing.
3. **ngrok** to expose the voice server.

## .env (backend)
```
VOICE_PROVIDER=twilio
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
TWILIO_ACCOUNT_SID=AC...
TWILIO_AUTH_TOKEN=...
TWILIO_FROM_NUMBER=+1...           # your Twilio voice number
VOICE_PUBLIC_BASE=https://<your-ngrok-id>.ngrok-free.dev   # ngrok of port 8001
VOICE_TTS_VOICE=en-US-Journey-O    # ConversationRelay voice (optional)
```

## Run (3 terminals)
```bash
# 1) Dashboard / REST API
python manage.py runserver                       # :8000

# 2) Voice server (Twilio ⇄ OpenAI bridge)
uvicorn voice.relay_server:app --port 8001       # :8001

# 3) Expose the voice server to Twilio
ngrok http 8001                                  # copy https URL → VOICE_PUBLIC_BASE
```
Health check: open `VOICE_PUBLIC_BASE/voice/health` → `{"status":"ok", ...}`.

## Make a call
```bash
python manage.py test_call --phone +1YOURNUMBER
```
Your phone rings → Hailey greets → asks day/time → checks availability → confirms name/email →
books → "you're all set". After the call: transcript + appointment in the dashboard (`/admin` or
the React app), times shown in ET.

## Inbound (optional)
In the Twilio number's settings → **A call comes in** → Webhook → `VOICE_PUBLIC_BASE/voice/twiml`
(GET/POST). Callers reaching the number get the same agent (resolved by phone).

## How it maps to the old Retell setup
| Retell concept | Here |
|---|---|
| Agent prompt | `knowledge/agent_prompt_realestate.md` (same file) |
| Custom functions | OpenAI tools in `voice/tools.py` (check_availability / book_appointment / confirm_booking / send_notification) |
| Dynamic variables | lead context injected in `voice/agent.system_prompt()` |
| Post-call webhook | `voice/postcall.save_call()` (transcript + score) |
| Outbound trigger | `crm/services/telephony.start_outbound_call()` (via `trigger_outbound_call`) |

## Troubleshooting
| Symptom | Fix |
|---|---|
| Call dials but silent / drops | `VOICE_PUBLIC_BASE` wrong, or uvicorn/ngrok not running; check `/voice/health`. |
| "OPENAI_API_KEY is not configured" | set it in `.env`, restart uvicorn. |
| Booking says "need date and time" | the model didn't pass them — it will ask again; fine. |
| Call never dials | `TWILIO_*` / `VOICE_PUBLIC_BASE` missing, or number not voice-capable; trial may need destination verification. |
| ngrok URL changed | update `VOICE_PUBLIC_BASE` + restart uvicorn. |
