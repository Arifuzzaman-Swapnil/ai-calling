# Best Calling App for Our AI — Decision & Integration Plan

**Question:** Of *all* the apps that give numbers + auto-call and let **our AI be the backend**, which is best?
**Answer: Telnyx** — specifically its **Conversation Relay**. It's a near drop-in for our current code and ~50%
cheaper than Twilio.

> In-depth research, June 2026, grounded in our own code. Sources at the end. Companion docs:
> [grasshopperUsing.MD](grasshopperUsing.MD) (why Grasshopper can't), [callingProviders.MD](callingProviders.MD) (broad list).

---

## 1. Verdict

We confirmed from the code that our system is a **text-relay consumer**: [relay_server.py](backend/voice/relay_server.py)
is a thin WebSocket that exchanges **text** (`prompt`/`voicePrompt` in, `text`/`token` out), and the actual brain is
[`agent.respond()`](backend/voice/agent.py) — OpenAI chat-completions + our booking/RAG tools. The provider only
needs to dial the lead and do speech (STT/TTS). That is *exactly* what Twilio ConversationRelay does for us today.

**Telnyx Conversation Relay does the same thing with the same message shape, at roughly half the price.** So we keep
our entire AI backend, tools, RAG, and multi-tenant logic untouched, change almost no relay code, and cut the
per-minute voice cost from ~**$0.014/min (Twilio)** to ~**$0.007/min (Telnyx)**. It's the clear "least rework + cost" pick.

---

## 2. The Two Ways to Keep Our AI as the Backend

| Model | How our AI drives the call | Who does STT/TTS | Fit with our code |
|---|---|---|---|
| **A. CPaaS text relay** (Telnyx Conversation Relay, Twilio today) | Provider streams **text**; our server replies with text from OpenAI | **Provider** | **Drop-in** — we already do this |
| **B. Managed AI + custom-LLM** (Retell, Vapi) | Provider runs the call but calls **our LLM endpoint** per turn | Provider | Works, but we adapt our WebSocket/endpoint to theirs |

Our [relay_server.py](backend/voice/relay_server.py) is built for **Model A**, which is why Telnyx wins on least rework.
The flow is identical to today — only *who dials and does speech* changes:

```
Today:   Lead form → our backend → Twilio dials → Twilio STT/TTS ⇄ (text) ⇄ our relay_server → agent.respond() → OpenAI
Telnyx:  Lead form → our backend → Telnyx dials → Telnyx STT/TTS ⇄ (text) ⇄ our relay_server → agent.respond() → OpenAI
                                   └── same WebSocket message shape, ~50% cheaper ──┘
```

**Why the message shape matches:** Telnyx Conversation Relay sends `{"type":"prompt","voicePrompt":"…","last":true}`
and accepts `{"type":"text","token":"…","last":true}` — the same events our relay already handles and sends.
*(Implementation note: confirm Telnyx's `setup`/`interrupt` field names against their docs and tweak the TeXML
builder — see §5.)*

---

## 3. Definitive Ranking — All Apps Researched

Scored on the only thing that matters for us: **can OUR AI be the backend**, and **how much rework**.

| # | App | Our AI = backend? | Integration model | Rework vs our code | ~All-in $/min | Notes |
|---|-----|:--:|---|---|:--:|---|
| **1** | **Telnyx** ⭐ | ✅ | **A — Conversation Relay (text)** | **Minimal** (keep relay+brain) | **~$0.007** voice | TeXML = TwiML-compatible; 99.999% SLA |
| **2** | **Retell** | ✅ | B — custom-LLM **WebSocket** | Low–medium (adapt WS; already a legacy path) | ~$0.13–0.31 | Numbers + carrier-verified caller ID + turn-taking handled |
| **3** | **Vapi** | ✅ | B — custom-LLM **OpenAI-compatible SSE** | Medium (expose OpenAI-style endpoint) | ~$0.15–0.40 | Max flexibility; needs latency tuning |
| 4 | SignalWire | ✅* | A-ish (raw audio / SWML) | High — no text relay, add STT/TTS | ~$0.003 voice | Easiest call-control migration (LaML/cXML) |
| 5 | Plivo | ✅* | raw audio WebSocket | High — add own STT/TTS | ~$0.01 | 190+ countries |
| 6 | Bandwidth | ✅* | raw audio (BXML) | High — add own STT/TTS | ~$0.004 voice | Carrier-grade, US-regulated |
| 7 | Vonage | ✅* | raw audio WebSocket | High — add own STT/TTS | ~$0.006 voice | Prebuilt ElevenLabs bridge |
| 8 | Infobip | ✅* | raw audio WebSocket | High — add own STT/TTS | quote | Enterprise/global |
| 9 | ElevenLabs Agents | ⚠️ | B — custom-LLM, **no numbers** (BYO Twilio/SIP) | Medium | ~$0.08+/min | Best voice quality; weakest telephony |
| ✗ | **Bland** | ❌ | proprietary LLM (no true BYO-LLM endpoint) | n/a | ~$0.09–0.14 | Their model decides what to say |
| ✗ | **Synthflow** | ❌ | BYO-**keys** only, no custom endpoint | n/a | ~$0.13–0.24 | No-code; not engineer-driven |

`✅* ` = technically yes, but only via **raw audio**, so we'd have to build our own STT/TTS pipeline (Deepgram +
ElevenLabs etc.) = real work. **Bland and Synthflow fail the test** — you can't point them at our OpenAI loop.

**Read:** Telnyx is #1 because it's the *only* alternative that keeps our text-relay code AND is cheaper. Retell is
the best fallback if we ever want a fully managed stack (it's already wired as a legacy provider here). Everything
in rows 4–8 means rebuilding the speech layer ourselves for no benefit over Telnyx.

---

## 4. Newer / Edge Options (for completeness)

- **Telnyx Voice AI Assistants** — run our **OpenAI-compatible LLM on Telnyx's backbone** (lower latency than an
  external relay). Worth a look later if we want Telnyx to host more of the loop.
- **Deepgram Voice Agent / Pipecat Cloud / Cartesia Line / Layercode / Jambonz** — frameworks/STT-TTS; **no numbers**
  (bring your own carrier). Only if we go self-hosted at high volume.
- **Sinch Voice Relay** (early access), **Azure Voice Live**, **Amazon Connect + Bedrock** — enterprise/edge; heavier lift.

None beats Telnyx for our "least rework + cost" goal today.

---

## 5. Integration Plan for Telnyx (mapped to our files)

Run Telnyx **besides** Twilio using the provider switch we already have.

1. **New service module** `backend/crm/services/telephony_telnyx.py`, mirroring
   [`start_outbound_call()`](backend/crm/services/telephony.py): place the call via Telnyx and attach TeXML that
   connects to our existing relay, carrying `lead_id`/`tenant_id`:
   ```xml
   <Response><Connect>
     <ConversationRelay url="wss://OUR_PUBLIC_BASE/voice/relay">
       <Parameter name="lead_id" value="123"/><Parameter name="tenant_id" value="1"/>
     </ConversationRelay>
   </Connect></Response>
   ```
2. **Extend the switch** in [`trigger_outbound_call()`](backend/crm/services/retell.py):
   ```python
   if settings.VOICE["PROVIDER"] == "twilio":
       from crm.services.telephony import start_outbound_call
       return start_outbound_call(lead, call_type=call_type)
   elif settings.VOICE["PROVIDER"] == "telnyx":
       from crm.services.telephony_telnyx import start_outbound_call
       return start_outbound_call(lead, call_type=call_type)
   ```
3. **Keep [relay_server.py](backend/voice/relay_server.py) as-is** (text loop + `agent.respond()`). Only:
   verify Telnyx's `setup`/`interrupt`/`prompt` field names against their docs, and adjust the TeXML builder
   `_twiml()` if Telnyx's relay verb/attributes differ from Twilio's.
4. **Config** — add Telnyx keys next to the Twilio block in `settings.VOICE` / `.env`:
   ```bash
   VOICE_PROVIDER=twilio          # twilio | telnyx
   TELNYX_API_KEY=
   TELNYX_CONNECTION_ID=          # / TeXML application
   TELNYX_FROM_NUMBER=+1XXXXXXXXXX
   ```
5. **Webhook handler** for Telnyx call events (answered/hangup), parallel to the existing one in
   [backend/api/views.py](backend/api/views.py), writing the same `CallLog` rows.
6. **Rollout** — set `VOICE_PROVIDER=telnyx` per tenant or use Telnyx as failover; the OpenAI brain is shared, so
   both providers behave identically to the caller.

**Effort estimate:** ~1 service file + 1 `elif` + 1 webhook + config + protocol verification. Small.

---

## 6. Cost Snapshot & Bottom Line

| | Telnyx (relay) | Twilio (today) | Retell | Vapi |
|---|:--:|:--:|:--:|:--:|
| Voice transport | ~$0.007/min | ~$0.014/min | ~$0.015/min | bring-your-own |
| STT/TTS | included | included | included | separate (~$0.04+) |
| LLM | **our OpenAI** | **our OpenAI** | our LLM | our LLM |
| **Typical all-in** | **~$0.01–0.02/min** | ~$0.02–0.03/min | ~$0.13–0.31/min | ~$0.15–0.40/min |
| Rework | **minimal** | — | low–med | medium |

**Bottom line:** Adopt **Telnyx Conversation Relay** as a second `VOICE_PROVIDER` beside Twilio. It keeps our AI the
backend, reuses our relay code and OpenAI brain, and roughly halves voice cost. Keep **Retell** in our back pocket if
we ever want a fully managed stack (carrier-verified caller ID, built-in turn-taking) — it's already a legacy path
in [retell.py](backend/crm/services/retell.py).

When you're ready, say the word and I'll implement the Telnyx provider (steps in §5).

---

### Sources
- Telnyx — [Conversation Relay (text over WebSocket)](https://telnyx.com/release-notes/conversation-relay-stream-text-websockets) · [TeXML/TwiML compatibility](https://developers.telnyx.com/docs/voice/programmable-voice/twiml-compatibility) · [Voice pricing](https://telnyx.com/pricing/voice-api) · [vs Twilio](https://telnyx.com/resources/telnyx-vs-twilio-which-voice-api-is-better) · [Voice AI Assistants w/ any OpenAI-compatible LLM](https://telnyx.com/resources/run-telnyx-voice-ai-assistants-with-any-open-ai-compatible-llm)
- Retell — [custom LLM WebSocket](https://docs.retellai.com/api-references/llm-websocket) · [outbound calls](https://docs.retellai.com/deploy/outbound-call)
- Vapi — [custom LLM (OpenAI-compatible)](https://docs.vapi.ai/customization/custom-llm/using-your-server) · [pricing](https://www.cloudtalk.io/blog/vapi-ai-pricing/)
- Raw-audio CPaaS — [SignalWire `<Stream>`](https://developer.signalwire.com/compatibility-api/cxml/voice/stream/) · [Plivo audio streaming](https://www.plivo.com/docs/voice/audio-streaming/overview) · [Bandwidth media streaming](https://www.bandwidth.com/products/media-streaming/) · [Vonage WebSocket](https://developer.vonage.com/en/voice/voice-api/concepts/websockets)
- Bland (proprietary LLM) — [send call API](https://docs.bland.ai/api-v1/post/calls) · Synthflow (BYO-keys) — [LLM setup](https://help.synthflow.ai/synthflow-ai/creating-your-agent/llms)
- Twilio baseline — [ConversationRelay](https://www.twilio.com/en-us/products/conversational-ai/conversationrelay) · [voice pricing](https://www.twilio.com/en-us/voice/pricing/us)
