# Calling Providers Besides Twilio — Apps That Give Numbers + Auto-Call

**Goal:** Find apps that, like Twilio, give us **phone numbers**, place **automated outbound calls**, and stream
the **live call audio** to our backend — while our own website keeps generating the questions/answers (OpenAI +
RAG + booking). We want to run one *besides* Twilio, not replace our AI logic.

> Researched June 2026 against vendor docs. Sources linked throughout. We confirmed Grasshopper can't do this
> (no API) in [grasshopperUsing.MD](grasshopperUsing.MD) — this doc is the realistic answer.

---

## 1. What We Actually Need — and the One Feature That Decides It

A provider must supply four things: **(1)** phone numbers, **(2)** a programmatic outbound-call API, **(3)**
real-time call audio, **(4)** webhooks/events to our server. Every serious CPaaS below does all four.

**The deciding detail is *how* the audio reaches us**, because our call loop in
[backend/voice/relay_server.py](backend/voice/relay_server.py) is built on **Twilio ConversationRelay**: Twilio
does the speech-to-text and text-to-speech, and only sends/receives **text** over the WebSocket. Our code never
touches raw audio — it just passes text to OpenAI ([backend/voice/agent.py](backend/voice/agent.py)) and sends
text back. So providers split into two groups:

| Audio model | What it means for us | Rework |
|---|---|---|
| **Text relay** (provider does STT/TTS, we exchange text) | Same shape as ConversationRelay today | **Minimal — near drop-in** |
| **Raw media streaming** (provider sends raw audio over WebSocket) | We must add our own STT + TTS (e.g. Deepgram + ElevenLabs) | **Moderate — new audio pipeline** |

This single distinction is why **Telnyx is our #1** — it's the only major Twilio alternative with a *text relay*
equivalent, so our existing brain plugs straight in.

---

## 2. #1 Recommended — Telnyx

Telnyx is a full Twilio-style CPaaS (numbers in 100+ countries, programmatic outbound calls, webhooks, SMS) — and
critically it has **[Conversation Relay](https://telnyx.com/release-notes/conversation-relay-stream-text-websockets)**,
a direct equivalent of Twilio's: *"Telnyx manages the voice transport, real-time STT, and TTS, while your
application handles the language model and business logic"* — it streams **transcribed text over WebSocket**, no
media pipeline required. That means our [relay_server.py](backend/voice/relay_server.py) text loop stays as-is.

- **Numbers + outbound:** programmatic provisioning + [Call Control API](https://developers.telnyx.com/docs/voice/programmable-voice/media-streaming).
- **Drop-in for us:** Conversation Relay (text) ⇒ minimal code change; raw [Media Streaming](https://developers.telnyx.com/docs/voice/programmable-voice/media-streaming) also available if we ever want our own STT/TTS.
- **Migration:** [**TeXML is TwiML-compatible**](https://developers.telnyx.com/docs/voice/programmable-voice/twiml-compatibility) — most call flows port with little/no rewrite.
- **Cost:** outbound voice ~**$0.002/min vs Twilio ~$0.014/min** (~7× cheaper) — see [Telnyx vs Twilio](https://telnyx.com/resources/telnyx-vs-twilio-which-voice-api-is-better).

**Verdict:** Best fit by a wide margin for "keep our AI brain." Add it as a second provider beside Twilio (§6).

---

## 3. #2 — SignalWire

The **fastest call-control migration**: SignalWire's
[Compatibility API is Twilio LaML/cXML-compatible](https://signalwire.com/blogs/product/how-to-switch-from-twilio-to-signalwire)
— you can often migrate call flows by swapping the Account SID/token and base URL, near zero code change.

- **Numbers + outbound:** [REST provisioning](https://developer.signalwire.com/sdks/agents-sdk/signalwire-integration/phone-numbers/) + Create Call / SWML.
- **AI turn:** uses SWML's built-in AI **or** raw [`<Stream>` audio over WebSocket](https://developer.signalwire.com/compatibility-api/cxml/voice/stream/). There is **no exact text-relay equivalent of ConversationRelay**, so the conversation leg needs adaptation (their AI layer, or add our own STT/TTS).
- **Cost:** SIP/voice ~**$0.003/min**, local numbers ~$0.50/mo — [up to ~50% cheaper than Twilio](https://signalwire.com/signalwire-vs-twilio).

**Pick SignalWire if:** you value the near-zero call-control migration and SIP/low-latency, and are willing to
adapt the AI turn. **Pick Telnyx if:** you want the conversation leg to stay a drop-in (most likely our case).

---

## 4. Others at a Glance

All give numbers + outbound API + **raw** bidirectional media streaming + webhooks — but **no text relay**, so
you'd add your own STT/TTS. Choose these only if Telnyx/SignalWire don't fit.

| Provider | Notable for | Real-time audio | ~Voice price (US) | Migration from Twilio |
|---|---|---|---|---|
| **[Plivo](https://www.plivo.com/docs/voice/audio-streaming/overview)** | 190+ countries, low SMS cost | Raw bidirectional WebSocket (+$0.004/min) | ~$0.0085/min | Moderate (no TwiML) |
| **[Bandwidth](https://www.bandwidth.com/products/media-streaming/)** | Carrier-grade, owns network; [OpenAI Realtime demo](https://www.bandwidth.com/blog/openai-realtime-api-integrations/) | Raw bidirectional WebSocket | ~$0.010/min | Moderate (BXML) |
| **[Vonage](https://developer.vonage.com/en/voice/voice-api/concepts/websockets)** | [Audio Connector SDK (2026)](https://developer.vonage.com/en/blog/introducing-audio-connector-sdk-and-pipecat-serializer-for-ai-audio-apps) | Raw bidirectional WebSocket | Per-second; quote | Harder (NCCO) |
| **[Infobip](https://www.infobip.com/docs/api/channels/voice/calls/media-stream)** | Global CPaaS; direct OpenAI Realtime SIP | WebSocket (media replacement) | Custom quote | Harder |

---

## 5. Capability Matrix

| Provider | Numbers | Outbound API | Real-time audio | **Text relay (STT/TTS handled)** | Webhooks | ~Price vs Twilio | Twilio migration |
|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| **Telnyx** ⭐ | ✅ | ✅ | ✅ | ✅ **Conversation Relay** | ✅ | ~7× cheaper | Easy (TeXML) |
| **SignalWire** | ✅ | ✅ | ✅ | ⚠️ SWML AI only | ✅ | ~4–5× cheaper | Easiest (LaML/cXML) |
| **Plivo** | ✅ | ✅ | ✅ (raw) | ❌ | ✅ | ~40% cheaper | Moderate |
| **Bandwidth** | ✅ | ✅ | ✅ (raw) | ❌ | ✅ | ~28% cheaper | Moderate |
| **Vonage** | ✅ | ✅ | ✅ (raw) | ❌ | ✅ | quote | Harder |
| **Infobip** | ✅ | ✅ | ✅ (raw) | ❌ | ✅ | quote | Harder |
| *Twilio (today)* | ✅ | ✅ | ✅ | ✅ ConversationRelay | ✅ | baseline | — |

⭐ = matches our architecture with the least rework.

---

## 6. How It Plugs Into Our Codebase

Our code is already built for multiple providers — `settings.VOICE["PROVIDER"]` selects one and
[`trigger_outbound_call()`](backend/crm/services/retell.py) routes to it. Adding Telnyx *besides* Twilio:

1. **New service module** `backend/crm/services/telephony_telnyx.py`, mirroring the Twilio entry point in
   [telephony.py](backend/crm/services/telephony.py):
   ```python
   def start_outbound_call(lead, call_type: str = "qualify") -> dict: ...
   ```
2. **Extend the switch** in `trigger_outbound_call()`:
   ```python
   if settings.VOICE["PROVIDER"] == "twilio":
       from crm.services.telephony import start_outbound_call
       return start_outbound_call(lead, call_type=call_type)
   elif settings.VOICE["PROVIDER"] == "telnyx":
       from crm.services.telephony_telnyx import start_outbound_call
       return start_outbound_call(lead, call_type=call_type)
   ```
3. **Keep the relay text-based.** Because Telnyx Conversation Relay is text in/out like Twilio's, the loop in
   [relay_server.py](backend/voice/relay_server.py) barely changes — point the call's relay/TeXML URL at our
   `/voice/relay` WebSocket and keep sending text tokens to OpenAI as we do now.
4. **Config / `.env`** — add Telnyx keys next to the Twilio block in `settings.VOICE`:
   ```bash
   VOICE_PROVIDER=twilio          # twilio | telnyx | signalwire
   TELNYX_API_KEY=
   TELNYX_CONNECTION_ID=
   TELNYX_FROM_NUMBER=+1XXXXXXXXXX
   ```
5. **Webhook handler** for Telnyx call events, parallel to the existing one in
   [backend/api/views.py](backend/api/views.py).

This is exactly the "besides Twilio" setup you wanted: flip `VOICE_PROVIDER` per tenant or for failover, with the
same OpenAI brain behind both.

---

## 7. Footnote & Bottom Line

- **If you ever want to offload the AI too** (not your current choice): managed platforms **Retell** (already a
  legacy path in this repo) or **Vapi** run the whole call + speech + LLM and call back to your API via
  function-calling/webhooks — less infra, but you re-implement your prompt/RAG/booking on their platform.
- **Self-hosting** (LiveKit / Pipecat / Asterisk) only pays off at high call volume; not worth the ops burden for a small team yet.

**Bottom line:** Add **Telnyx** as a second `VOICE_PROVIDER` beside Twilio — it gives you numbers + auto-calling +
a ConversationRelay-style **text** stream, so your website keeps driving the Q&A with almost no rewrite, at a
fraction of Twilio's per-minute cost. Keep **SignalWire** in mind if effortless call-control migration matters more
than a drop-in conversation leg.

---

### Sources
- Telnyx Conversation Relay — [release notes](https://telnyx.com/release-notes/conversation-relay-stream-text-websockets) · [Media Streaming](https://developers.telnyx.com/docs/voice/programmable-voice/media-streaming) · [TeXML/TwiML compatibility](https://developers.telnyx.com/docs/voice/programmable-voice/twiml-compatibility) · [vs Twilio](https://telnyx.com/resources/telnyx-vs-twilio-which-voice-api-is-better)
- SignalWire — [switch from Twilio](https://signalwire.com/blogs/product/how-to-switch-from-twilio-to-signalwire) · [`<Stream>`](https://developer.signalwire.com/compatibility-api/cxml/voice/stream/) · [vs Twilio](https://signalwire.com/signalwire-vs-twilio)
- Plivo — [audio streaming](https://www.plivo.com/docs/voice/audio-streaming/overview) · Bandwidth — [media streaming](https://www.bandwidth.com/products/media-streaming/) · Vonage — [WebSocket voice](https://developer.vonage.com/en/voice/voice-api/concepts/websockets) · Infobip — [media stream API](https://www.infobip.com/docs/api/channels/voice/calls/media-stream)
- Managed AI platforms — [Retell outbound](https://docs.retellai.com/deploy/outbound-call) · [Vapi custom LLM](https://docs.vapi.ai/customization/custom-llm/using-your-server)
