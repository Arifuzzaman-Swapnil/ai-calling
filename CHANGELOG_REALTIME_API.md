# OpenAI Realtime (Speech-to-Speech) Upgrade

> **Status (2026-07-18): PARKED.** This changelog describes the fbnayem fork's Realtime
> engine. On the authoritative branch `integrate/phase1b-merge`, `voice/realtime.py` is
> parked and **unrouted**: `relay_server.py` does not import it or return `<Stream>`
> markup, the `TenantConfig.voice_mode` toggle does not exist on this tree, and the
> Settings "Voice Engine" dropdown was removed (`4c8d2c5`). Adoption is Phase 3. See
> `docs/ARCHITECTURE_CURRENT.md` (§5) and `docs/PARKED_MODULES.md`.

This document summarizes the changes made to introduce the OpenAI Realtime API engine alongside the existing ConversationRelay engine.

## Dual-Mode Architecture
- **Database Toggle:** Added `voice_mode` (`text` vs `realtime`) to `TenantConfig`. This allows instant switching between the two engines per tenant.
- **TeXML Routing (`relay_server.py`):** 
  - If `voice_mode` is `text`, the server returns Twilio `<ConversationRelay>`.
  - If `voice_mode` is `realtime`, the server returns a Twilio `<Stream>` instruction to pipe raw audio to our new `/voice/stream` WebSocket endpoint.

## Realtime Audio Bridge (`realtime.py`)
- **Direct OpenAI Connection:** Built a new bridge that takes raw Telnyx audio and streams it directly to `wss://api.openai.com/v1/realtime`.
- **Latency Reduction:** By bypassing the discrete text generation cycle, latency dropped from ~2.5s down to ~300-500ms.
- **Barge-in (Interruption) Handling:** Added logic that listens for `input_audio_buffer.speech_started` from OpenAI. When the caller speaks over the AI, the server instantly sends an `{"event": "clear"}` signal to Telnyx, immediately stopping the AI's audio playback.
- **Tool Adapter:** Re-wired the existing calendar scheduling and property lookup tools so that when the Realtime API requests a function call, the Python backend executes it and injects the result back into the audio stream perfectly.

## Settings UI
- **Frontend Dashboard:** Added a new "Voice Engine (Latency)" dropdown to the Settings page (`Settings.tsx`) allowing users to easily select their preferred engine.

## Fixes applied during testing
- Disabled `ping_interval` in the `websockets` connection because OpenAI's beta endpoint drops connections if it receives unexpected ping shapes.
- Simplified the `session.update` payload to prevent `beta_api_shape_disabled` errors caused by unsupported transcription parameters on the audio-only beta endpoint.
