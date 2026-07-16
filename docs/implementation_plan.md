# Voice Engine Audit & Improvement Roadmap

I have conducted a full audit of the newly implemented **OpenAI Realtime API (Speech-to-Speech)** architecture. Moving away from text-based conversation relays was a massive step forward for latency. However, to make this system truly *enterprise-grade*, there are several areas we can still improve.

## Current State Summary
- **Latency:** Excellent (~300-500ms).
- **Interruption Handling:** Good (Implemented basic barge-in using `event: clear`).
- **Tool Execution:** Functional (Realtime API natively hooks into our Python backend tools).
- **Reliability:** Moderate (Relies entirely on OpenAI's beta WebSockets staying open).

---

## User Review Required

> [!IMPORTANT]
> Please review the proposed improvements below. Let me know which of these areas you would like to prioritize next, and I can generate an implementation plan for them!

---

## Proposed Improvements

### 1. Context & Long-Call Management (Critical)
**The Problem:** The OpenAI Realtime API has a strict token limit per session. If a user stays on the phone for 15+ minutes, the audio context will exceed the model's memory limit, and the call will abruptly drop with an error.
**The Solution:** Implement an automatic "Context Summarizer." When the session hits 70% capacity, we instruct the AI to summarize the conversation so far, clear the old audio tokens from memory, and inject the text summary back into the context. This allows calls to last indefinitely.

### 2. Audio Observability & Call Recordings
**The Problem:** We currently only save the text transcript of the call. If the AI hallucinates or if there's a dispute, we don't have the actual audio recording of the conversation.
**The Solution:** 
- Tell Telnyx/Twilio to natively record the call via TwiML: `<Record action="/voice/recording-callback" />`
- Download the MP3 after the call ends, upload it to AWS S3 / Google Cloud Storage, and link it to the CRM's `CallLog` page so you can play it back in the dashboard.

### 3. Graceful Tool Failure Handling
**The Problem:** If the calendar API goes down or the database locks up during a tool call (e.g., booking an appointment), our code currently just throws a raw Python error back to OpenAI. The AI might actually say out loud: *"I received a 500 Internal Server Error."*
**The Solution:** Build a robust `try/except` wrapper around the tool execution adapter. If a tool fails, we return a standardized hidden message to the AI: *"System Error: The calendar is currently down. Apologize to the user and ask to call them back later."*

### 4. VAD (Voice Activity Detection) Tuning per Tenant
**The Problem:** Right now, the AI waits 500ms (`silence_duration_ms`) before assuming the user has finished speaking. For fast talkers, this is great. For elderly callers or people who pause to think, the AI will interrupt them constantly.
**The Solution:** Expose `silence_timeout` as a slider on the frontend Settings page. Allow tenants to customize how "patient" their specific AI agent is.

### 5. Multi-Language Speech Recognition
**The Problem:** The current setup assumes English. If a caller speaks Spanish, the AI might try to force-interpret it as English gibberish before switching over.
**The Solution:** We can inject the tenant's `primary_language` setting into the OpenAI connection payload, or configure the TeXML `<Stream>` to pass language hints so the AI is primed to speak the correct language instantly.

### 6. Fallback Routing (High Availability)
**The Problem:** The OpenAI Realtime API is still in beta and occasionally suffers outages or rate limits.
**The Solution:** If the WebSocket to OpenAI fails to connect within 2 seconds, our server should automatically catch the failure and fallback to the old `ConversationRelay` (Text Mode) so the call doesn't drop.
