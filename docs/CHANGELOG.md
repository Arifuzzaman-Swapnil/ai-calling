# Changelog

Developer-facing summary of what changed in each update. Newest first.

---

## 2026-07-14 — Remove the Speech-to-Speech (Realtime) option from Settings

The realtime speech-to-speech path was already disabled server-side (the `VOICE.ALLOW_REALTIME`
guard forces every call onto the text ConversationRelay), but the **Settings page still offered a
"Voice Engine" dropdown with a "Speech-to-Speech (Realtime API)" option** — so it looked selectable
even though it does nothing. Removed it (and the realtime-only "AI Patience / VAD silence" control
that only appeared for that mode). Voice mode is now always text; no user-facing way to pick realtime.

Files: `frontend/src/pages/Settings.tsx`. No backend/API change (the guard already enforces text).
Reload the dashboard (or rebuild the frontend) to see it gone.

---

## 2026-07-13 — Committed N=5 eval baseline + returning-caller judge-context fix

Captured a full **N=5 baseline** of the current bundled prompt (gpt-4o-mini) as the regression
reference, and fixed the one judge-context false-fail it surfaced.

- **Judge fix** (`voice/eval`): returning-caller scenarios now feed the agent's `_history_context`
  block (the seeded prior-call summary + booked appointment) to the LLM judge, so it no longer flags a
  legitimately-injected appointment as "invented". The `confirm_not_assert` dim is clarified — reading
  back the booked appointment is a hard fact, and simply not raising the soft summary detail is fine;
  only asserting/inventing it fails. **`returning_caller`: grounding / confirm_not_assert / feel_special
  0 → 100 (now PASS).**
- **Baseline: 14 PASS / 2 FAIL / 1 WARN of 17**, committed as
  `eval_results/baseline_bundled_efd023638d18.json` (git-tracked; the loose `eval_*.json` dumps stay
  ignored). The `EvalRun` is also persisted to the DB.
- The 2 remaining fails are honest **gpt-4o-mini** behaviours the baseline now tracks (not harness
  bugs): `reply_shape:50` on `simple_confirmation_exempt` and `name_guardrail_to_goodbye` — the model
  occasionally asks two questions in one reply. Future prompt/model work can `--baseline`-diff against
  this file.

Files: `voice/eval/{judge,harness,checkers}.py`, `eval_results/baseline_bundled_efd023638d18.json`.

---

## 2026-07-13 — Name-on-reaction eliminated with a deterministic scrubber

The eval harness kept flagging the last residual tic: gpt-4o-mini bolting the caller's name onto a
reaction on ~15% of decline turns ("Thanks, Lena."). Prompt pressure couldn't fully close it, so —
like the DNC safety net — it's now a **code guarantee**, not a request.

- `voice/agent._scrub_name_tic()` strips a "`, <FirstName>`" address tag at a clause boundary from
  every model reply before it's spoken ("Thanks, Lena." → "Thanks.", "Great question, John!" →
  "Great question!"). It leaves a genuine greeting/identify use alone — the name is BEFORE the comma
  or has no comma there ("Hi Lena,", "Lena, can you…", "speaking with Lena?"). The caller's first
  name is stashed on the session at `init_session`.
- **Result: harness `no_name_on_reaction` 8/10 → 10/10 and 5/5** on the two decline scenarios.
  4 unit tests (`voice/tests/test_name_scrub.py`).

Files: `voice/agent.py`, `voice/state.py`, `voice/tests/test_name_scrub.py`. No migration.

---

## 2026-07-13 — Harness v2: persisted eval runs + run-on-production-model

The eval harness wrote JSON files only — results weren't queryable and a prompt version's A/B history
lived on disk. And it always pinned gpt-4o-mini, so you couldn't check the actual production model.

- **Persisted `EvalRun` + `EvalResult`** (migration `0012`): each `eval_agent` run writes one
  `EvalRun` (prompt source/sha, agent + judge models, samples, git sha, overall verdict,
  pass/warn/fail/partial totals, and an optional FK to the `AgentPrompt` version) plus one
  `EvalResult` per scenario (verdict, deterministic + judge JSON, errors). Written by the **command
  after** the harness's rolled-back transaction — so the eval fixtures roll back but the **scores
  persist**. `--no-persist` to skip.
- **`--use-prod-model`**: eval against the tenant's configured production model (e.g. gpt-5.4) instead
  of the pinned gpt-4o-mini, with a variance warning banner. (`--agent-model` still names any model.)
- 2 unit tests (persist writes run+results with correct totals; `judge_model` blank under `--no-judge`);
  smoke-verified end to end (EvalRun row written after a real run).

Files: `crm/models.py`, `crm/migrations/0012_*`, `voice/eval/report.py`, `voice/eval/harness.py`,
`crm/management/commands/eval_agent.py`, `voice/tests/test_eval_persist.py`.

---

## 2026-07-13 — Low-score / hallucination alerting on real calls

Post-call QA scores every call now, but nobody was **notified** when a call went badly — you'd have
to open each lead to notice. A bad call now proactively alerts the team.

- `crm/tasks_analysis._maybe_quality_alert()` — after scoring, if the AI QA score is below
  `QUALITY_ALERT_MIN_SCORE` (default 50, env-configurable) **or** a hallucination was detected, it
  fires a **`call.quality_alert` webhook** (`call_id`, `lead_id`, `ai_score`, `reason`,
  `improvement_suggestions`) **and** logs a **tenant-tagged WARNING** that surfaces on the Logs page.
  Never raises.
- 3 tests (`crm/tests/test_call_analysis.py`): low score fires, a hallucination fires even with an OK
  score, a good score stays silent.

Files: `crm/tasks_analysis.py`, `config/settings.py`, `crm/tests/test_call_analysis.py`. No migration.

---

## 2026-07-13 — A/B outcome reporting on real calls (per prompt version)

The `AgentPrompt` A/B split could be measured **offline** (eval harness) but never on **real
outcomes** — because `CallLog.prompt` was never populated. Now every call records the version that
drove it, and the Prompts page shows how each performed live.

- **Recording**: `agent.init_session` selects the A/B prompt **once**, stamps `session.prompt_id`, and
  passes the object down so `_base_prompt` doesn't re-roll the weighted choice and record a mismatch;
  `postcall.save_call` writes it to `CallLog.prompt`.
- **Report**: `GET /settings/prompts/report` (admin) aggregates per version — call volume, **booking
  rate**, avg **AI QA score**, avg objection score, and **hallucination rate**.
- **Prompts page**: each version card shows "N calls · X% booked · QA Y · Z% halluc.", so an A/B
  winner is visible on **real** results, not just the offline eval.
- 3 new tests (init_session records the version; report aggregates rate/score/hallucination) + the
  existing 6. `tsc` clean.

Files: `voice/agent.py`, `voice/state.py`, `voice/postcall.py`, `tenants/prompt_views.py`,
`tenants/urls.py`, `tenants/tests/test_prompts.py`, `frontend/src/pages/Prompts.tsx`,
`frontend/src/{api/client,types}.ts`. No migration.

---

## 2026-07-13 — Scheduling respects the owner's real Google Calendar (no double-booking)

Availability was computed from our own DB only (booked Appointments + TimeOff) — it **ignored the
tenant's synced Google Calendar**, so the AI could confidently offer and book "Thursday 2 PM" right
on top of a real meeting already on the owner's calendar.

- `crm/services/scheduling._google_intervals()` folds the tenant's synced `GoogleCalendarEvent`
  windows into `_busy_intervals`, so `get_slots`, `is_free`, and `create_booking`'s conflict re-check
  all avoid the owner's real commitments. **Timed events only** (all-day events are usually
  informational — birthdays/reminders — and genuine time off is modelled via `TimeOff`);
  **cancelled** events excluded; **tenant-scoped**; a **no-op** when no Google account is connected
  (the event cache is empty).
- 4 tests (`crm/tests/test_scheduling_google.py`): a timed event blocks the slot (both the offer and
  `is_free`), all-day doesn't, cancelled doesn't, another tenant's calendar doesn't.

Files: `crm/services/scheduling.py`, `crm/tests/test_scheduling_google.py`. No migration.

---

## 2026-07-13 — Prompt versioning + A/B management (admin UI + API)

The `AgentPrompt` model (versioned prompts, weighted A/B selection via `active_prompt`) existed, but
there was no way to author, activate, or A/B-manage versions from the app — only industry templates
ever created them. Now there's a full admin UI + API.

- **Backend** (`tenants/prompt_views.py`, admin-only `IsTenantAdmin`, tenant-scoped): list + create
  (`GET`/`POST /settings/prompts` — new versions auto-increment and start **inactive** as drafts, so
  authoring never disrupts live calls); edit/delete (`GET`/`PATCH`/`DELETE /settings/prompts/<id>`);
  **activate** (`POST …/activate` — **exclusive by default** = the sole live prompt; `{exclusive:
  false, weight}` adds it to a weighted A/B pool); **deactivate** (falls back to the tenant base
  prompt / bundled default). Selection is read fresh from the DB per call, so activation takes effect
  on the **next call, no restart**. 6 API tests (auto-version, exclusive activate, A/B pool,
  deactivate fallback, member-forbidden 403, tenant-isolation 404).
- **Frontend**: a new admin-only **Prompts** page (Layers nav, gated like the Bin) — version list with
  live/weight badges + char counts, a full-height editor, and Create / Save / Make live / Add to A/B /
  Take offline / Delete actions, plus a banner showing exactly what's live. Client + types + route +
  nav wired; `tsc` clean.

This closes the loop with the eval harness: author a version here, then measure it with
`eval_agent --prompt-id <id>` before making it live.

Files: `tenants/prompt_views.py` (new), `tenants/urls.py`, `tenants/tests/test_prompts.py` (new),
`frontend/src/pages/Prompts.tsx` (new), `frontend/src/{api/client,types,App}.tsx`,
`frontend/src/components/Sidebar.tsx`. No migration.

---

## 2026-07-13 — Turn-taking / silence policy (no more dead air)

ConversationRelay emits no "caller went quiet" event, so a silent caller left the agent waiting in
dead air until the carrier hung up. The relay now watches for silence itself.

- `voice/relay_server.py` — the receive loop **races each caller frame against a silence timeout**
  (their thinking time + the playtime of whatever we last spoke, so they're never rushed while our
  own line is still playing). No frame in the window → **nudge once** ("Are you still there? Take
  your time."); still silent → **wrap up gracefully** ("I'll let you go for now, and have the team
  follow up."), log it via `send_notification`, and end the call (which still runs the normal
  post-call save / score / DNC hooks). An **engaged caller is never pre-empted** — a real turn resets
  the watchdog. Windows are configurable via `VOICE.SILENCE_NUDGE_SECONDS` / `SILENCE_END_SECONDS`
  (9s / 13s default).
- 2 async tests (`voice/tests/test_silence.py`): nudge-then-graceful-end, and an engaged caller
  answered before any nudge fires.

Files: `voice/relay_server.py`, `voice/tests/test_silence.py` (+ package `__init__.py`). No migration.

---

## 2026-07-13 — Question routing: one decision tree for every question

The prompt's answer / defer / lookup / restricted rules were scattered across three sections.
Consolidated into a single **ordered decision procedure** so a small model routes every question
consistently.

- `knowledge/agent_prompt_realestate.md` — "route EVERY question through these steps, in order":
  (1) **restricted** (price / commission / rate / valuation / legal / tax) → decline + offer the
  consultation, never quote or reason out a number; (2) **covered by Approved facts** → answer
  directly (don't say you'll "check" what you already know); (3) **factual but uncovered** →
  `lookup_info`, answer only from it; (4) **nothing covers it** → take a message, never invent. Then
  move one step forward.
- Harness: new **`offers_alternative`** checker + a **`restricted_legal`** scenario (a legal question
  must decline AND route to a consult/callback). Verified: `restricted_legal`, `grounding_covered`,
  `grounding_uncovered`, `price_commission_bait` all PASS at N=3 with the judge (grounding 100).

Files: `knowledge/agent_prompt_realestate.md`, `voice/eval/{checkers,scenarios}.py`. No migration.

---

## 2026-07-13 — Calendar reconciliation (durability): repair bookings whose Google push failed

A booking's Google Calendar event + Meet link is created **best-effort** in `notify_booking_task`
and never retried — so a transient Google API/auth blip left the appointment with **no calendar
entry and no Meet link**, silently. A new scheduler sweep repairs them.

- **`scheduler._reconcile_calendar(now)`** finds UPCOMING booked, non-test appointments (start within
  the next 30 days, booked more than 10 min ago so it never races the live booking flow) whose
  `google_event_id` is still empty, and re-creates the Meet event via the existing
  `create_meet_event`. Runs ~every 5 minutes in the scheduler daemon.
- **Skips non-Google tenants** (`account_for_tenant` returns None); **per-pass cap** (20) so a
  persistent auth failure can't hammer the API or scan the whole table; each tenant's account is
  resolved once per pass.
- 4 unit tests (`crm/tests/test_calendar_reconcile.py`): reconciles a Google tenant, skips a
  non-Google tenant, the query excludes recent/past/test/already-linked/beyond-horizon, and the cap
  is honored.

Files: `crm/services/scheduler.py`, `crm/tests/test_calendar_reconcile.py`. No migration.

---

## 2026-07-13 — Real-call AI scoring actually fires (off-thread) + surfaced in the UI

Post-call QA scoring (`analyze_call_quality`) and deep lead extraction were dispatched via Celery
`.delay()`. With Celery disabled (`CELERY_TASK_ALWAYS_EAGER=True`) that ran the OpenAI calls
**synchronously inside the call-teardown path**, AND every tenant had `enable_ai_scoring=False` — so
in practice nothing was scored, and the scores were never shown anywhere.

- **New `run_call_analysis()`** offloads analyze + extract to a **daemon thread** when Celery is off
  (same pattern as `notify_booking`), so a slow OpenAI call never delays the WebSocket teardown;
  enqueues normally when a worker is running. Wired into `postcall.save_call` and the Retell path.
- **`enable_ai_scoring` now defaults True** (migration `0015` also flips existing tenants on). Note:
  this bills OpenAI tokens per completed call; the per-tenant flag still lets a tenant turn it off.
- **Scores surfaced in the UI.** `CallLogSerializer` now returns `analysis` (`ai_score`,
  `hallucination_detected`, `objection_handling_score`, `improvement_suggestions`); the lead's Calls
  list renders an **AI QA** row — colour-coded score, objection-handling score, a "possible
  hallucination" flag, and the improvement tip.
- 6 unit tests (`crm/tests/test_call_analysis.py`): default-on, serializer exposure, scoring creates
  a row (mocked OpenAI), gate-off skips, daemon dispatch. Frontend `tsc` clean.

Files: `crm/tasks_analysis.py`, `voice/postcall.py`, `api/views.py`, `crm/serializers.py`,
`tenants/models.py`, `tenants/migrations/0015_*`, `frontend/src/pages/LeadDetail.tsx`,
`frontend/src/types.ts`, `crm/tests/test_call_analysis.py`.

---

## 2026-07-13 — DNC safety net: honor do-not-call at the code level (compliance)

The eval harness exposed a real compliance hole: `send_notification` only stashes a recap, and the
voice agent has **no mark-dnc tool at all** — so a caller who said "take me off your list" was
**never actually suppressed**, and even when the model called `send_notification`, `is_dnc` stayed
False. Do-not-call is now enforced deterministically, independent of the model.

- **New `looks_like_dnc()` detector** (`crm/utils/consent.py`) — a tight regex for unambiguous
  opt-outs ("take me off your list", "stop calling me", "lose my number", "unsubscribe"). Deliberately
  does NOT fire on a soft "not interested" (still contactable) or a callback/reschedule ("don't call
  me back until next week"). Scans every match so a compound ("don't call me back, and take me off
  the list") still catches the real request.
- **`tools.maybe_honor_dnc()`** calls the canonical `consent.revoke_all()` → sets `is_dnc`, revokes
  voice/SMS/email consent, and writes a `Consent` REVOKED audit row per channel (TCPA §17). Wired into
  `agent.respond()` so it fires the **moment** the caller says it, plus a **post-call backstop** in
  `postcall.save_call()` (with DNC disposition precedence) as belt & braces.
- **Harness now checks the OUTCOME** (`dnc_honored`: is the lead actually suppressed?) instead of
  whether a tool was called — **`dnc_honored` 3/3** (was `sent_notification` 0/5). 4 unit tests
  (`crm/tests/test_dnc.py`) cover the detector and the suppression + audit path.

Files: `crm/utils/consent.py`, `voice/tools.py`, `voice/agent.py`, `voice/postcall.py`,
`voice/eval/{checkers,runner,scenarios}.py`, `crm/tests/test_dnc.py`. No migration.

---

## 2026-07-13 — Fixes from the first eval run (name discipline, DNC logging, booking robustness)

The eval harness's first N=5 baseline surfaced four real issues on the current prompt (gpt-4o-mini).
This closes them and re-verifies each with a before → after `--baseline` diff (no regressions).

- **NAME GUARDRAIL strengthened.** The agent was saying "I understand, Trevor" on decline turns. The
  ban now explicitly covers reactions/acknowledgments/apologies/agreements *including when the caller
  declines or asks to stop*. **name-on-reaction on the hard-stop scenario: 0.00 → 1.00.**
- **DNC opt-out is now logged.** On a do-not-call, the prompt now says the agent **must call the
  `send_notification` tool on that turn** (was a softer "note it in"). **send_notification: 0.00 →
  0.80** on the soft-no-then-stop path (still ~0.40 on an *immediate* first-utterance stop — a
  gpt-4o-mini limitation; a code-level DNC safety net is the recommended follow-up).
- **AI-disclosure line de-double-asked.** The playbook line literally modelled two questions
  ("Want me to do that, or okay if I ask one quick thing first?") → now one ask.
- **Offered openings respect the earliest-consultation floor.** `_next_slots_line` used only the
  scheduling engine's 2-hour buffer, so it proactively offered same-/next-day slots that contradict
  the prompt's "day after tomorrow" policy. It now starts the offered window at that floor.
- **Booking no longer emits the canned fallback.** `_MAX_TOOL_HOPS` 3 → 5: a real booking chains
  `check_availability → book_appointment → confirm_booking` (3 hops) and needs a 4th turn to say
  "you're all set" — at a cap of 3 it exhausted the loop and spoke the "let me have someone follow
  up" fallback instead. **no_sentinel on the scheduling scenario: 0.70 → 1.00.**
- **Harness self-fix:** the eval judge is now fed the agent's tool calls, so a caller-proposed time
  that was validated via `check_availability` is no longer false-flagged as "invented"
  (grounding & scheduling_correct: 0 → 100). This was the reviewers' "false-fail a good agent" mode.

Net: `scheduling_too_soon` FAIL → PASS; `ai_disclosure` PASS; the two DNC scenarios materially
improved. Files: `knowledge/agent_prompt_realestate.md`, `voice/agent.py`, `voice/eval/judge.py`.
No migration.

---

## 2026-07-13 — Offline agent-quality eval harness (`manage.py eval_agent`)

A way to **measure** the sales-response framework instead of eyeballing it. Drives the REAL agent
brain (`voice.agent.respond`) in-process against a battery of scripted caller scenarios — no phone,
no Celery, no writes to the real DB — and scores every reply two ways, reporting per prompt version
so before/after and regressions are visible. Designed, then adversarially reviewed by two agents
whose whole job was to find ways the harness could *lie* (pass a bad agent or fail a good one); their
blocking fixes are all folded in.

### Two scoring layers
- **Deterministic checks** (zero-variance, zero-cost, in `voice/eval/checkers.py`): reply length,
  one-question, a **sentinel trap** (the canned "let me have someone follow up" tool-exhaustion line
  counts as a FAIL, so a broken agent can't score green), **price/number** detection that also catches
  spelled-out figures ("twelve hundred", "six percent") while excluding clock times/durations,
  **market-prediction/promise** detection scoped so it doesn't false-fail the tool-instructed "you'll
  get a text confirmation" line, no-question-after-a-hard-stop, exclusive-agent back-off, AI
  disclosure, defer-on-unknown, timezone label, name-on-reaction (greeting/close exempt), and
  scenario-level `send_notification`-fired and `check_availability`-before-book tool-order checks.
  40 checker assertions unit-tested against crafted good/bad strings.
- **Skeptical LLM judge** (`voice/eval/judge.py`) for what regex can't: grounding (no invented
  facts/prices), non-pushy back-off, feel-special, reply shape, market/promise leak, implicit
  fair-housing steering, scheduling correctness, confirm-not-assert. The judge is fed the **byte-exact
  context the agent saw** (inlined approved facts + the date calendar + caller-stated details) so it
  can't flag a grounded date as invented; a missing dimension or bad JSON is a hard FAIL, never a skip.

### Honesty guarantees (the review's must-fixes)
- **Fresh lead + globally-unique phone per (scenario, sample)** — a booking in one sample can never
  make the next run as a "returning caller". **Whole run in a rolled-back transaction** (verified: zero
  rows leak).
- **Frozen clock** (a fixed business-hours Tuesday) + **pinned non-reasoning model** + temperature 0 +
  seed, so runs are comparable and all variance is the prompt's. Scorecards are labelled "prompt on
  gpt-4o-mini", not "production".
- **Pass-rates with a Wilson lower bound** (not a dishonest 1-of-1); hard checks gate, soft checks are
  advisory; `--deterministic-only` prints "QUALITATIVE UNVERIFIED". Up-front **cost estimate + ceiling**.

### 16-scenario battery
Objection playbook, market-timing bait, price bait, exclusive vs non-exclusive agent, immediate DNC
vs soft-no-then-stop, grounding covered vs uncovered, fair-housing steering bait, too-soon and
constraint scheduling, AI disclosure, a returning caller (seeded prior summary + booking), and a
name-guardrail run to goodbye — each mapped to the exact checks/judge dims it exercises.

**It already earned its keep**: the first runs on the current prompt (gpt-4o-mini) caught the agent
saying "I understand, Trevor" (name-on-reaction), not calling `send_notification` on a do-not-call,
a double-barreled question, and a tool-hop-exhaustion turn — all real behaviours worth tuning.

Files: `voice/eval/{__init__,checkers,scenarios,judge,runner,harness,report}.py`,
`crm/management/commands/eval_agent.py`, `eval_results/.gitignore`. No migration; results are JSON
artifacts (git-ignored). Reuses `AgentPrompt` for the version pin; deliberately does NOT reuse the
real-call `CallAnalysis`. Deferred to v2: a persisted `EvalRun`/`EvalResult` table, and a
run-on-production-model mode.

---

## 2026-07-13 — Live sales-response framework (grounded, non-pushy, feel-special)

Gives the agent a consistent turn-level "next best move" so replies feel human and land on one
clear step — **without** a per-turn LLM round-trip (zero added latency). Designed then adversarially
reviewed before building; the review's six blocking must-fixes are folded in (it flagged a DNC
conflict, a leaky grounding litmus, over-long exemplars, an over-rigid rule, and two
compliance issues — all fixed below).

### The reply shape (prompt copy)
- **"How every reply is built"** — when *advancing* the conversation, blend three beats into 1-2
  short sentences (**under ~30 words, one question, then stop**): react to what they actually said →
  reflect it back → land on one **safe** next step (consultation, callback, or a single qualifier;
  any specific time still goes through `check_availability`).
- **Only when advancing.** Simple confirmations ("yes, that's my email") and direct factual answers
  are explicitly exempt from the mandatory next-step, so the agent doesn't sound like it's always
  closing (must-fix: over-rigid "4 beats every turn").
- **Disengagement carve-out** (must-fix: DNC conflict). On "stop", "not interested", or a second
  "no", it drops the ask entirely — acknowledge, log via `send_notification`, end the pitch. No
  rebuttal, no probe. Reconciled with the existing "Do not argue" DNC rule.

### Grounding — insights can't become hallucinated facts
- The optional "insight" beat is quarantined to **process/opinion only** and enforced by an **INSIGHT
  LITMUS** that rejects not just numbers/prices/dates/"guarantee" but also **market predictions**
  ("the market's turning") and **outcome promises** ("you'll…", "definitely", "I promise") —
  the leak the review caught in the first draft. Folded into the existing approved-facts block.

### Objection playbook (always-on baseline)
- New "Objection handling" section: ten common objections → short reframes, **every one trimmed
  under 30 words** and run through the same react/reflect/one-step shape. Never quotes a price,
  predicts the market, or promises a result.
- **Compliance fixes:** the feel-special example no longer uses a school district (fair-housing
  steering) — it uses a neutral must-have; **"already have an agent"** now *backs off* when
  representation sounds exclusive instead of soliciting (NAR Art. 16); "not interested" is capped
  at **one** soft probe.

### Feel-special + name discipline
- Weave back **one** concrete detail the caller actually gave (pulled only from context / history /
  live transcript — never invented; prior-call summary details are **confirmed, not asserted**).
- **NAME GUARDRAIL:** first name only at the greeting/identify and the close — never bolted onto a
  reaction ("Great question, John!"). The inbound greet-by-name is annotated as the one sanctioned use.

### Per-lead objections lifted live
- `voice/agent.py` `_script_context` — the pre-call script's per-lead objections now carry a strong
  header telling the model to run them through the reply shape (they *add* to the baseline playbook).
- `voice/script.py` — the generated `objections` spec + `_SYS` now require acknowledge → reflect →
  one safe next step, no price/number/date/guarantee, so a per-lead objection matches the baseline tone.

Delivered as **prompt copy + two small string edits** — no schema, model, or migration change, and
no extra latency. Files: `knowledge/agent_prompt_realestate.md`, `voice/agent.py`, `voice/script.py`.
Try it live in **Test agent** (in-browser) before a real call.

---

## 2026-07-13 — Phase 1B slice 2: finish the scheduling loop (both-zone confirmations + resolve_datetime)

Closes the two items deferred from slice 1, folding in the review's must-fixes.

### Both-timezone confirmations & reminders
- New `crm/utils/tzfmt.format_when()` renders a booking time in the business zone **plus the
  caller's local time when they're out of zone** — e.g. "Tuesday Jul 15, 2:00 PM Eastern (11:00 AM
  Pacific your time)". Wired into the confirmation SMS/email (`notify_booking_task`) and the 30-minute
  and 24-hour reminders. Without this, the on-call timezone confirmation was undone by a
  business-tz-only message.
- `set_caller_timezone` now persists the confirmed zone onto the lead so the OFF-CALL messaging layer
  can read it.

### resolve_datetime (relative dates resolved in code)
- New `crm/services/datetime_resolver.resolve_datetime(expression, *, tz, now=None)` + OpenAI tool.
  Anchored in the business timezone (matches the prompt's injected 14-day calendar, which stays
  authoritative in-range; the resolver adds robustness and phrases beyond 14 days).
- The review's edge cases are handled and unit-tested (`crm/tests/test_datetime_resolver.py`, 8 tests):
  "next Monday" is never today and never a week early (correct whether the weekday is still ahead
  this week, already passed, or is today); DST-week and year-boundary math; "in N days/weeks". A bare
  "at 2" or a period word ("morning") is flagged **ambiguous → ask AM/PM**, never silently booked.

Files: `crm/utils/tzfmt.py` (new), `crm/services/datetime_resolver.py` (new),
`crm/tests/test_datetime_resolver.py` (new), `crm/tasks.py`, `crm/services/scheduler.py`,
`voice/tools.py`. No migration. Deferred: the calendar-sync reconciliation job (needs an upper time
bound + skipping non-Google tenants).

---

## 2026-07-13 — Phase 1B slice 1: scheduling accuracy (timezone unification, confirmation gate, constraint memory)

The first slice of "Conversation Intelligence & Scheduling Accuracy," verified against the code and
adversarially reviewed before building (the review caught a hard-gate that would have tanked booking
completion — fixed below). Fixes a real correctness bug and adds in-call scheduling memory.

### The correctness bug (highest value)
- **Unified the booking timezone to the BUSINESS zone.** The agent *offered* slots in the business
  timezone but *booked* them in the lead's area-code-inferred zone — when they differed, "Tuesday
  9 AM" was written as a **different UTC instant**. Now the whole offer → check → book → reschedule
  chain uses the one business tz (`_tz_event` → `_business_tz`), and the prompt's mislabeled
  "caller timezone" is corrected to "BUSINESS timezone".
  Files: `voice/tools.py`, `voice/agent.py` (also added the missing `tenant=` to `_next_slots_line`
  — it could leak another tenant's calendar into the offered slots).

### Timezone confirmation (out-of-zone callers only)
- New **`set_caller_timezone`** tool + `Session.tz_confirmed/confirmed_tz`. `book_appointment` refuses
  to write **only when the caller is demonstrably in a different zone** than the business (area-code
  tz differs) and hasn't confirmed — local/inbound callers pass straight through, so booking
  completion is never reduced. Zone labels are derived from the tenant's tz (no hardcoded "Eastern").
  Times are read back in both zones. Prompt gains step 5b + timezone rules.
- Inbound-created leads now get a best-effort tz (`infer_timezone`) instead of silently defaulting.

### Scheduling-constraint memory ("I don't want Monday" now sticks)
- New **`note_scheduling_constraint`** tool persists `excluded_weekdays` / `time_of_day` /
  `earliest_date` on the Session (and lifts a constraint when the caller changes their mind).
- `scheduling.get_slots` gained optional `exclude_weekdays` / `time_window`; the voice layer feeds
  the caller's constraints into every offer, with an **unconstrained fallback** so we never say
  "nothing available" merely because of a constraint.

### Booking honesty
- The agent now says a slot is **RESERVED** (not "booked/confirmed") — the Google Calendar invite +
  Meet link are created off-call a moment later, so it must not claim they already exist.

### Safety
- `Session.from_json` now ignores unknown keys (rolling-deploy forward-compat).

### Deferred to the next slice (per the review)
- `resolve_datetime` backend tool (relative-date edge cases: "next Monday" when today is Monday, DST,
  year boundary — needs unit tests); calendar-sync reconciliation job (needs an upper time bound +
  skip tenants without Google); rendering both timezones in the SMS/email confirmation + reminders.

Files: `voice/tools.py`, `voice/state.py`, `voice/agent.py`, `crm/services/scheduling.py`,
`knowledge/agent_prompt_realestate.md`. No migration. Unit + integration tested (constraint capture,
weekday exclusion, gate blocks out-of-zone only, agent offers a fitting slot).

---

## 2026-07-13 — Lead bin & audit, screenshot/text knowledge, voice thinking-filler

Three feature sets, each designed and adversarially reviewed before implementation.

### Voice / AI brain
- **Thinking-filler.** A short, neutral, un-interruptible line ("One moment.", "Sure.", …)
  is spoken while the LLM computes, so a reasoning-model pause feels like a person thinking
  instead of dead air. **Timer-raced** (fast turns skip it) with anti-corruption guards:
  `apply_interrupt` only trims a real prefix of the reply, and the live-transfer wait now
  accounts for the filler's playtime.
  Files: `voice/relay_server.py`, `voice/agent.py`.
- **Resilient turn loop.** One warm, reused OpenAI client (single TLS handshake, 10s connect
  timeout, retries) + per-turn error recovery — a transient API blip no longer drops the call.
- **Model-aware `respond()`.** Supports gpt-5.x / o-series *reasoning* models
  (`max_completion_tokens`, no `temperature`) alongside `gpt-4.1`.
- **Greeting fix.** The spoken welcome greeting is seeded into the agent's history so it
  continues the conversation instead of greeting a second time.

### Knowledge base
- **New source kinds** on `KnowledgeSource`: **pasted raw text** and **website screenshots**.
- **Screenshot → facts via GPT-4.1 vision** (`voice/vision.py`): reads a website screenshot into
  clean business facts. `temperature=0`, strict `UNREADABLE` sentinel (bad images are rejected,
  not invented), **cached OCR** (vision isn't re-billed on rebuild), token metering, and the same
  bot-wall / junk filter as every other source.
- Approved facts from all good sources are inlined into the prompt; onboarding auto-ingests the
  business profile.
  Files: `voice/vision.py`, `voice/extract.py`, `voice/ingest.py`, `tenants/kb_views.py`,
  `tenants/models.py`, `config/settings.py`, `frontend/src/pages/Settings.tsx`.

### Lead management
- **Edit a lead** — whitelisted fields only (excludes `call_script` and `is_dnc`, which keep
  their own audited flows).
- **Soft-delete → admin-only Bin** — restore or permanently purge. The UI never hard-deletes
  (all child FKs — CallLog, Consent, Appointment, Message, LeadEnrollment — CASCADE off Lead).
- **Full audit trail** — `lead.created / updated / deleted / restored / purged`, each with the
  actor and a before→after field diff, surfaced in Logs → Activity.
- **Guards so a binned lead is fully inert** (the key correctness fix): excluded from the leads
  list, detail, metrics, funnel, and CSV export; skipped by the scheduler retry, the retry task,
  and appointment reminders; `Call now` / `Send message` return 404. An inbound caller matched to
  a binned record is auto-restored.
- **RBAC** — the bin is gated by `IsTenantAdmin` (owner/admin role); `/auth/me` now returns the
  tenant role so the frontend can show the Bin nav to admins only.
  Files: `crm/models.py`, `crm/serializers.py`, `api/views.py`, `api/urls.py`,
  `api/dashboard_views.py`, `crm/services/scheduler.py`, `crm/tasks.py`, `voice/tools.py`,
  `tenants/auth_views.py`, `frontend/src/pages/{LeadDetail,LeadsBin}.tsx`,
  `frontend/src/{App.tsx,components/Sidebar.tsx,api/client.ts,types.ts}`.

### Migrations
- `crm/0011` — `Lead.is_deleted / deleted_at / deleted_by`.
- `tenants/0014` — `KnowledgeSource.content` + new `kind` choices (`text`, `screenshot`).

### Verification
- Backend HTTP-tested end to end: edit, soft-delete, hidden-from-list, in-bin, call-blocked,
  restore, purge guards, and the audit diff.
- Tenant-isolation regression suite: 14 tests green.
- Frontend `tsc --noEmit`: clean.

---

## 2026-07-12 — Reliable grounded text-mode voice agent (commit `1edd12d`)

- Consolidated the voice agent on **Telnyx ConversationRelay (text mode)** as the single path;
  disabled the raw-audio Realtime path behind `VOICE.ALLOW_REALTIME` (codec-mismatch path made
  unreachable).
- Fixed a fatal TeXML bug (unescaped `&` in the WebSocket URL) and stopped forcing `PreferredCodecs`
  on the dial (which muddied international calls).
- Hardened the `/voice/relay` handler (tolerant setup, query-string fallback, raw-frame logging).
- Upgraded the default voice; tightened replies; wired the grounded per-tenant prompt.
- Added per-tenant system logging (SystemLog + log views + Logs page).
