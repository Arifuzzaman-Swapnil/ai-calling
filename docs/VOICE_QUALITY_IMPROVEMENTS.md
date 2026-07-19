# Voice & Call-Quality Improvements

**Date:** 2026-07-19 · **Branch:** `feat/voice-quality-clear-audio` · **Status: DONE — clear audio + reduced silence, verified on live calls.**

## What the user reported

Live calls had three problems: (1) the TTS **sound wasn't clear**, (2) pronunciation was **too fast**,
and (3) **long silences between turns** while the agent "thought". This document records what was
changed to fix them, what was investigated and ruled out, and how it was verified.

## Changes shipped

### 1. Clearer voice — Telnyx **NaturalHD** (`24fc9b9`)
- The tenant's configured voice was `Telnyx.Ultra.<uuid>` — a **custom voice that no longer exists
  on the Telnyx account**, so our voice allowlist silently downgraded every call to the basic
  `Telnyx.Natural.abbie`. That downgrade was the root cause of the unclear sound.
- Switched the tenant (and the global default `settings.TELNYX["TTS_VOICE"]`) to
  **`Telnyx.NaturalHD.astra`** — Telnyx's premium tier ("exceptional clarity", more natural pacing).
  Validated by synthesizing sample audio through the Telnyx TTS API before rollout.

### 2. No dead air on tool round-trips — instant filler (`24fc9b9`)
- The worst silence was the agent going quiet for ~3+ seconds during a knowledge lookup
  (`lookup_info` measured at ~3.3s) or a calendar check, because `agent.respond()` blocks on the
  tool + a follow-up model call before it speaks.
- Added an `on_tool_start` hook to `agent.respond()`; the relay now speaks a short, **preemptible**
  filler the instant the model decides to use a tool (e.g. *"Sure, let me look that up for you."*),
  and the real answer preempts it the moment it's ready. Tool-specific lines are mapped in
  `agent.filler_for_tools()`.

### 3. Inbound calls that dropped / greeted wrong (`ef21234`, plus the Telnyx-side `voice_url` fix)
- Inbound calls were dropping after ~5s because the Telnyx TeXML application's stored `voice_url`
  pointed at a **stale ngrok domain**. Updated it (via the Telnyx API) to the live relay
  `…/voice/twiml?provider=telnyx&tenant_id=8`, so inbound reaches the relay and resolves the tenant.
- The greeting was outbound-only ("this is Alex **calling on behalf of**…"), wrong for someone who
  dialed *us*. `tenancy.greeting()` is now **direction-aware**: inbound gets a receptionist opener
  ("thanks for calling…"), outbound is byte-identical.

### 4. Call recording (context — landed just before this work, `cdd134b`)
- Recordings now capture reliably: Telnyx auto-records each call, and the relay fetches the finished
  audio from the native `GET /v2/recordings` API keyed by `call_session_id`. This is what let us
  **verify the improvements above by transcribing a real call** (see Verification).

## Investigated and ruled out — speech rate

The user asked for **slower** pronunciation. Telnyx **ConversationRelay has no speech-rate control**:
- Its TTS **reads SSML aloud** rather than honoring it — verified by transcribing synthesized audio:
  `<prosody rate='90%'>` came back as *"prosody rate equal 90 percent"* and `<break time='600ms'/>`
  as *"ktayn equals 600 manas"*.
- `speed`/`rate` request parameters are ignored; ElevenLabs (the only alt provider) supports only the
  `<phoneme>` SSML tag, not rate.
- **Conclusion:** pace is governed by the *voice choice*, not a rate knob. NaturalHD's clearer,
  more measured delivery is the practical answer. A materially slower voice would require switching
  TTS providers — a larger change to weigh separately.

## Verification

- **Live inbound + outbound test calls** after the relay was restarted onto the new code.
- Pulled the outbound call's **recording and transcribed it**; the transcript confirms both the
  NaturalHD voice was used (no downgrade warning) and the filler played in place of the old silence:
  > "What time is available? **Sure, let me look that up for you.** Consultations are by appointment…"
  > "1 p.m.? **Let me check the calendar for you.** Wednesday, July 22nd at 1 p.m. Eastern is available."
- The outbound call completed a full booking flow; the inbound call connected (no drop).

## Deferred (optional next steps)

- **Reply streaming** — have the agent start speaking on its first sentence instead of after
  composing the whole reply (shaves ~1s off every turn). Held back deliberately: true streaming +
  tool-calling is the one change that could break calls if done carelessly, and with the filler
  already covering the worst gaps it wasn't needed for the felt improvement.
- **`lookup_info` (KB/RAG) speed-up** — the lookup itself is still ~3.3s; now masked by the filler,
  so lower priority. Could cache the query embedding / cap top-k to cut real latency + cost.

## Files changed

`config/settings.py` (NaturalHD default), `voice/agent.py` (filler hook + `filler_for_tools`),
`voice/relay_server.py` (filler wiring, direction-aware greeting call), `voice/tenancy.py`
(direction-aware greeting), and tenant config data (`telnyx_tts_voice`). Recording/inbound context:
`voice/recording.py`, and the Telnyx TeXML app `voice_url` (account-side, via API).
