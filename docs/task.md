# OpenAI Realtime API Upgrade

- `[x]` 1. Database & Configuration Updates
  - `[x]` Add `voice_mode` to `TenantConfig` (models.py).
  - `[x]` Add `voice_mode` reader to `voice/tenancy.py`.
  - `[x]` Add `OPENAI_REALTIME_MODEL` to `settings.py`.
  - `[x]` Generate and apply database migrations.
- `[x]` 2. TwiML/TeXML Routing
  - `[x]` Update `_twiml` in `relay_server.py` to route to `<Stream>` for realtime mode.
- `[x]` 3. Realtime Audio WebSocket Endpoint
  - `[x]` Create `backend/voice/realtime.py` for bridging Telnyx ↔ OpenAI.
  - `[x]` Add `/voice/stream` endpoint to `relay_server.py`.
- `[x]` 4. Tool Execution & Post-Call Processing
  - `[x]` Implement tool adapter in `realtime.py`.
  - `[x]` Implement transcript saving when the call ends.
