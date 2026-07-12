# Inbound Call Flow — Function-by-Function Reference

What happens when someone **calls YOUR Telnyx number** (`+1 202 846 0303`), documented down to
the exact functions and line numbers. (Line numbers are as of this writing; use the function
names as the stable anchor.)

---

## 0. The big picture

```
Caller dials +1 202 846 0303
        │
Telnyx receives the call → looks up the TeXML Application assigned to that number
        │
①  POST <Voice webhook URL>  =  https://<relay-ngrok>/voice/twiml     (relay :8001)
        │     twiml() → _twiml(): tenant from To, LEAD FROM CALLER'S NUMBER (From),
        │     direction="inbound", personalized greeting, <ConversationRelay> TeXML
        ▼
②  Telnyx speaks the welcomeGreeting, opens WebSocket → wss://<relay>/voice/relay
        │     relay(): "setup" → Session(direction=inbound, lead_id=…) → agent.init_session()
        ▼
③  LIVE LOOP: caller speech → {"type":"prompt"} → agent.respond() → OpenAI + tools
        │     (lookup_info / check_availability / book_appointment / reschedule_appointment)
        │     reply → {"type":"text"} → Telnyx TTS speaks it
        ▼
④  Caller hangs up → WebSocket closes → _finalize() → postcall.save_call()
        │     AI summary + transcript + CallLog + lead score
        ▼
⑤  (parallel) Telnyx call.hangup webhook → POST /api/webhooks/telnyx  (Django :8000, optional)
```

**Required setup for inbound to work:**
1. Telnyx portal → your TeXML app → **Voice webhook URL** = `https://<relay-ngrok>/voice/twiml`
   (method POST). Without this, ① never reaches your server.
2. A **TenantPhoneNumber** row mapping `+12028460303 → jahid-khan` (already seeded) — this is
   how the dialed number picks the right tenant/brand.
3. Relay (`:8001`) + ngrok running.

---

## 1. Entry point — the TeXML webhook

### `twiml(request)` — [voice/relay_server.py:145-163](voice/relay_server.py#L145-L163)
`@app.api_route("/voice/twiml", methods=["GET", "POST"])`

| Lines | What it does |
|---|---|
| 150-152 | Reads `lead_id`, `tenant_id`, `provider` from the query string. **On an inbound call these are absent** (Telnyx only POSTs its standard fields), so `provider` falls back to `settings.VOICE["PROVIDER"]` (= telnyx). |
| 153-154 | Reads **`To`** (your Telnyx number) and **`From`** (the caller's number) from query params. |
| 155-161 | If missing there, re-reads both from the **POST form body** — Telnyx sends inbound data as form fields. |
| 162 | Calls `_twiml(...)` in a worker thread (Django ORM is sync). |
| 163 | Returns the generated XML as `text/xml` — this is what Telnyx executes. |

### `_twiml(lead_id, tenant_id, to_number, provider, from_number)` — [voice/relay_server.py:55-142](voice/relay_server.py#L55-L142)
The brain of call setup. Line by line:

| Lines | What it does |
|---|---|
| 69 | **Direction detection:** `direction = "outbound" if lead_id else "inbound"`. An explicit `lead_id` query param only exists when *we* dialed; its absence marks the call **inbound**. This flag drives which conversation flow the AI follows. |
| 71 | `tenancy.resolve_tenant(tenant_id)` → Tenant by id (None on inbound). |
| 72-74 | Load the lead by id if given (outbound path). |
| 75-76 | **Inbound tenant routing:** still no tenant → `_tenant_for_number(to_number)` maps the **dialed number → tenant** (see §1a). This is how the call gets Jahid's brand and not another tenant's. |
| 79-91 | **Inbound caller-ID lookup (the "memory" step):** no lead yet + we have `From` → `normalize_phone(from_number)` ([crm/utils/validate.py](crm/utils/validate.py)) → query `Lead.objects.filter(phone=e164)` **tenant-scoped** (line 85-86) → newest match (line 87). Found → `lead_id = lead.id` (line 89) so the live session loads this lead's history. Unknown caller → `lead` stays `None` (handled as a new inquiry). |
| 93 | `tenancy.greeting(tenant, lead)` → the **first spoken line**, personalized with the lead's first name (see §1b). Quotes sanitized for XML. |
| 94-99 | Builds `<Parameter>` elements passed into the WebSocket `setup` message: **`provider`** (line 94), **`direction`** (line 95 — inbound/outbound), **`lead_id`** (line 96-97, only if resolved), **`tenant_id`** (line 98-99). |
| 101-123 | **Telnyx TeXML attributes:** tenant voice via `tenancy.telnyx_voice(tenant)` (line 107), `language` + `transcriptionProvider=deepgram` (lines 111-112), barge-in (`interruptible`, lines 113-114), and a nested `<Language>` element pinning **Deepgram `nova-3`** STT (lines 118-123) for accented-English accuracy. |
| 124-133 | (Twilio-flavored attributes when `provider=twilio` — same protocol.) |
| 135-142 | Assembles the final XML: `<Response><Connect><ConversationRelay url="wss://…/voice/relay" welcomeGreeting="…">` + `<Language>` + `<Parameter>`s. `_wss_url()` (lines 40-42) derives the WebSocket URL from `VOICE_PUBLIC_BASE`. |

### 1a. `_tenant_for_number(to_number)` — [voice/relay_server.py:45-52](voice/relay_server.py#L45-L52)
- Line 51: `TenantPhoneNumber.objects.filter(e164=to_number)` → the owning tenant.
- Backing model: **`TenantPhoneNumber`** — [tenants/models.py:130](tenants/models.py#L130) (`e164` unique, FK `tenant`). Seeded: `+12028460303 → jahid-khan`.

### 1b. `tenancy.greeting(tenant, lead)` — [voice/tenancy.py:74-84](voice/tenancy.py#L74-L84)
- Line 77: pulls the lead's **first name** → `" Naim"`.
- Lines 78-80: if the tenant set a custom `welcome_greeting` (Settings → Agent), uses it with the
  `{name}` placeholder substituted — this is what Jahid's tenant uses.
- Lines 81-84: otherwise the default branded line.
- Result: a **known caller is greeted by name in the very first sentence**, before any AI turn.

---

## 2. The live conversation — WebSocket relay

### `relay(ws)` — [voice/relay_server.py:171-236](voice/relay_server.py#L171-L236)
`@app.websocket("/voice/relay")` — Telnyx ConversationRelay connects here after the greeting.

| Lines | Message | What it does |
|---|---|---|
| 181-192 | **`setup`** (once) | Reads `customParameters` (the `<Parameter>`s from §1). `state.get_or_create(callSid, lead_id, tenant_id, phone=msg["from"], provider, direction)` builds the per-call **Session** (line 183-190); `agent.init_session(session)` builds the AI's system prompt **with the lead's history** (line 191); `state.save` persists (line 192). |
| 194-215 | **`prompt`** (each caller utterance) | Line 199-202: interim transcripts (`last=false`) are **buffered**, not dropped. Line 205: final text (falls back to the buffered partial if the final is empty). Line 209: **`agent.respond(session, user_text)`** — the AI turn (§3). Line 213-215: reply sent back as `{"type":"text","token":…,"last":true,"interruptible":true}` → Telnyx speaks it. |
| 217-225 | **`interrupt`** (caller barges in) | `agent.apply_interrupt(session, utteranceUntilInterrupt)` ([voice/agent.py:395](voice/agent.py#L395)) trims the last assistant turn to only the words actually heard. |
| 227-228 | **`error` / `close`** | Ends the loop. |
| 234-236 | (finally) | `_finalize(session)` → post-call save (§5). |

### `Session` dataclass — [voice/state.py:23-45](voice/state.py#L23)
Per-call state (Redis or in-memory): `call_sid, lead_id, tenant_id, phone, provider`,
**`direction` (line 33 — "inbound"/"outbound", drives the flow)**, `messages` (OpenAI history),
`transcript`, `appointment_id`, `script`, `summary`, `is_test`.
Helpers: `get_or_create` (line 69), `save` (line 84, sliding TTL), `pop` (line 90).

---

## 3. The AI brain — how it "remembers" the caller

### `agent.init_session(session)` — [voice/agent.py:312-321](voice/agent.py#L312-L321)
- Resolves tenant + lead (`tools.get_lead`, §3a), the pre-call script if any, then seeds
  `session.messages` with **`system_prompt(lead, tenant, script, direction=session.direction)`**
  (line 321) — the inbound flag flows straight into the prompt.

### `system_prompt(...)` — [voice/agent.py:252-…](voice/agent.py#L252)
Assembles, in order (line 258+): the tenant's base prompt → **`_direction_context`** → date/calendar
context → caller context (name/phone/email/interest) → **`_history_context`** → call-script → KB rules.

### `_direction_context(direction)` — [voice/agent.py:230-249](voice/agent.py#L230-L249)
- Lines 233-236 (**inbound**): injects *"THIS IS AN INBOUND CALL — the customer called US. Follow
  the INCOMING CALL FLOW: greet warmly, find out what they need, and help."*
- Lines 237-249 (outbound): the opposite — never ask "how can I help you?", lead the call.

### `_history_context(lead)` — [voice/agent.py:198-227](voice/agent.py#L198-L227)  ← the memory
- Lines 205-209: fetches the lead's **most recent call with a transcript** → injects its date +
  **AI summary** (e.g. *"Last call (Jul 07): Naim wants a 3-bed in Queens…; booked a buyer
  consultation."*).
- Lines 210-217: fetches the **next upcoming booked appointment** → injects
  *"UPCOMING appointment: Buyer consultation on Friday July 10 at 10:00 AM (they can reschedule
  it — use the reschedule_appointment tool)."* (time shown in the appointment's timezone).
- Line 226: wraps it under *"## Returning caller — known history (greet them warmly BY NAME…)"*.

### The prompt's INCOMING CALL FLOW — [knowledge/agent_prompt_realestate.md:119-133](knowledge/agent_prompt_realestate.md#L119-L133)
The behavioral script the AI follows on inbound calls: (1) greet by name, (2) use known history —
don't re-qualify, (3) reschedule via the tool + offer only the 2 alternatives on conflict,
(4) handle cancel/new-booking/questions with the standard tools; unknown caller → new inquiry.
*(Also seeded into the Jahid tenant's `TenantConfig.agent_prompt`.)*

### `agent.respond(session, user_text)` — [voice/agent.py:342-…](voice/agent.py#L342)
One turn: append user text → OpenAI chat-completions with `tools.OPENAI_TOOLS` → execute any tool
calls via `tools.run_tool` → return speakable text (empty-reply guard included).

---

## 4. Tools available during an inbound call — [voice/tools.py](voice/tools.py)

| Tool (schema) | Handler | What it does on inbound |
|---|---|---|
| `reschedule_appointment(date,time)` (schema line 80) | **`_reschedule_appointment`** — [tools.py:267](voice/tools.py#L267) | Finds the caller's **next upcoming booked appointment** → `scheduling.reschedule_booking` (conflict-checked). Taken → returns the **2 nearest** alternatives only. Success → `notify_booking(email_kind="reschedule_confirm")` → updated SMS/email **and the Google Calendar event is moved** (patch, §crm/tasks.notify_booking). |
| `check_availability(date,time)` | `_check_availability` — [tools.py:181](voice/tools.py#L181) | Real calendar lookup; on conflict offers 2 nearest slots. |
| `book_appointment(...)` | `_book_appointment` | New booking (shared `crm/services/booking.book_for_lead`) → confirmation + Meet link email. |
| `lookup_info(query)` | `_lookup_info` | RAG over the tenant's knowledge base (services, areas, contact). |
| `send_notification(summary)` | `_send_notification` | Stashes the agent's recap on the session → folded into the CallLog summary. |
| — | **`get_lead(session)`** — [tools.py:130](voice/tools.py#L130) | Resolves the session's lead by `lead_id`, else by the **caller's phone** (tenant-scoped), else **creates** one — so even an unknown inbound caller becomes a lead automatically. |
| — | `run_tool` — [tools.py:350](voice/tools.py#L350) | Dispatch + speakable error handling (BookingError / network / generic). |

---

## 5. After the caller hangs up

### `_finalize(session)` — [voice/relay_server.py:239-249](voice/relay_server.py#L239-L249)
Marks the session ended, removes it from the store (`state.pop`), calls `postcall.save_call`.

### `postcall.save_call(session)` — [voice/postcall.py:13-…](voice/postcall.py#L13)
- Builds the full transcript; reconciles with the **dial-time CallLog** (or creates one for pure
  inbound, keyed `telnyx:<CallSid>`); sets provider/status/disposition.
- **`_ai_summary(session, transcript)`** — [voice/postcall.py:128](voice/postcall.py#L128): the LLM
  writes a 3-5 sentence CRM note (what they wanted, key answers, outcome, follow-ups) → stored on
  `CallLog.summary` — this is exactly what `_history_context` reads on their NEXT call.
- Duration + call-minute usage metering; `score_lead` updates the lead; any pending no-answer
  retry is cleared (`lead.next_retry_at = None`).

### (Parallel, optional) `telnyx_webhook(request)` — [api/views.py:253](backend/api/views.py#L253)
Telnyx also POSTs lifecycle events to `/api/webhooks/telnyx` (Django :8000, if its URL is public):
- Signature check: **`verify_telnyx_webhook`** — [api/auth.py:77](api/auth.py#L77) (Ed25519 over
  `"{timestamp}|{body}"` with `TELNYX_PUBLIC_KEY`).
- On `call.hangup`: transcript present → `status="ended"`; **no transcript** (never answered) →
  `mark_no_answer(call)` ([crm/services/scheduler.py](crm/services/scheduler.py)) → lead
  "Didn't pick up" + 2h auto-retry. The relay's own finalize covers answered inbound calls even
  without this webhook.

---

## 6. WebSocket message protocol (both directions)

**Telnyx → relay:**
```json
{"type":"setup","callSid":"…","from":"+8801705730417","customParameters":{"provider":"telnyx","direction":"inbound","lead_id":"14","tenant_id":"17"}}
{"type":"prompt","voicePrompt":"I want to move my appointment","last":true}
{"type":"interrupt","utteranceUntilInterrupt":"Sure, your appointment is on Fri—"}
{"type":"close"}
```
**Relay → Telnyx:**
```json
{"type":"text","token":"Of course! What day and time works better?","last":true,"interruptible":true}
```

---

## 7. What the caller actually experiences

**Known lead (e.g. Naim) calls +1 202 846 0303:**
1. Instantly hears: *"Hi Naim, this is Hailey, a virtual assistant … how can I help today?"* (greeting personalized before any AI turn — §1b)
2. Says: *"I need to move my Friday appointment."*
3. AI (already knowing the booking from §3 `_history_context`): *"Of course — I see your buyer
   consultation on Friday July 10 at 10 AM. What day and time suits you better?"*
4. Reschedules via `reschedule_appointment` → conflict → offers exactly 2 alternatives → confirms →
   **updated email/SMS + Google Calendar event moved**.
5. Hangs up → transcript + AI summary + updated lead saved; visible on the dashboard Lead page.

**Unknown caller:** greeted generically, treated as a new inquiry; `get_lead` creates a lead from
their caller ID, and the standard qualification/booking flow runs.

---

*Verified by simulation: an inbound-style session for a seeded lead greeted by name, referenced the
existing booking, and successfully moved it (DB-confirmed) with the 2-alternative fallback path.*
