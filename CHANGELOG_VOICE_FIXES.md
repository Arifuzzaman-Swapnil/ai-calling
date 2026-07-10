# Voice Relay & Telephony Updates

This document summarizes the changes and fixes applied to the AI Calling system to get the live Telnyx calls functioning with the custom ConversationRelay server.

## 1. Network & Telephony Routing Fixes
- **Root Cause Identified:** The system was configured to use `VOICE_PUBLIC_BASE=https://your-ngrok-id.ngrok-free.dev`, which meant Telnyx could dial the phone but had no AI brain to stream the conversation with.
- **Resolution:** 
  - Booted the FastAPI relay server (`voice.relay_server:app`).
  - Set up an authenticated **ngrok** tunnel exposing port 8001 to the internet.
  - Updated `backend/.env` to point `VOICE_PUBLIC_BASE` to the live ngrok URL.
  - Verified that Telnyx successfully fetches the TeXML from `/voice/twiml` and connects to the WebSocket at `/voice/relay`.

## 2. OpenAI Model Stability
- Upgraded the LLM engine in `backend/.env` from `gpt-4o-mini` to `gpt-4o` for better reasoning and voice flow.
- Attempted to use `gpt-5.6-luna`, but reverted to `gpt-4o` after verifying through relay server logs that the OpenAI API rejected the 5.6 model with a 404 (model not found/not accessible).
- Synchronized the `PlatformSetting.openai_model` in the database to match `gpt-4o`.

## 3. Real Estate Agent Prompt Tuning
- **Issue:** The AI agent was aggressively refusing to provide property information, treating it as a "restricted" live listing request, and shutting down the conversation.
- **Resolution:** Modified `backend/knowledge/agent_prompt_realestate.md` to instruct the AI to handle property inquiries conversationally. 
- The AI is now instructed to say that the team has many options available and to proactively ask the caller about their preferences (budget, location, bedrooms) before offering to schedule the consultation.
- Synchronized the updated markdown prompt into the database's `TenantConfig.agent_prompt` and all active `AgentPrompt` models so it takes effect on live calls immediately.

## Next Steps
As discussed, the current architecture uses discrete text-based turn-taking over WebSockets, which inherently introduces latency and prevents natural backchanneling (e.g., the AI saying "mhm" while listening). 

The agreed-upon next phase is to architect a migration to **OpenAI's native Speech-to-Speech (Realtime) API** to achieve ultra-low latency and human-like interruptions/backchanneling.
