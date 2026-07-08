# Daily Progress Report — 2026-07-09

**Scope:** ~1,400 lines changed across 35 files (30 modified + 5 new), all uncommitted on `main`.
**Verified:** full backend test suite passes — **24/24** (up from 19; 5 new scheduler/chunking tests are green).

## Summary (short)

- **Built-in scheduler (new subsystem, no Celery/Redis)** — runs as a daemon thread in the relay or via `manage.py run_scheduler`; handles stale-call sweep, no-answer auto-retries (2h, max 2), 30-minute appointment reminders, and Google Sheet polling every ~5 min.
- **No-answer lifecycle** — new `no_answer` status on leads and calls, `next_retry_at` auto-retry field, Telnyx hangup webhook detects unanswered calls, follow-up SMS/email after max retries, dashboard badges.
- **Google Calendar two-way sync + Meet links** — bookings are pushed to Google Calendar with a Meet link (create/patch/delete), per-tenant OAuth credentials via a new Settings card, Meet links shown in dashboard and included in emails.
- **Inbound returning-caller memory** — callers are recognized by phone number, greeted by name with last-call summary and upcoming appointment in context, and can reschedule by voice via a new `reschedule_appointment` tool.
- **Google Sheets self-service** — tenants can connect sheets from the Settings page (service-account JSON, write-only); new rows become leads and are auto-called.
- **Quality upgrades** — SPA-aware HTML extraction (meta/JSON-LD), chunk dedup/junk filter, AI-generated post-call CRM summaries, Telnyx SMS fallback when Twilio isn't configured, appointment-timezone fix in notifications.
- **Pending:** commit + run the two new migrations; two doc files look accidentally truncated (see risks below).

---

# Deep Research: The Uncommitted Changeset

## What this changeset is

This is effectively **"Phase 4"** of the project — turning the platform from *reactive* (things happen only when a call or API request comes in) into *proactive* (the system acts on its own over time), plus closing the loop on Google Workspace integration. Everything builds on the already-committed foundation (`SheetSource`, `sheets_sync.py`, and the `REMINDER_30M`/`NO_ANSWER` message kinds were already in the initial commit — this changeset wires them into a live engine; all cross-references resolve).

## Theme 1 — The scheduler: a new time-based subsystem

`backend/crm/services/scheduler.py` (new, 211 lines) is the centerpiece. Design choices worth noting:

- **DB-driven, not queue-driven.** Instead of Celery+Redis, it polls the database every 60s. Each pass runs four idempotent jobs, each in its own try/except so one failure never blocks the rest.
- **Two deployment modes:** embedded as a daemon thread in the FastAPI relay startup (`relay_server.py`, gated by `SCHEDULER_ENABLED`), or standalone via the new `run_scheduler` management command with a cron-friendly `--once` flag.
- **Stale-call sweep:** a call still `ongoing` with no transcript 3 minutes after dialing means nobody picked up — it and its lead get marked `no_answer` and a retry is scheduled. The same `mark_no_answer` helper is reused by the Telnyx hangup webhook (`api/views.py`), so both detection paths share one policy.
- **Retry policy:** 2 hours between attempts, max 2 retries (3 dials total), with a 10-dials-per-tick safety cap. A connected call clears `next_retry_at` (`postcall.py`), and exhausted retries trigger a "we tried to reach you" SMS + email.
- **30-min reminders** use a `Message(kind=REMINDER_30M)` row as a send-exactly-once guard, verified by the new tests.

## Theme 2 — Google Calendar goes two-way, with Meet links

`backend/crm/services/google_calendar.py` grows from read-only import to full write support (+178 lines):

- **Scope upgrade** from `calendar.readonly` to `calendar.events` — the code itself notes **already-connected accounts must reconnect** for the new scope to take effect.
- **Per-tenant OAuth apps:** `TenantConfig` gains `google_client_id` / `google_client_secret` (encrypted), pasted via a new Settings card; resolution is tenant-first with env fallback, redirect URI stays server-level. New `GET/PATCH /settings/google` endpoint with masked ID and write-only secret (`tenants/config_views.py`).
- **The single integration hook is `notify_booking`** (`crm/tasks.py`): first confirmation creates a Calendar event with a Meet link (`conferenceData` + `sendUpdates="all"`), reschedule patches the time, and the Meet link flows into the confirmation/reschedule/30-min-reminder emails and the dashboard. All Google calls are best-effort and never block messaging. Test bookings are explicitly excluded.

## Theme 3 — Inbound callers are no longer strangers

- The relay's TwiML endpoint now reads the caller's `From` number and looks the lead up by normalized phone (`voice/relay_server.py`).
- `_history_context` in `voice/agent.py` injects the last call summary and any upcoming appointment into the system prompt, and the agent prompt (`knowledge/agent_prompt_realestate.md`) gets a matching "INCOMING CALL FLOW" section — greet by name, don't re-qualify.
- A new **`reschedule_appointment` voice tool** (`voice/tools.py`) moves the caller's next booked appointment, offering exactly two alternatives on conflict (same policy as `check_availability`) and firing the reschedule notification (which also patches the Google event).

## Theme 4 — KB/RAG extraction quality

A coordinated fix for the "SPA website yields empty knowledge base" problem:

- `html_to_text` now harvests `<title>`, meta/OG descriptions, and JSON-LD (often the only real content in a JS-rendered page's raw HTML) and preserves headings as markdown.
- Chunking drops sub-40-char junk and exact duplicates; ingestion dedupes identical text across URLs (bot-interstitial case) and reports a human-actionable error ("JS-rendered site? Add a PDF/FAQ instead").
- PDFs get per-page markers and fail loudly when scanned/image-only.
- Agent KB facts now come only from curated `faq.md` chunks rather than noisy crawl text. Hard-coded facts about Jahid Khan were also added directly to the prompt so the agent answers service-area questions without hedging.

## Theme 5 — Smaller but meaningful

- **AI post-call summaries** (`voice/postcall.py`): a real LLM-written CRM note (what they wanted, details, outcome, follow-ups) with two fallback layers; never raises. Adds one OpenAI call per completed call.
- **Telnyx SMS fallback** (`crm/services/twilio_sms.py`): Twilio first, else Telnyx `/v2/messages` using the same number as voice — with a documented gotcha that Telnyx numbers need a Messaging Profile assigned or sends fail.
- **Timezone bug fix:** booking notifications now format times in the appointment's timezone instead of server UTC (`crm/tasks.py`).
- **Frontend** (+428 lines): two new Settings cards (Google Calendar credentials, Google Sheets sources with share-with-service-account hint), Meet-link icons on Appointments and LeadDetail, an "Auto-retry at…" chip on leads, and `no_answer` badge/labels throughout.

## Risks and issues found

1. **Both doc files look accidentally corrupted — check before committing.** `PROJECT_PROGRESS_REPORT.md` had its top 94 lines deleted and now begins mid-sentence (` on:`), while `README.md` received the report content but is **truncated mid-sentence** ("…run their own agent", no newline at EOF, sections 3+ missing). This looks like an interrupted move of the report into the README.
2. **Retry can be silently dropped outside the calling window.** `_run_due_retries` clears `next_retry_at` *before* dialing; if the dial lands after 8 PM the calling-window guard blocks it and nothing reschedules it — e.g., a 7 PM no-answer retries at 9 PM, gets blocked, and the lead is stranded until manual action.
3. **Multi-worker duplication risk.** The scheduler starts per relay process, and `start_background`'s idempotence guard is per-process only. Running uvicorn with multiple workers (or relay + `run_scheduler` simultaneously with `SCHEDULER_ENABLED=True`) would double-send reminders — the Message-row idempotency check has a check-then-send race. Fine for the current single-process deployment; worth a DB lock if you scale out.
4. **Meet-link creation is synchronous inside the live call.** `_book_appointment` → `notify_booking` → Google API round-trip happens while the caller waits for the agent's reply. It never raises, but a slow Google response adds seconds of dead air. Consider deferring the Calendar push to the scheduler or a thread.
5. **Per-tenant OAuth switch invalidates existing tokens.** `_credentials_for` now refreshes with the tenant's client credentials — if a tenant connected under the env-level OAuth app and later pastes their own client ID/secret, token refresh will fail until they reconnect (same for the scope upgrade). A "reconnect required" nudge in the UI would prevent confusing sync failures.
6. **Operational prerequisites:** two new migrations (`crm/0009`, `tenants/0003`) must be committed and applied everywhere; Telnyx SMS needs a Messaging Profile in the portal; the AI summary adds per-call LLM cost.

## Bottom line

A coherent, well-tested feature phase: proactive scheduling, no-answer recovery, Google Calendar/Meet/Sheets self-service, and returning-caller memory — with consistent engineering style (best-effort external calls, idempotency guards, per-tenant fallbacks, encrypted secrets, audit logging). The only thing that looks genuinely *wrong* rather than *trade-off* is the truncated README/progress-report pair (issue 1); issues 2–5 are edge cases worth tracking but not blockers for a single-instance deployment.

**Recommended next step:** repair the two doc files, then commit this as the "Phase 4 — scheduler + Google two-way sync" milestone and run migrations.
