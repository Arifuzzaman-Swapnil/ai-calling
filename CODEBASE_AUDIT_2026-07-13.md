# Codebase Audit — 2026-07-13

**Method:** 10-agent audit — 5 readers covered every project file line by line (voice pipeline, CRM/data, API/webhooks, frontend, docs/config), then 5 adversarial verifiers re-checked every claimed gap against the code with repo-wide searches. Every finding below is **confirmed with file:line evidence** (a few were *adjusted* — corrected in place). Duplicate findings across readers were merged.

**How the system actually works (baseline):** Twilio/Telnyx **ConversationRelay** does carrier-side STT+TTS and exchanges *text only* over a WebSocket with the FastAPI relay (`backend/voice/relay_server.py`). A synchronous OpenAI chat-completions agent with tools drives the conversation (`backend/voice/agent.py`, default `gpt-4o-mini`). No audio media ever reaches the app. Django + DRF serve the CRM API; the relay process also hosts the DB scheduler. The Retell path still exists in code but is legacy.

Severity: 🔴 critical · 🟠 high · 🟡 medium · ⚪ low

---

## 1 · Audio recording — 🔴 the feature does not exist

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 1.1 | 🔴 | **No call is ever recorded on the live paths.** Twilio dial passes no `record` param; Telnyx dial body is only `{From, To, Url}`; the generated TwiML/TeXML is only `<Connect><ConversationRelay>`; no `record_start` call exists anywhere. | `crm/services/telephony.py:49-53`, `telephony_telnyx.py:53-58`, `voice/relay_server.py:135-142` |
| 1.2 | 🔴 | **No webhook can receive a finished recording.** `telnyx_webhook` handles only `call.hangup`; there is no Twilio recording/status callback route at all. | `api/views.py:253-282`, `api/urls.py` |
| 1.3 | 🔴 | `CallLog.recording_url` is written **only by the legacy Retell webhook** — dead code for the current stack. | `crm/models.py:254`, `api/views.py:221` |
| 1.4 | ⚪ | Even Retell recordings are hot-linked provider URLs — never downloaded/persisted to owned storage. | `api/views.py:221`, `config/settings.py:123` |

Because ConversationRelay delivers text only, the relay can never self-record — recording **must** be requested carrier-side (Twilio recordings API / Telnyx TeXML recordings) and consumed via webhook. → `TODAY_BUILD_PLAN.md` P0-1.

## 2 · Recording playback — 🔴 nothing to play, no way to play it

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 2.1 | 🔴 | Frontend renders only a bare `<a target="_blank">` around `recording_url` — no `<audio>` player. Since 1.3, the link **has never rendered for a real call**. | `frontend/src/pages/LeadDetail.tsx:842-852` |
| 2.2 | 🟠 | No backend media proxy or signed-URL endpoint; no auth strategy for media (frontend uses JWT Bearer, which `<audio src>` cannot send). Admin has the same bare link. | `api/urls.py`, `crm/admin.py:51-56` |

→ P0-1 (serving endpoint) + P0-2 (player).

## 3 · Transcript — ✅ captured, ⚠️ fragile and lossy

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 3.1 | 🟠 | **Persisted only at hangup** (`_finalize → save_call` in the WebSocket `finally`). A relay crash/redeploy mid-call loses the entire conversation — per-turn `state.save` writes only to Redis/memory, orphaned Redis sessions expire after `VOICE_SESSION_TTL=3600` and nothing ever flushes them. The stale sweep then mislabels the call `no_answer`. | `voice/relay_server.py:234-249`, `voice/state.py:84-96`, `config/settings.py:106` |
| 3.2 | 🟠 | **Anonymous/withheld caller ID → transcript silently discarded.** `save_call` returns before any write when no Lead resolves; `get_lead` returns None for unparseable numbers. No CallLog, no summary, no trace. (`CallLog.lead` FK is required, so a fix needs a placeholder lead or nullable FK.) | `voice/postcall.py:15-17`, `voice/tools.py:137-139`, `crm/models.py:244` |
| 3.3 | 🟠 | **The welcome greeting is missing from every phone transcript** (spoken via the TwiML `welcomeGreeting` attribute, never appended to `session.transcript`/`messages`). Every record starts with the caller answering a line that isn't there; the LLM doesn't know what it "said" first; barge-in during the greeting can't be trimmed. The browser test flow *does* record it — inconsistent. | `voice/relay_server.py:138,181-192`, `voice/agent.py:398-400`, `tenants/test_views.py:50` |
| 3.4 | 🟡 | Flat `"role: text"` blob — no timestamps, no turn structure, and the agent's **tool calls are never persisted** (no audit trail of bookings/lookups beyond DB side effects). UI shows one `<pre>` block. | `voice/postcall.py:19`, `crm/models.py:252`, `LeadDetail.tsx:864-868` |
| 3.5 | 🟡 | **No standalone calls surface**: no `GET /api/calls` list/detail, no Calls page, no live-transcript endpoint — transcripts exist only nested in one lead's detail payload. | `api/urls.py:5-53`, `crm/serializers.py:113`, `frontend/src/App.tsx:35-42` |
| 3.6 | 🟠 | `CallLog` has **no `direction` field** — inbound rows are indistinguishable from outbound (`call_type` hardcoded `"qualify"`), though the session computes direction correctly. | `crm/models.py:240-267`, `voice/postcall.py:37-42`, `relay_server.py:69` |
| 3.7 | 🟡 | **Race:** Telnyx `call.hangup` can run `mark_no_answer` while `save_call` is still waiting on the summary LLM; mostly self-healing, but when `call_attempts > RETRY_MAX` the "we tried to reach you" SMS/email fires for a call that actually connected. | `api/views.py:267-281`, `voice/postcall.py:32,43-55`, `crm/services/scheduler.py:39-64` |
| 3.8 | ⚪ | Telnyx dual-ID reconciliation ("dial id" ≠ "relay CallSid") falls back to *most-recent open row for lead+provider* — two rapid calls to the same lead can merge/clobber records. | `voice/postcall.py:24-48`, `telephony_telnyx.py:71,88` |
| 3.9 | ⚪ | An `interrupt` event never clears the interim-transcript buffer — stale partial words can be attributed to the caller's next turn. | `voice/relay_server.py:175,199-206,217-225` |

→ P0-3 (3.1–3.4), P1 (3.5, 3.6). 3.7–3.9 backlog.

## 4 · Call summary & post-call intelligence — ⚠️ works, but shallow

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 4.1 | 🟠 | **Disposition hardcoded to 2 of 10 values**: `BOOKED` if an appointment exists, else `QUALIFIED_MANUAL`. "Never call me again", callbacks, wrong numbers, not-interested — all recorded as *qualified*, and lead status/next-action/retries are driven off that wrong value. **Compliance-relevant:** there is also no DNC tool on the live path, so an in-call opt-out suppresses nothing. | `voice/postcall.py:21,69-77`, `voice/tools.py:34-119` |
| 4.2 | 🟠 | **No structured extraction on the live path**: `score_lead` always gets `collected={}`, `CallLog.collected_fields` stays `{}`, `sentiment` stays `""` (UI renders it — dead), Lead qualification fields (budget/timeline/locations/financing) are never written from conversations. Timeline-based hot/warm scoring is unreachable. Only the legacy Retell webhook does this (`_apply_collected_to_lead`). | `voice/postcall.py:33-42,69`, `api/views.py:222-229,292-306`, `crm/services/lead_score.py:45-55` |
| 4.3 | 🟡 | **Duration is wrong both ways**: computed as `now − created_at`; inbound rows are created *at hangup* → duration ≈ 0 (and inbound call-minutes are metered ≈ 0 — under-billing); outbound rows are created at dial → duration includes ring time. Telnyx hangup payload timing data is ignored. No answered-at timestamp exists on the session. | `voice/postcall.py:57-66`, `telephony.py:69-71` |
| 4.4 | 🟡 | Summary is a blocking LLM call inside WebSocket teardown, no retry/queue, errors silently degrade to fallback text forever; calls with transcripts < 80 chars get no LLM summary at all (a brief "stop calling me" call gets a useless one). Free prose only — nothing structured to drive UI chips or automation. | `voice/postcall.py:128-160` |
| 4.5 | 🟡 | Inbound `save_call` fallback matching doesn't exclude `no_answer`/`error` rows — a lead calling back can **hijack a stale no-answer row**, destroying history and computing hours-long durations (inflating usage metering). | `voice/postcall.py:43-48`, `crm/models.py:101-108` |

→ P0-4 (4.1–4.4), 4.5 fix rides P0-4's matcher touch-up.

## 5 · Inbound call flow

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 5.1 | 🟠 | Inbound calls get **no dial-time CallLog** (row born at hangup) → duration ≈ 0, minutes unmetered (same as 4.3). | `voice/postcall.py:43-50` |
| 5.2 | 🟡 | **`/voice/twiml` has zero signature verification** (unlike the Django webhooks) — anyone with the URL can probe lead existence by phone number (the response embeds the personalized greeting with the lead's first name). | `voice/relay_server.py:145-163`, contrast `api/auth.py:46-104` |
| 5.3 | 🟡 | **Unmapped dialed number → cross-tenant data leak**: with tenant unresolved, caller-ID lookup spans **all tenants** and can load another tenant's lead history into the prompt; auto-created leads get `tenant=None` (invisible to every dashboard, unmetered). | `voice/relay_server.py:84-87`, `voice/tools.py:140-149` |
| 5.4 | 🟡 | Unknown inbound callers are auto-created with **`voice_consent=True`** → become eligible for future outbound dials without express consent (TCPA-adjacent). Sheet imports also default consent on. | `voice/tools.py:144-150`, `crm/utils/consent.py:10-19`, `crm/models.py:376-378` |
| 5.5 | 🟡 | **Human transfer is promised but unimplemented**: the prompt tells the agent to `transfer_call`, `transfer_number` is substituted in — but no transfer tool exists and the relay never emits a transfer action. | `knowledge/agent_prompt_realestate.md:144-146`, `voice/tools.py:34-119`, `voice/agent.py:56-69` |
| 5.6 | 🟡 | Telnyx hangup webhook exact-matches one ID with no fallback; when Telnyx's two IDs differ, never-answered calls aren't marked and wait for the stale sweep. | `api/views.py:266-271`, `telephony_telnyx.py:70-88` |
| 5.7 | ⚪ | No UI/API to manage inbound number→tenant mapping (`TenantPhoneNumber` is Django-admin only) — tenants can't self-serve inbound. | `voice/relay_server.py:45-52`, `tenants/admin.py:47-48` |

## 6 · Outbound call flow

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 6.1 | 🟡 | **No Twilio status callback** → unanswered Twilio calls sit `ongoing` until the stale sweep guesses. **No answering-machine detection on either provider** → the agent converses with voicemail greetings; `Disposition.VOICEMAIL` is unreachable. | `telephony.py:49-53`, `telephony_telnyx.py:52-58`, `scheduler.py:67-95` |
| 6.2 | 🟡 | Per-tenant Telnyx credentials are a **dead branch** — `tenancy.telnyx_creds` reads fields `TenantConfig` doesn't define; every tenant shares the global Telnyx account/number. | `voice/tenancy.py:96-110`, `tenants/models.py:60-105` |
| 6.3 | 🟡 | Retell vs self-hosted **disagree on booking timezone policy** (lead tz vs business tz) — the same spoken "2 PM" books different absolute times per provider. Same bug on `/api/availability`. | `api/views.py:345,426,1013-1014`, `voice/tools.py:156-162` |
| 6.4 | ⚪ | Retell no-answer retry ladder collapses in dev: eager Celery ignores `countdown`, re-dialing immediately. Two parallel retry systems exist (12m/24h Celery vs 2h DB scheduler). | `crm/tasks.py:124-132`, `config/settings.py:15,296` |

### Existing-lead outbound personalization (user checklist item) — ✅ mostly works

Confirmed working: greeting by first name (`voice/tenancy.py:74-84`), name/email/interest + last-call summary + upcoming appointment injected into the system prompt (`voice/agent.py:198-227,252-289`), pre-call script injection (`agent.py:292-309`), Retell dynamic variables (`crm/services/retell.py:27-44`). Gaps:

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 6.5 | ⚪ | Greeting sanitized only with `"` → `'` — an `&` or `<` in a lead name/custom greeting produces **invalid TwiML/TeXML and the call fails to set up**. | `voice/relay_server.py:93,138` |
| 6.6 | ⚪ | Lead resolution takes the newest Lead per phone (dedupe window only 24h) — duplicates can load the wrong history. Test-Agent leads are real rows polluting the Leads list and caller-ID matching. | `relay_server.py:84-91`, `api/views.py:127`, `tenants/test_views.py:33-42` |
| 6.7 | ⚪ | No qualification write-back loop: no live tool persists budget/timeline/etc., and `script_for_dial` reuses the saved draft — the pre-call script never learns from later calls. (Fixed at the root by P0-4 structured extraction.) | `voice/tools.py:340-347`, `voice/script.py:117-159` |

## 7 · Calendar / Google Meet (user checklist items)

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 7.1 | 🟠 | **AI availability ignores Google Calendar busy times** — `_busy_intervals` = local Appointments + TimeOff only; imported `GoogleCalendarEvent` rows are display-only. The agent double-books over real meetings. Sync is also **manual-only** (OAuth callback + "Sync now" button; no scheduler job, no push channel) — "real-time" is push-only (booking → Google), not two-way. | `crm/services/scheduling.py:121-126`, `api/views.py:1198-1213,1283-1305`, `scheduler.py:186-201` |
| 7.2 | 🟠 | **Meet link / calendar event / confirmation depend on the LLM calling `confirm_booking`** — `book_appointment` alone persists the Appointment and sends *nothing*. If the model skips confirm before hangup: no event, no Meet link, no confirmation SMS/email; the post-call SMS carries an empty link. Robust fix: trigger `notify_booking` from `save_call` when `session.appointment_id` is set and nothing was sent. | `voice/tools.py:231-264,306-317`, `crm/tasks.py:65-113`, `voice/postcall.py:116` |
| 7.3 | 🟠 | **Meet timing/validity is otherwise correct when it fires** (event created synchronously at booking with tz-aware start; `hangoutsMeet` conference requested; link stored) — but silently absent when no tenant Google account is connected: bookings go out link-less with no operator warning. The confirmation **SMS template never includes the meet link** (only email + post-call SMS do). | `crm/services/google_calendar.py:320-351`, `crm/tasks.py:77-89`, `templates_sms/messages.py:13-17` |
| 7.4 | 🟡 | **Cancel never removes the Google event** — `delete_event` exists with zero callers; attendees keep a live invite for a cancelled slot; the slot frees locally while still occupied on Google. No voice cancel tool either. | `google_calendar.py:375-389`, `api/views.py:990-1005` |
| 7.5 | 🟠 | **Outlook/Microsoft 365 integration does not exist** — zero references to outlook/msal/Graph anywhere (backend + frontend). "Testing Outlook calendar" is impossible; it's a from-scratch build (OAuth app, token model, busy reads, event writes). | repo-wide grep: 0 hits |
| 7.6 | 🟡 | REMINDER_24H / REMINDER_2H templates exist but **nothing ever sends them** — only the 30-minute reminder is implemented. | `crm/models.py:323-324`, `scheduler.py:130-165` |

## 8 · RAG / website knowledge (user checklist item)

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 8.1 | 🟡 | **Website-crawl knowledge is effectively unused in-call**: `_kb_facts` inlines only `source='faq.md'` chunks into the prompt; crawled/uploaded content is reachable only via the `lookup_info` tool, which the code itself says `gpt-4o-mini` calls unreliably. | `voice/agent.py:179-186,276-277`, `voice/tools.py:329-337` |
| 8.2 | 🟡 | SPA sites yield near-empty chunks (acknowledged in code); head-metadata/JSON-LD scraping partially mitigates. RAG search materializes **all** tenant chunks into Python per query (fine now, degrades with KB size). | `voice/rag.py:80-127,148-162`, `voice/ingest.py:66-67` |
| 8.3 | ⚪ | Default KB URLs, agent name, and FROM email are the pilot customer's — leaks when tenant config is blank. | `config/settings.py:139-141,277-281`, `voice/tenancy.py:81-82` |

## 9 · Cross-cutting

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 9.1 | 🟠 | **Inbound SMS STOP webhook parses a payload shape Twilio never sends** (`lead_id`/`inbound_body` instead of `From`/`Body` form fields) → real opt-outs 404 and `revoke_all` never runs. **TCPA hole.** | `api/views.py:683-702` |
| 9.2 | 🟠 | **Agent prompt references six tools that don't exist** on the live path (`check_availability_cal`, `book_appointment_cal`, `appointment_booking`, `end_call`, `transfer_call`, `mark_dnc`) — `run_tool` answers "Unknown tool". The agent promises actions it cannot perform (transfer, DNC, hangup). | `knowledge/agent_prompt_realestate.md:4-5,15,70,109-154`, `voice/tools.py:340-354` |
| 9.3 | 🟡 | **Hardcoded "Jahid Khan / Coldwell Banker" branding** in every SMS template, every email, the default agent prompt, tool descriptions, and fallback lines — leaks to all tenants regardless of `TenantConfig.business_name`. | `templates_sms/messages.py:10`, `crm/emails.py:7-8`, `voice/agent.py:390`, `voice/tools.py:109-111` |
| 9.4 | 🟡 | Retell function endpoints resolve leads **without tenant scoping**; `fn_send_notification` creates a duplicate CallLog per invocation; `fn_log_callback` writes an unvalidated string into a DateTimeField (500s on garbage) and silently no-ops without a lead. | `api/views.py:453-467,521-527` |
| 9.5 | 🟡 | `BACKEND_ARCHITECTURE.md` is a generation behind the code (no Telnyx, no multi-tenant, no Google-write/Meet, wrong model/migration lists) — misleading for onboarding. | `BACKEND_ARCHITECTURE.md:5,19-27,84,109-111` |

---

## Your original checklist → verified status

| Checklist item | Verdict |
|---|---|
| **Fine-tune inbound calls** | Flow works (tenant by dialed number, lead by caller ID, returning callers greeted by name). Fix: no dial-time CallLog / duration ≈ 0 (5.1), anonymous callers lose everything (3.2), consent auto-granted (5.4), unmapped-number tenant leak (5.3), no `/voice/twiml` signature check (5.2), transfer promised but fake (5.5). |
| **Fine-tune RAG for website knowledge** | Retrieval pipeline exists but website content effectively never reaches the conversation (8.1) and SPA crawls are thin (8.2). Fix = inline top website chunks alongside faq.md + force-call `lookup_info` heuristics, or move to a model that tools reliably. |
| **Ensure inbound calls complete** | Blocked by the same items as row 1; transcript/summary do save for resolvable callers. |
| **Ensure outbound calls complete** | Works end-to-end; gaps are visibility (no Twilio status callback, no AMD — 6.1) and the dev retry collapse (6.4). |
| **Google Calendar real-time testing** | Push side (booking → event) is real. **Two-way is not**: busy times never block the AI (7.1), sync is manual, cancel leaves the event (7.4). Test today will show double-booking. |
| **Outlook calendar real-time testing** | **Nothing to test — integration doesn't exist** (7.5). |
| **Existing-user outbound: addressed by name, uses their info?** | ✅ Yes — verified working (greeting by name, history, script). Minor: XML-escaping crash risk (6.5), duplicate-lead resolution (6.6). |
| **Is the call summary generated perfectly?** | Generated, yes; *perfectly*, no — disposition wrong for most outcomes (4.1), no sentiment/structured data (4.2), duration wrong (4.3), short calls skipped (4.4). → Today's P0-4. |
| **Is the Google Meet set on time / valid?** | When created, the event + Meet link are correctly timed and valid (7.3). But creation is conditional on the LLM's `confirm_booking` call (7.2) and a connected Google account — so some bookings get **no** Meet at all. |

---

*Sources: workflow run `wf_dfae0c53-e60` (10 agents, 383 tool calls, all claims verified against code). Today's execution plan: [TODAY_BUILD_PLAN.md](TODAY_BUILD_PLAN.md).*
