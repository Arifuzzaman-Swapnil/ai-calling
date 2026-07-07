# Using Grasshopper Besides Twilio — Feasibility & Config

**Question:** Can [Grasshopper](https://grasshopper.com/) run my AI calling flow alongside Twilio?
**Short answer:** **No — not the AI flow.** Grasshopper can sit *beside* Twilio as a normal business
phone line, but it **cannot** be a second engine for our automated, website-driven calls.

> Researched June 2026 against Grasshopper/GoTo official docs, the GoTo Developer Center, and
> independent reviews. Sources are linked throughout.

---

## 1. Verdict & TL;DR

Our AI calling system works because **Twilio ConversationRelay** streams the live call audio to our
server over a WebSocket; we transcribe it, send the text to OpenAI, and send the reply back for Twilio
to speak. That loop lives in [backend/voice/relay_server.py](backend/voice/relay_server.py) (`/voice/twiml`
+ `/voice/relay`) and [backend/voice/agent.py](backend/voice/agent.py). **Every dynamic question/answer
depends on real-time programmable audio.**

**Grasshopper has no developer API of any kind** — no way to start a call from code, no webhooks, no SMS
API, and no audio streaming. So the parts of our project that matter are simply not possible on it.

### Your 4 conditions vs Grasshopper

| # | Your condition | Grasshopper | Why |
|---|----------------|:-----------:|-----|
| 1 | Collect leads on the website | ✅ already works | Done by our own form → `POST /api/leads/intake`. Grasshopper isn't involved. |
| 2 | Programmatically send the number/info to the provider to trigger a call | ❌ impossible | No API exists to push a lead or place a call. |
| 3 | Provider calls the lead; questions/answers generated from the website | ❌ impossible | No programmatic outbound calling, no IVR/script injection. |
| 4 | Real-time voice in → user details back → fetch next question | ❌ impossible | No media streaming, no speech hooks, no webhooks. |

**Conditions 2–4 cannot be built on Grasshopper.** It is a phone system for *humans*, not a platform for
*code*. Keep Twilio as the engine; use Grasshopper (if you want it) only for human-facing phone needs.

---

## 2. What Grasshopper Is — and Its Hard Limits

Grasshopper (owned by GoTo) is a **virtual phone system for small businesses and solo operators**. It is
designed so a person can run a professional phone presence from their cell phone — not so software can
drive calls.

**What it does (for people):**
- Local, toll-free, and vanity business numbers
- Call forwarding / routing to your mobile or desktop
- Voicemail with (AI) transcription
- Business texting — sent manually from the app
- Auto-attendant / custom greetings, extensions
- Call recording, basic call analytics
- Mobile + desktop apps

**Plans (2026):** True Solo **$14/mo** · Solo Plus **$25/mo** · Small Business **$55/mo**
(add-ons for extra numbers/extensions). See [pricing](https://grasshopper.com/blog/phone-system-pricing).

**The blockers for our use case:**

| Capability we need | Grasshopper |
|--------------------|:-----------:|
| Public developer API (call control) | ❌ none — [confirmed](https://www.quo.com/blog/grasshopper-review/) |
| Place outbound calls from code | ❌ |
| Webhooks / call events to our server | ❌ |
| SMS API (programmatic) | ❌ texting is manual only |
| Real-time media streaming (TTS/STT injection) | ❌ nothing like [Twilio Media Streams](https://www.twilio.com/docs/voice/media-streams) |
| Integrations (Zapier/Make/CRM) | ❌ only Google Voice forwarding — [details](https://www.quo.com/blog/grasshopper-integrations/) |

There is no API documentation anywhere in the [Grasshopper support center](https://support.grasshopper.com/),
and multiple independent reviews state plainly that *"Grasshopper doesn't offer an API."*

---

## 3. Realistic Options

### Option A — Recommended: keep Twilio for AI, use Grasshopper as a *human* line
Twilio stays the calling/AI engine exactly as today. Grasshopper plays to its strength: a branded business
number for **inbound** calls, human call-backs, voicemail, and manual texting. Leads that ask to "speak to
a person," or call your published number, land in Grasshopper and ring a human. **No code integration — and
no integration is even possible — but it complements the system cleanly.**

### Option B — GoTo Connect (NOT Grasshopper) if you want a GoTo-family *programmable* provider
GoTo Connect is Grasshopper's bigger sibling (same parent). Unlike Grasshopper, it **does** have a
[Developer Center](https://developer.goto.com/GoToConnect):
- **Devices & Calls API** — [make/receive calls](https://developer.goto.com/guides/GoToConnect/17_HOW_makeAndReceiveCallsUsingDevicesAndCallsApi/)
- **Call Events / Notification Channel API** — [event webhooks over WebSocket](https://developer.goto.com/guides/GoToConnect/15_HOW_useCallEventsApi/)
- **SMS API** — [send texts](https://developer.goto.com/guides/GoToConnect/12_Send_SMS/)

**But its WebSocket carries *events, not audio*** — to get media you must act as a WebRTC endpoint (SDP
negotiation), and there is **no Twilio-Media-Streams equivalent**. So GoTo Connect can do call control +
DTMF ("press 1") menus + SMS, but it **cannot run our real-time, LLM-driven voice conversation**. It would
be more work and a worse fit than Twilio for condition 4.

### Option C — A second *AI-capable* provider
If the real goal is provider redundancy for the AI flow (not Grasshopper specifically), the drop-in
candidates are **Retell** (already a legacy path in our code), **Vapi**, or **Telnyx** — all expose
real-time media + outbound APIs comparable to Twilio.

| | Grasshopper | GoTo Connect | Twilio (current) |
|---|:--:|:--:|:--:|
| Start calls from code | ❌ | ✅ | ✅ |
| Event webhooks | ❌ | ✅ | ✅ |
| SMS API | ❌ | ✅ | ✅ |
| Real-time AI voice (media streaming) | ❌ | ❌ | ✅ |
| Fits our website-driven Q&A | ❌ | ❌ (DTMF only) | ✅ |

---

## 4. "Which Config" — Concrete Setup

### If you adopt Option A (Grasshopper as a human line) — **zero backend changes**
1. Buy a Grasshopper number and plan.
2. Set call forwarding to your team's phone(s); record greeting/voicemail.
3. Publish it as your "talk to a human" number; optionally forward Grasshopper → your Twilio number
   (or vice-versa) so missed AI calls reach a person.
4. Nothing to wire in this repo — Grasshopper has no API to integrate with.

### If you later add a real *programmable* second provider (e.g., GoTo Connect / Retell / Vapi)
The codebase is already shaped for this. The provider is chosen by `settings.VOICE["PROVIDER"]` and routed in
[`trigger_outbound_call()`](backend/crm/services/retell.py). To add one:

1. Create `backend/crm/services/<provider>.py` exposing the same entry point Twilio uses in
   [telephony.py](backend/crm/services/telephony.py):
   ```python
   def start_outbound_call(lead, call_type: str = "qualify") -> dict: ...
   ```
2. Extend the switch in `trigger_outbound_call()`:
   ```python
   if settings.VOICE["PROVIDER"] == "twilio":
       from crm.services.telephony import start_outbound_call
       return start_outbound_call(lead, call_type=call_type)
   elif settings.VOICE["PROVIDER"] == "gotoconnect":
       from crm.services.gotoconnect import start_outbound_call
       return start_outbound_call(lead, call_type=call_type)
   ```
3. Add credentials alongside the existing Twilio block in `settings.VOICE` / `.env`:
   ```bash
   VOICE_PROVIDER=twilio            # twilio | retell | gotoconnect
   # GoTo Connect (example — NOT Grasshopper; Grasshopper has no API)
   GOTO_CLIENT_ID=
   GOTO_CLIENT_SECRET=
   GOTO_FROM_NUMBER=+1XXXXXXXXXX
   ```
4. Add a webhook handler for that provider's call events (parallel to the existing Retell webhook in
   [backend/api/views.py](backend/api/views.py)).

> ⚠️ **Grasshopper cannot be plugged into step 1–4 — it has no API.** Only GoTo Connect / Retell / Vapi /
> Telnyx can. And remember: only Twilio-style providers support the real-time media our Q&A needs.

### Bottom line
- **Keep Twilio** as the AI calling engine — it is the only one of these that supports our website-driven,
  real-time voice Q&A.
- **Grasshopper can live beside it** purely as a human business line — useful, but not part of the automated flow.
- **If you want a programmable backup, choose GoTo Connect, Retell, Vapi, or Telnyx — not Grasshopper.**

---

### Sources
- Grasshopper has no API / integrations — [Quo review](https://www.quo.com/blog/grasshopper-review/), [Quo integrations](https://www.quo.com/blog/grasshopper-integrations/)
- Grasshopper features & pricing — [grasshopper.com](https://grasshopper.com/), [pricing](https://grasshopper.com/blog/phone-system-pricing)
- GoTo Connect Developer Center — [calls](https://developer.goto.com/guides/GoToConnect/17_HOW_makeAndReceiveCallsUsingDevicesAndCallsApi/), [events](https://developer.goto.com/guides/GoToConnect/15_HOW_useCallEventsApi/), [SMS](https://developer.goto.com/guides/GoToConnect/12_Send_SMS/)
- Twilio Media Streams (what our AI flow relies on) — [docs](https://www.twilio.com/docs/voice/media-streams)
