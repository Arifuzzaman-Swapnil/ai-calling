# AI Calling Platform — Task-by-Task Implementation Plan

**Developer:** Arifuzzaman Swapnil · **Spec:** `AI_Calling_Platform_Combined_Development_Roadmap.md` (61 tasks)
**Evidence:** `docs/ROADMAP_GAP_ANALYSIS.md` (full file-by-file audit) · **Rule:** every user-facing task ships backend **and** frontend, in the existing theme.

---

## 1. Verified current state (re-checked today)

`manage.py check` clean · `makemigrations --check` reports no pending changes · **frontend `npm test`: 35 tests, 6 files, all passing.**

Three groups of uncommitted work exist:

| Group | Contents | Verdict |
|---|---|---|
| **A — Sprint 0 safety fixes** (mine, verified) | `fn_log_callback` cross-tenant write closed; AI disclosure non-removable; `phone_hash` recompute + `crm/0025`; `ALLOW_UNVERIFIED_TWILIO_WEBHOOKS`; `on_commit` task dispatch + `EMAIL_TIMEOUT`; `.dockerignore` + non-root image | Full suite run before/after — identical failure set, **zero regressions**. Ready to commit. |
| **B — Operator/UI foundation + P3-03** | vitest+RTL+jsdom harness (`vite.config.ts`, `src/test/`), shared components `Card` `ConfirmDialog` `Field` `JsonBlock` `Pager` `StatePill` (+tests), `RequireStaff`, `lib/errors.ts`, `pages/ops/Suppressions.tsx` (+tests), suppression endpoints `admin/suppressions[/check][/<pk>]`, `crm/0027` (`created_by`, `source`), `client.ts`/`Sidebar`/`TopBar`/`Admin` wiring | **Passes its own tests.** Written by an agent that exceeded a planning brief — never code-reviewed. Treat as a PR to review, not as trusted. |
| **C — Lead intelligence foundation** | `backend/intelligence/` app: `LeadFact`, `LeadMemoryEvent`, `LeadFirstInteraction`, `LeadLatestInteraction`, `MemoryReviewItem` + `services/{facts,snapshots,retrieval,extraction}.py`; `crm/0026` Campaign + `Lead.campaign` FK; wiring in `voice/agent.py`, `voice/tools.py`, `voice/postcall.py`, `booking.py`, `consent.py` | Imports cleanly, migration graph consistent. **Not reviewed, no frontend at all.** |

**Before anything else: review and commit A, B, C as three separate PRs.** Group C has no UI, so under the frontend rule it is not complete.

---

## 2. Frontend contract — binding on every task

Roadmap Appendix A: *"Frontend implementation for all user-facing tasks."* A task with no UI is not done.

### 2.1 Use the theme — never re-invent it

**Tokens** (`frontend/tailwind.config.js`): `base #0A0A0B` → `surface` → `raised` → `overlay`; borders `line` / `line-strong`; text `ink` / `muted` / `faint`; accent azure `#3B82F6` + `accent.hover` / `accent.soft` / `accent.fg`; `success` / `warning` / `danger` / `info`; Inter; shadows `card` / `pop` / `glow`.

**Classes** (`frontend/src/index.css`): `.card` `.card-hover` `.section-title` `.btn-primary` `.btn-outline` `.btn-ghost` `.btn-danger` `.btn-sm` `.input` `.select` `.textarea` `.label` `.field-hint` `.field-error` `.badge` `.chip` `.dot` `.table-wrap` `.table` `.modal-backdrop` `.modal-panel` `.skeleton` `.link` `.kbd`

**Components to compose:** `Modal`, `ConfirmDialog` (typed confirmation + required reason — already built and tested), `Card`, `Field`, `Pager`, `StatePill`, `JsonBlock`, `StatusBadge`, `ScoreBadge`, `EmptyState`, `ErrorState`, `Skeleton`, `Spinner`, `KpiCard`, `RecordingPlayer`, `Toast`. Icons: `lucide-react`.

**Rules:** no raw hex, no new colour tokens, no bespoke buttons/inputs · routes in `App.tsx` + nav entry in the `NAV` array in `Sidebar.tsx` (staff items use the existing `is_staff` pattern, or wrap in `RequireStaff`) · API calls declared in `frontend/src/api/client.ts` in its existing style · every list has loading / empty / error states · destructive actions go through `ConfirmDialog` · **every new page ships a `.test.tsx`** (the harness exists; 35 tests already pass).

---

## 3. Phase 3 — Operations (P3-01…P3-10)

| Task | Backend | Frontend | Status |
|---|---|---|---|
| **P3-01** Idempotency | Calendar create and usage recording are on `crm/services/idempotency.py` with deterministic keys; `ensure_event` is the single Calendar create path; the 3 ref-less SMS/email callers pass real `external_ref`s | `pages/ops/Idempotency.tsx` — ledger viewer with a protected-operation coverage strip, filters, `Pager`, lazily-fetched stored payload | ✅ |
| **P3-02** Feature flags | Add `user` scope to the POST (resolver supports it, API doesn't); mandatory reason; split `messaging` → SMS + email keys; enforce or delete `inbound_calls`; decide fail-open vs fail-closed + seed kill-switch rows; change-history endpoint | `pages/ops/FeatureFlags.tsx` — scope selector, `.badge` per scope, **red `danger` treatment for platform-wide stops**, `ConfirmDialog` with reason, history drawer | ❌ |
| **P3-03** Suppression | list / check / delete endpoints + `created_by`/`source` ✅ (group B). **Remaining: fix global matching** — `is_suppressed` filters by tenant so `tenant=NULL` rows never match any traffic | `pages/ops/Suppressions.tsx` ✅ (group B, 3 tests) | 🟡 review + fix |
| **P3-04** Health | 4-state model (Healthy/Degraded/Unavailable/Unknown); add probes for object storage, telephony, OpenAI, Google Calendar, Celery Beat, relay (5 of 10 subsystems covered today) | `pages/ops/Health.tsx` — subsystem grid using `Card` + `StatePill`, build SHA/env/release, staff-only detail | ❌ |
| **P3-05** Dead-letter queue | Staff REST for list/filter/retrieve/replay/discard/review; add a `reviewed` state; audit every action (the CLI writes none) | `pages/ops/DeadLetters.tsx` — filters, safe error detail in `JsonBlock`, bulk replay/discard via `ConfirmDialog` typed confirmation | ❌ |
| **P3-06** Logs | Filters for tenant/lead/call/provider/**correlation ID**/error category/severity/user/webhook type/date; correlation trace joining Django+relay+Celery; call lifecycle timeline; CSV export | Extend `pages/Logs.tsx` — filter bar, trace view, timeline, export button | 🟡 |
| **P3-07** Recordings | Expose expiry/sha/verification/deleted/failure reason in the serializer; authorised retry + audited delete endpoints | Extend `RecordingPlayer.tsx` — all 6 states (renders 2 today), retention expiry, provider, verification badge, retry/delete | 🟡 |
| **P3-08** Object storage | Install `django-storages[s3]`+boto3; per-env buckets; signed URLs or documented authed proxy; lifecycle; storage health probe | Storage row on the Health page | ❌ |
| **P3-09** Release gates | Flip `pip-audit`/`npm audit`/trivy from `\|\| true` / `exit-code:"0"` to blocking; expiring-waiver file; report artifacts. **Fix triggers** — `ci.yml` doesn't run on working branches; `release.yml` runs only on a `main` frozen at Phase 0 | — (add `npm test` to CI) | ❌ |
| **P3-10** Certification | Extend `STAGING_CERTIFICATION.md` with live telephony/booking/inbound/voicemail rows (it has none), execute on staging, record evidence | Screenshots as evidence | ❌ (28 boxes, 0 ticked) |

Also here: reconcile `.coveragerc` (omits routed billing/onboarding/permissions/webhooks, names a deleted file) and re-set the gate honestly.

---

## 4. Phase 4 — Lead intelligence & custom questions (P4-01…P4-21)

### 4.1 Memory foundation (P4-01…P4-08) — group C exists, needs review + UI

| Task | Backend | Frontend | Status |
|---|---|---|---|
| **P4-01** LeadFact | Exists in `intelligence/models.py`. Verify against the roadmap field list; reconcile naming (`normalised_value`), `confidence` type, and add `write_key` / `value_type` / `confirmation_method`. `unknown`/`not_asked`/`refused`/`not_applicable` must be structurally distinct from a value; an AI inference may never set `explicitly_confirmed` | **Facts panel on `LeadDetail.tsx`** — fact, value, `StatePill` status, confidence, source call link, evidence quote in `JsonBlock` | 🟡 no UI |
| **P4-02** Memory timeline | `LeadMemoryEvent` exists — verify append-only enforcement and the event taxonomy | **Timeline component on `LeadDetail.tsx`** — filter by call / event type / date | 🟡 no UI |
| **P4-03** First interaction | `LeadFirstInteraction` exists. **Confirm the two destructive writes are fixed**: `booking.py:46-48` overwrote `lead.message`; `voice/tools.py` overwrote `service_interest` | First-interaction `Card` on the lead profile | 🟡 |
| **P4-04** Latest interaction | `LeadLatestInteraction` exists — verify it updates after every call/message/appointment | Latest-state `Card` beside it | 🟡 |
| **P4-05** Conflict resolution | Supersede chain, confirmation task for low-confidence conflicts, read-back for critical values | **Review queue page** + conflict badges on facts | 🟡 |
| **P4-06** Retrieval | `services/retrieval.py` exists. Verify token budgeting and that **qualification data now reaches the live prompt** (it never did). Freeze `_memory_context(lead, tenant, objective)` as the single prompt entry point — four later sprints edit this function | "What the AI will know" preview on the lead | 🟡 |
| **P4-07** Update tools | Verify the new tools in `voice/tools.py`; alias rather than duplicate `mark_dnc`/`create_human_followup`. **Fix `gemini_brain.py:295`** — calls `run_tool` with no `tool_call_id`, so replay dedupe is inert on that path | Tool-activity rows in the call record | 🟡 |
| **P4-08** Extraction | `services/extraction.py` exists. Scope v1 to keys with real consumers (identity, verified facts, objections, commitments, unanswered questions, summary); park motivations/pain-points/analyses in the payload. **`CallLog.summary` must have exactly one writer** — chain the note builder after extraction | Extraction results + review-queue links on the call record | 🟡 |

### 4.2 Questions & appointments (P4-09…P4-21) — greenfield, ~30 d

| Task | Backend | Frontend | Status |
|---|---|---|---|
| **P4-09** Question builder | `AIQuestion` (15 answer types, validation rules, required flag, ordering, inbound/outbound). Bind `campaign` to the **real `Campaign` FK** (`crm/models.py:150`), not `utm_campaign` text | **`pages/questions/Builder.tsx`** — list + editor, type picker, drag ordering, spoken-wording preview | ❌ |
| **P4-10** Conditional logic | Operators (equals/contains/empty/gt/lt/before/after…), nested all/any groups, JSON storage + evaluator. Read confirmed answers from `intelligence.models.LeadFact` — add a **positive** test so a broken import fails loudly | Condition builder UI (nested groups) inside the editor | ❌ |
| **P4-11** Question sets | `QuestionSet` + membership + versioning (`AgentPrompt` is the precedent); duplication, activation, campaign/agent assignment | Set manager — drag-and-drop ordering, usage count, version history | ❌ |
| **P4-12** In-call execution | Selection + one-at-a-time asking, skip confirmed, rephrase, follow-ups, stop when impatient/ready | Plan-vs-actual view on the call record | ❌ |
| **P4-13** Answer collection | `record_question_answer` tool + `CallQuestionAnswer` snapshotting `question_version` + `question_text_snapshot` so edits never mutate history; 8 statuses | — (surfaced by P4-15/16) | ❌ |
| **P4-14** Validation | Per-type validate/normalise via `crm/utils/validate.py` + `datetime_resolver`. **Read-back required for name corrections, email, phone, appointment date/time, address, qualification budget, consent and DNC** — current gates stop at date/time | Inline `.field-error` + confirmation prompts | ❌ |
| **P4-15** Answers on lead | Latest + full history, filters, unanswered-required, conflicts, manual edit/confirm/correct, include-in-memory toggle | **Answers panel on `LeadDetail.tsx`** — `.table`, `StatePill`, history drawer, export | ❌ |
| **P4-16** Answers on call | Selected/asked/skipped, exact spoken question, evidence, confidence, completion counts | Answers section in the call record | ❌ |
| **P4-17** Call notes | 4 outputs (short summary, structured note, CRM note, JSON) separating confirmed / unconfirmed / AI interpretation | Notes tab with the 4 views (`JsonBlock` for JSON) | ❌ |
| **P4-18** Answers → appointments | Link lead/call/set/answers/summary into the appointment; push to internal record, Calendar description, CRM, notification, webhooks. **No internal scores in customer-facing confirmations** | Appointment detail shows attached info | ❌ |
| **P4-19** Prep brief | Generator covering all **14** enumerated elements; refresh on relevant change | **Brief view** on `Appointments.tsx` + printable layout | ❌ |
| **P4-20** Completion rules | Tenant policy: allow / require / override / book-and-notify / follow-up / assign-to-human | Policy control in `Settings.tsx`; missing-answers warning at booking | ❌ |
| **P4-21** Question analytics | Asked/answer/refusal/partial/confirmation/conflict rates, time, drop-off, booking rate, version comparison | **`pages/questions/Analytics.tsx`** — `KpiCard` row + per-question `.table` | ❌ |

---

## 5. Phases 5–9 — task summary

| Task | Backend | Frontend |
|---|---|---|
| **P5-01** Prompt components | 13 versioned components w/ status/owner/reason/approval; snapshot **all** versions per call | Component manager + diff |
| **P5-02** Provider tools | Generate the tool block dynamically w/ capability gating; extend `NoHallucinatedToolNamesTests`. Fix prompt-vs-code contradictions (hours 10AM–6PM vs `SCHED_OPEN_HOUR=9`; `lookup_current_info` ordered though web search is off; hardcoded identity) | — |
| **P5-03** CallPlan | Replace `script_for_dial`'s permanent stale reuse (`voice/script.py:154`) while preserving the dashboard-edited script | Call-plan viewer on the call record |
| **P5-04** Stage engine | 11 stages, allowed tools **enforced in `run_tool`**. Build-time invariant: every registered tool appears in ≥1 stage allowlist, unmapped defaults to allowed-with-warning — else the new memory/question tools are refused on every live call | Stage timeline |
| **P5-05/06** Opening | Scenario matrix + metrics (correct-person, permission, hang-up ≤10/20/30s, time-to-first-response) | Opening metrics panel |
| **P5-07/08** Closing | Checklist engine + completion/skip reasons; closing metrics incl. no-show | Closing checklist on the call record |
| **P6-01** Scorecard | Ship ~10 **deterministic** categories with real weights; judge categories advisory until ~50 hand-labelled calls agree (it feeds 3 downstream gates) | Scorecard display w/ per-category evidence |
| **P6-02** Hallucination | Capture the full call package; promote the grounded judge that already exists in `voice/eval/judge.py`; v1 = one "unsupported claim" finding with turn index + quote | Findings on the call record |
| **P6-03** Lead strategy | Versioned next-interaction strategy citing supporting calls | Strategy card on the lead |
| **P6-04/06/07** Proposals | `PromptProposal`, offline eval over **historical** transcripts, canary with sticky per-lead assignment (reuse the blake2b bucket in `tenants/flags.py`), auto-rollback | Proposal + canary dashboard |
| **P6-05** Clustering | **Measure first** — run the extractor over existing `CallLog`s; if no cluster clears the thresholds, ship as observability with manual proposals | Cluster explorer |
| **P6-08** Prompt mgmt | Approve/reject/activate/pause/rollback + audit every production change | Extend `pages/Prompts.tsx` |
| **P7-01/02** Voice | Per-tenant voice config + per-call snapshot (only `tts_voice` is per-tenant today; silence thresholds read keys absent from the settings dict; no max-call-duration; `realtime_voice` is dead code). **See decision 2** | Voice config UI in `Settings.tsx` |
| **P7-03** Adapters | Base/Twilio/Telnyx/Retell replacing 3 parallel dial modules + inline `_twiml` branching; protocol replay fixtures (budget a staging capture window) | — |
| **P7-04** Question selection | **Deterministic ordered policy**, not a multiplicative score: required+unanswered+condition-met → NBA-changing → optional by order, with impatience/readiness as hard cutoffs | — |
| **P7-05** Objections | Library w/ approved responses, prohibited claims, success rate; approval before global promotion. Define `crm.NextAction` here so P7-05 is day-1 independent | Objection library editor |
| **P7-06** Next best action | Replace the disposition→label lookup; store reason + confidence | NBA surfaced on the lead |
| **P8-01** KB approval | Draft/Approved/Rejected/Expired + approver/version. **Fix the silent-empty-KB defect**: `include_default_files=False` default + `onboarding_views.py:94` means app-onboarded tenants get an empty "Approved facts" block | Approval queue |
| **P8-02** Hybrid retrieval | pgvector + keyword + metadata + rerank + structured citations (today: every chunk loaded into Python, cosine in pure Python) | Retrieval quality panel |
| **P8-03/04** Conflicts & freshness | v1 = hours/contact/pricing with deterministic normalisers; others behind a flag. Scheduled re-crawl (no KB task exists today) + diffs | Conflict review + diff viewer |
| **P9-01** Isolation tests | Cover prompts, knowledge, recordings, webhooks, all 18 tools; **fix the permanently-green test** (`try/except: pass`, zero assertions); model-registry meta-test | — |
| **P9-02/03** E2E | Missing scenarios (wrong person, angry, interruptions, corrections, reschedule, transfer, provider/tool failure) + custom-question cases; relay WebSocket loop and silence watchdog are untested | — |
| **P9-04** Sales dashboard | Aggregate the disposition rates that exist but are never grouped; opening/closing success; **cost per qualified lead / per appointment** (define how `UsageRecord` is priced and joined); date/campaign/question-set/prompt/model/provider filters | Extend `Overview.tsx` + filter bar |

---

## 6. Order of work

1. **Review + commit groups A, B, C** as three PRs. Nothing else starts until the tree is clean.
2. **Allocate migration numbers centrally** in `docs/MIGRATION_GRAPH.md` — six sprint designs all claimed `crm/0026`, which is taken. Leaves today: `crm/0027`, `intelligence/0001`, `tenants/0013`. Consolidate all `crm_calllog` column additions into one migration.
3. **Finish Phase 3** (P3-01, P3-02, P3-04, P3-05, P3-08, P3-09 + the P3-03 global-match fix, P3-06/07 completion, then P3-10).
4. **Complete Phase 4 memory** — review group C, add its missing UI.
5. **Phase 4 questions** → **Phase 5** → **Phase 6** → **Phase 7** → **Phase 8/9**.

Hard edges: questions read facts · CallPlan consumes memory + questions · stage allowlists must include the new tools · learning evaluates components · question metrics need the question models.

**Effort:** ≈206 developer-days of engineering; ×1.4–1.6 for review, rework, merge conflicts, regression triage and staging → **≈14–16 months solo**, ~9–10 with a second developer.

---

## 7. Verification

- Backend: `cd backend && ./venv/Scripts/python.exe manage.py test` — capture the failure set before each task and diff after (10 failures are currently pre-existing, all from an unset `FIELD_ENCRYPTION_KEY`).
- Migrations: `makemigrations --check --dry-run` must report no changes.
- Frontend: `npm test` (35 passing today — never let that number go down) and `npm run build`.
- Per phase: the Appendix D completion report, checked against source, migrations, frontend, tests and live evidence.

---

## 8. Open decisions

1. **Groups B and C** — review and keep, or discard and rebuild? They pass their own tests but were never reviewed. *Recommendation: review as PRs and keep; discarding working, tested code is waste.*
2. **Phase 7 Realtime.** P7-01/P7-02 describe an OpenAI Realtime architecture. This product runs carrier ConversationRelay (Twilio/Telnyx do STT+TTS; the LLM works in text) and `voice/realtime.py` was deleted. VAD mode, `response.cancel` and played-audio truncation have no counterpart. Implement within ConversationRelay, or build a Realtime path as a separate stream? **Needs Abedin Tech's answer.**
3. **pgvector** for P8-02, or stay in Python?
4. **CI on Postgres** — four concurrency tests are skipped on SQLite, so duplicate-safety is never exercised.
5. **DLQ replay over REST** — the model docstring says replay is deliberately not a dashboard surface; the roadmap reverses it. Sign-off, not a silent change.
6. **Object storage provider** + per-environment credentials.
7. **Staging with real telephony** for P3-10, plus five sign-off owners.
8. **Schedule** — confirm 14–16 months solo, or add a second developer.
