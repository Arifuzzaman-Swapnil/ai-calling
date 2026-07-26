# Progress Report of 27 July, 2026

**Snapshot taken:** 2026-07-27 03:55:43 (+06)
**Branch:** `feat/phase3-ops-dashboards-and-lead-memory` · **Base commit:** `f3cf6dc`
**Roadmap:** `AI_Calling_Platform_Combined_Development_Roadmap.md` (25 July 2026, Phases 3–9)

> **What changed since the 26 July report.** The previous tranche — Phase 3 ops dashboards and the
> Phase 4 lead-memory foundation — was **committed** as `f3cf6dc`. Everything counted below is the
> *new* uncommitted work on top of it: the **Phase 4 custom-questions system** (P4-09 → P4-21),
> P3-06/07/08 completion, and a set of security and hardening fixes.
>
> ⚠ **Nothing here is committed.** CI does not trigger on `feat/**`, so this branch has run no CI on
> push. The test files described below exist and were read; this report does **not** claim the suites
> pass, because they were not executed.

---

number of uncommitted files: **129**  (71 modified · 58 new)

number of uncommitted new files: **58**

number of uncommitted files insertions: **19,344**  (4,532 in tracked files + 14,812 in new files)

number of uncommitted files deletions: **326**

---

### Breakdown of that volume

| Area | Files | Insertions |
|---|---|---|
| New backend code (questions, answers, notes, briefs, analytics, storage, recordings) | 39 | 9,458 |
| New frontend code (Questions, CallDetail, LeadAnswers, CallNote, AppointmentBrief, QuestionAnalytics) | 14 | 4,361 |
| Modified tracked files | 71 | 4,532 |
| New documents (completion reports + independent audit + object-storage runbook) | 5 | 993 |

**Test volume added in this tranche:** 371 backend test cases and 74 frontend test cases in newly
added test files alone. Repo-wide the audit counts **1,190 backend tests across 62 files** and
**166 frontend tests across 17 files**.

---

## A note on how this report is scored

An **independent verification report** was produced against this exact tree
(`docs/reports/INDEPENDENT_VERIFICATION_REPORT_2026-07-27.md`, 273 lines). It verifies every roadmap
requirement at `file:line` and refuses to mark anything implemented without a citation. It is
markedly more rigorous than a narrative completion report, and its central finding is uncomfortable
enough to be worth quoting:

> *"The dominant failure mode is written-but-uninvoked code. Each of the following is implemented,
> unit-tested, and has zero production callers… Because each is tested in isolation, the suite stays
> green while the feature is inert."*

I used that audit as the evidence base for the tables below **and spot-checked its most
consequential claims against the source myself.** Results of that check:

| Audit claim | My verification | Verdict |
|---|---|---|
| S1 cross-tenant log disclosure — `call_timeline` joins `SystemLog`/`AuditLog` on `correlation_id` with no tenant filter | `api/log_views.py:451,457` — confirmed, both queries are unscoped | **Confirmed** |
| P3-09 gate is inert | `release.yml:33,36` `\|\| true`; `:49,140` `--report-only`; `:103,112` `exit-code: "0"` | **Confirmed** |
| `docs/operations/SECURITY_SCANNING.md` referenced but missing | File does not exist | **Confirmed** |
| P3-10 certification unexecuted | 0 ticked / 68 blank | **Confirmed** |
| `selection.next_question` has zero production callers | Only its own definition and `__all__` | **Confirmed** |
| `tools_for()` / `TOOL_PROFILES` have zero production callers | Only their own definitions | **Confirmed** |
| P4-04 — `refresh_latest_interaction_task` "is dispatched from nowhere" | **Stale.** `voice/postcall.py:147,157` now dispatches it on commit, deliberately **ungated**, with a comment stating it "must not ride on `enable_ai_scoring` or on the extraction LLM succeeding" | **Corrected — fixed after the audit was written** |

So the audit is accurate where I could check it, with one item already overtaken by a fix.

---

## All New Changes

### 1. According to points P4-09, P4-10, P4-11 — Question Builder, Conditional Logic, Question Sets

**We built / updated these files:**

- *new* `backend/intelligence/questions.py`, `question_serializers.py`, `question_views.py`
- *new* `backend/intelligence/services/conditions.py`, `services/selection.py`
- *new* `backend/intelligence/migrations/0002_aiquestion_aiquestionrevision_callquestionanswer_and_more.py`,
  `0004_aiquestion_stale_after_days_and_more.py`
- *new* `frontend/src/pages/Questions.tsx` + test, `frontend/src/components/QuestionEditor.tsx`
- *new tests* `intelligence/tests/test_questions.py`, `test_question_api.py`

**What user can see (new changes):**

A **Questions** page where a user builds the questions the AI must ask. Each question has a title,
the spoken text, spoken variations, an **answer type** (15 supported — short/long text, yes/no,
single/multi choice, number, currency, date, time, date-time, phone, email, address, rating,
custom), options and validation rules, a required/optional flag and a display order. Questions are
**archived, never deleted** — the model uses `PROTECT`, so historical answers can never be orphaned
by an edit. A **Preview** action runs the *real* validator against a sample answer, so what you see
in preview is what the call will actually accept. Reordering is via up/down buttons.

Question **sets** group questions into reusable templates (buyer, seller, rental, investor,
mortgage, support, confirmation, follow-up, re-engagement, custom), can be duplicated, activated
and versioned, and one question may belong to many sets. Each set shows its usage count and
revision history.

**What types of backend changes here:**

Six new models — `AIQuestion` (22 fields), `AIQuestionRevision`, `QuestionSet`, `QuestionSetItem`,
`CallQuestionAnswer` (17 fields), `AnswerValidationAttempt` — plus `AnswerType` (15),
`AnswerStatus` (8), `QuestionSetKind` and `CallDirection` enums. Sixteen new REST endpoints under
`/api/settings/questions*` and `/api/settings/question-sets*`.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `conditions.evaluate(rules, context)` | Decides whether a question should be asked at all. |
| `_op_equals` · `_op_not_equals` · `_op_contains` · `_op_not_contains` · `_op_empty` · `_op_not_empty` · `_op_greater_than` · `_op_less_than` · `_op_before` · `_op_after` | The ten operators the roadmap enumerates — one function each, so a bug in date comparison cannot affect string matching. |
| `_eval_node(node, context)` | Genuine recursion for nested all/any groups, rather than a flat single-level rule list. |
| `conditions.resolve_source(rule, context)` | Resolves a condition's left-hand side from another answer, lead status, campaign or service. |
| `conditions.validate_rules(rules)` | Validates a rule tree at save time, so a malformed condition is rejected in the builder rather than silently failing mid-call. |
| `conditions.describe(rules)` | Renders a rule tree as readable English for the UI. |
| `selection.build_plan(lead, ...)` | Builds the per-call question plan — the thing the prompt actually receives. |
| `selection.active_set_for(lead, ...)` | Picks the right question set by specificity score, so a campaign-specific set beats a generic one. |
| `selection.known_answers(lead)` / `refused_keys(lead)` / `stale_keys(lead)` | The three "don't ask this again" inputs — separated because *already answered*, *refused* and *gone stale* need different handling. |
| `selection._decide(question, item, known, refused, context, ...)` | The per-question ask/skip decision with its reason, so the call record can explain why a question was skipped. |
| `selection.outstanding_required(plan, *, asked_keys)` | Powers the before-close completeness gate. |
| `question_views.question_preview` | Runs the real validator on sample input so preview cannot drift from runtime behaviour. |
| `question_views.question_set_duplicate` / `question_set_activate` / `question_set_items` | Duplication, activation-with-version-bump, and ordered membership updates. |
| `question_views.question_restore` / `question_revisions` | Un-archive and revision history. |

⚠ **Known gap (from the audit, confirmed):** `selection.next_question` is written and tested but has
**zero production callers** — one-question-at-a-time and impatience gating are prompt-advisory only.
The `campaign`, `call_type`, `service_interest` and `appointment_type` assignment fields are stored
and serialized but never read by selection, and are not editable in the UI.

---

### 2. According to points P4-13, P4-14 — Real-Time Answer Collection and Validation

**We built / updated these files:**

- *new* `backend/intelligence/services/answers.py`, `services/validation.py`
- *new tests* `intelligence/tests/test_answers.py`
- *updated* `backend/voice/tools.py` (the `record_question_answer` tool end to end)

**What user can see (new changes):** Nothing directly — this runs during the call. The result is
what appears in the lead and call answer views below.

**What types of backend changes here:**

`CallQuestionAnswer` carries all 17 required fields and all 8 answer statuses (Answered, Partially
answered, Not asked, Skipped, Refused, Unknown, Needs confirmation, Conflicts). It has **three
idempotency layers**, including a `uniq_answer_per_call_question` constraint, and snapshots the
question text and version on create with a `PROTECT` FK — so a later question edit can never rewrite
a historical answer. `AnswerValidationAttempt` records every rejected attempt alongside the finally
accepted answer.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `answers.record_answer(...)` | The single write path for a spoken answer — validates, normalises, assigns a status, and records the attempt. |
| `answers._upsert(...)` | Idempotent write keyed on (call, question), so a tool retry updates rather than duplicates. |
| `answers._log_attempt(...)` | Persists failed validation attempts — the roadmap asks for the failures, not just the accepted value. |
| `answers._promote_to_fact(...)` | Turns a confirmed answer into a `LeadFact`, so questions and memory share one truth. |
| `answers.confirm_answer(...)` | Records explicit caller confirmation on an existing answer. |
| `answers.completion_for_call(call_log)` | Completion counts and conflicts for the call record view. |
| `answers.latest_by_question(lead)` | The lead-level "latest answer per question" view. |
| `validation.validate(question, raw, *, tenant)` | Type-driven validation dispatch — the entry point every answer passes through. |
| `_short_text` · `_long_text` · `_yes_no` · `_single_choice` · `_multi_choice` · `_number` · `_currency` · `_date` · `_time` · `_datetime` · `_phone` · `_email` · `_address` | One validator per answer type. `_yes_no` checks negatives *first*, so "no, not really" is not read as a yes. |
| `validation.classify_non_answer(raw)` | Separates "I don't know" from "I won't say" from silence — the distinction the four knowledge states depend on. |
| `_check_range` / `_check_length` / `_match_option` / `_spoken_number` | Bounds, option matching and spoken-numeral parsing ("two fifty" → 250). |

---

### 3. According to points P4-15, P4-16, P4-17 — Answers on the Lead, on the Call, and Automatic Call Notes

**We built / updated these files:**

- *new* `backend/intelligence/notes_models.py`, `note_views.py`, `services/notes.py`
- *new* `backend/intelligence/migrations/0003_appointmentbrief_callnote_questionstatdaily_and_more.py`
- *new* `frontend/src/components/LeadAnswers.tsx` + test, `CallNote.tsx` + test
- *new* `frontend/src/pages/CallDetail.tsx` + test
- *new* `backend/crm/migrations/0029_calllog_correlation_id.py`

**What user can see (new changes):**

On the **lead**, an answers panel showing each question, its latest answer, status, source call and
date, with edit / confirm / correct / internal-note / export actions. On a new **call detail page**,
a plan-vs-actual block: which questions were selected, which were skipped and why, completion counts
and conflicts.

A **call note** is generated for every call in four formats — short dashboard summary, human-readable
CRM note, full structured note and JSON. Its most important property is on screen: **confirmed facts,
unconfirmed information, AI interpretation and outstanding questions are rendered as separate
sections**, with explanatory text, so a reader can never mistake something the model inferred for
something the caller said.

**What types of backend changes here:**

Three new models — `CallNote`, `AppointmentBrief`, `QuestionStatDaily`. Note generation is idempotent
via `update_or_create`. `CallLog` gained `correlation_id` so a call can be traced across services.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `notes.build_note(call_log, *, tenant)` | Builds all four note formats in one pass from one source of truth. |
| `_confirmed_section` · `_unconfirmed_section` · `_interpretation_section` · `_outstanding_section` | The provenance separation the roadmap requires — four functions, so a fact cannot leak from one bucket into another. |
| `_questions_section` · `_corrections_section` · `_objections_section` · `_preferences_section` · `_commitments_section` · `_appointment_section` · `_next_action_section` | One section builder per required note element. |
| `_short_summary` / `_crm_note` | The dashboard one-liner and the human-readable CRM note. |
| `notes._dedupe(rows, key)` | Prevents the same fact appearing twice when it arrives from both an answer and an extraction. |
| `question_views.lead_answers` / `lead_answer_detail` | Lead-level answer list and authorised manual edit. |
| `question_views.call_questions` | Per-call plan-vs-actual with skip reasons. |
| `note_views.call_note` | Serves the generated note. |

⚠ **Known gaps (from the audit, not yet fixed):** `include_in_memory` — the "choose which answers
reach future call memory" control — **has zero readers**, so the toggle is inert. A dashboard
correction **overwrites the answer row in place**; there is no answer-level history. AI-inferred
`LeadFact`s appear in **no section** of the note.

---

### 4. According to points P4-18, P4-19, P4-20 — Appointment Enrichment, Preparation Brief, Completion Rules

**We built / updated these files:**

- *new* `backend/intelligence/services/briefs.py`
- *new* `backend/crm/migrations/0031_appointment_collected_appointment_question_set_and_more.py`
- *new* `backend/tenants/migrations/0016_tenantconfig_allow_required_override_and_more.py`
- *new* `frontend/src/components/AppointmentBrief.tsx` + test
- *updated* `backend/crm/services/booking.py`, `crm/services/google_calendar.py`,
  `frontend/src/pages/Appointments.tsx`

**What user can see (new changes):**

Every AI-booked appointment now carries a **preparation brief** — identity, original enquiry, first
and latest interaction, questions and answers, confirmed requirements, objections, motivation,
budget, timeline, communication preference, commitments, open questions and a recommended next step —
rendered on the Appointments page so a rep never has to replay the call.

**What types of backend changes here:**

`Appointment` gained `source_call`, `question_set` and `collected`. The brief propagates to five
destinations: the internal record, the Google Calendar description, the CRM, a rep notification and
the booked webhook.

The audit singles this out as **the best-executed requirement in the repository**, because the
internal-vs-customer-facing boundary is enforced *structurally rather than by convention*: a strict
allowlist in the Calendar description builder, a closed context dict in the notification path,
template modules that cannot reference the internal payload at all, and two negative regression
tests pinning it. A quality score or private staff note **cannot** reach a customer confirmation —
not because someone remembered to strip it, but because there is no code path that could carry it.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `briefs.enrich_appointment(appointment, ...)` | Attaches the collected answers and call linkage at booking time. |
| `briefs.build_brief(appointment, *, actor)` | Assembles all 14 required brief content items. |
| `_first_block` / `_latest_block` / `_requirements` / `_purpose` / `_next_step` | One builder per brief section. |
| `briefs.missing_required(lead)` | Surfaces unanswered required questions in the booking output and the brief. |
| `briefs.notify_rep(appointment, brief)` | Sends the rep their briefing at booking. |
| `briefs.fire_booked_webhook(appointment, brief)` | The `appointment.booked` integration event the audit found missing. |
| `booking.check_required_questions(...)` | The P4-20 completion gate, with four separate "never trap a caller" mechanisms including fail-open. |

⚠ **Known gaps (from the audit, confirmed as design-level):** **Dashboard manual booking bypasses
this entire tranche** — `api/views.py:1656` calls `scheduling.create_booking` directly, so no
`collected`, no brief, no rep notification, no webhook and no policy check. There are **three
divergent booking paths**, and the policy is enforced on only one. `schedule_followup` and
`assign_to_human` are enum labels with no behaviour, and **there is no API or UI to set the policy
at all** — so no tenant can leave the `allow_missing` default.

---

### 5. According to point P4-21 — Question Analytics Dashboard

**We built / updated these files:**

- *new* `backend/intelligence/services/analytics.py`
- *new* `frontend/src/components/QuestionAnalytics.tsx` + test
- *updated* `backend/config/celery.py` (nightly rollup beat task)

**What user can see (new changes):**

Per-question performance: selected count, asked count, answer rate, refusal rate, partial rate,
confirmation rate, conflict rate, answer time, drop-off, booking rate, skips and confusion — all
12 metrics the roadmap names. Recommendations (reword, make optional, reorder, remove, add a
condition) appear only above a **20-answer minimum sample**, and the code carries an explicit
no-auto-change guard with a test pinning it: a recommendation is never applied to a production
question without approval.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `analytics.rollup_day(day, *, tenant)` | Nightly pre-aggregation into `QuestionStatDaily`, so the dashboard does not scan every answer row on each load. |
| `analytics.report(tenant, *, days, question_set, campaign)` | The dashboard query over that rollup. |
| `analytics._merge_today(...)` | Folds in today's not-yet-rolled-up answers, so the dashboard is not a day stale. |
| `analytics.recommendations(rows)` | Turns metrics into advice, gated on `MIN_SAMPLE = 20`. |
| `analytics._row` / `_totals` / `_suggest` / `_empty_bucket` / `_order_of` | Row shaping, totals and one suggestion constructor per advice kind. |

⚠ **Known gaps (from the audit):** six correctness defects — `?campaign=` is silently ignored for
historical rows; `failed_attempts` are double-counted across question versions, which directly
inflates `confusion_rate` and produces **false "reword" advice**; `_merge_today` double-counts once
the rollup has covered today; a UTC-vs-tenant-timezone day boundary hides today's answers for ~4–5
hours daily; and `booking_rate` is reconstructed from a rounded value and under-reports.

---

### 6. According to points P3-06, P3-07, P3-08 — Logs, Recording Lifecycle, Object Storage

**We built / updated these files:**

- *new* `backend/api/csv_utils.py`, `api/recording_views.py`
- *new* `backend/crm/management/commands/migrate_media.py`, `verify_stored_objects.py`
- *new* `backend/crm/migrations/0030_calllog_recording_error_calllog_recording_source_url.py`
- *new* `backend/.env.staging.example`, `.env.production.example`, `docs/operations/OBJECT_STORAGE.md`
- *new tests* `test_log_filters.py`, `test_recording_lifecycle.py`, `test_storage_backend.py`,
  `test_disclosure_hardening.py`
- *updated* `backend/api/log_views.py`, `crm/utils/log_redaction.py`, `voice/recording.py`,
  `frontend/src/pages/Logs.tsx`, `frontend/src/components/RecordingPlayer.tsx`

**What user can see (new changes):**

A **call lifecycle timeline** on the call detail page. Log CSV export, with a formula-injection guard
so an exported cell beginning `=` or `+` cannot execute in a spreadsheet. Recordings now display all
**seven real lifecycle states** with ten stable error codes, a retry action for failed ingestion, and
a staff-only, typed, audited deletion.

**What types of backend changes here:**

Five log routes with the timeline join; redaction wired to **both** the console and database
handlers; correlation IDs propagated Django → Celery. Object storage moved from opt-in scaffolding to
a real configuration: `django-storages`/`boto3` in `requirements.txt`, boot validation, signed URLs,
a purge beat task, and two management commands (`migrate_media`, `verify_stored_objects`) plus an
operations runbook.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `csv_utils` formula-injection guard | Prevents an exported log line from becoming an executable spreadsheet formula. |
| `recording_views` retry / delete | Operator-triggered re-ingestion and audited deletion — neither existed before. |
| `migrate_media` (command) | One-time local-disk → bucket cutover. |
| `verify_stored_objects` (command) | Re-verifies stored object integrity against the recorded sha256. |
| `log_views.call_timeline` | The dial → webhook → recording → post-call lifecycle view. |

⚠ **Critical defect found in this area — see the security section below.**

---

### 7. Security and hardening

The audit ranks 12 findings. Three are worth stating plainly because they are **live in this tree**:

| # | Severity | Finding |
|---|---|---|
| **S1** | **Critical** | **Cross-tenant log disclosure.** `call_timeline` joins `SystemLog` and `AuditLog` on `correlation_id` with **no tenant filter**, while the middleware accepts a **client-supplied** `X-Request-ID`. Tenant A can pin a chosen correlation id, place a call, then read tenant B's log messages and audit actions through its own call timeline. Every other query in that file is scoped; these two are not. **I verified this directly at `api/log_views.py:451,457`.** |
| **S2** | **Critical** | **Fail-open cross-tenant knowledge read.** `rag.search` starts from `KnowledgeChunk.objects.all()` and filters only `if tenant is not None` — and the result is injected verbatim into the LLM prompt. |
| **S3** | **High** | **Unscoped lead write on a public webhook.** `messages_send` is `AllowAny`, validated against a single global Twilio token, then filters `Lead` by id with no tenant clause — and can trigger a DNC write or an SMS against any tenant's lead. |

Also flagged: **Django 5.0.6 is end-of-life** (the 5.0 series ended April 2025) and ~8 security
releases behind within its own series, with no lockfile so transitive dependencies float.

---

## Quick Overview — Phase 3 and Phase 4

**Scoring rule:** ✅ = fully implemented and verified against source with a `file:line` citation.
❌ = anything less, including substantial and well-tested partial work. The percentage is the
independent audit's fractional score, included so "❌ at 0.9" is not confused with "❌ at 0.0".

### Phase 3 — Operational Dashboard and Remaining Phase 2 Work

| ID | Task | Status | Score | Note |
|---|---|:---:|---:|---|
| P3-01 | Complete Shared Idempotency Adoption | ❌ | 0.90 | All six operations on the ledger, but `req_hash` is passed by only **2 of 6** call sites — so conflict detection is inert for four of them. |
| P3-02 | Feature Flags and Emergency Controls | ✅ | 1.00 | All five scopes, mandatory server-side reason, typed confirmation, audit, change-history tab. |
| P3-03 | Number Suppression Dashboard | ❌ | 0.90 | Global rows now block every tenant; but the UI lacks tenant/date/hash-prefix filters the backend supports, and `DELETE ?tenant_slug` returns 200 while removing nothing. |
| P3-04 | System Health Dashboard | ✅ | 1.00 | All 11 probes, four states, release identity, secret-leak test suite, staff-gated. |
| P3-05 | Dead-Letter Queue Dashboard | ❌ | 0.80 | Six audited routes with typed confirmation; UI missing the tenant, date-range and error-category filters despite full backend support. |
| P3-06 | System, Activity and Call Logs | ❌ | 0.60 | Timeline + CSV + redaction shipped, but **S1 leak**, `error_category` has no writer, no relay correlation, and the `/logs?correlation_id=` deep link is dead. |
| P3-07 | Recording Lifecycle Visibility | ✅ | 1.00 | Seven states, ten error codes, sha256 re-verification, retry, typed audited deletion. |
| P3-08 | Real Object Storage Deployment | ❌ | 0.80 | Fully configured with signed URLs and runbook — but **never run against a real bucket**; every test mocks storage, and signed URLs default off. |
| P3-09 | Make Security Scans Release-Blocking | ❌ | 0.15 | 389-line policy engine with expiring exceptions and 24 tests — **and it is inert**: `--report-only`, `\|\| true`, `exit-code: "0"`. A CRITICAL finding exits 0. |
| P3-10 | Complete Live Staging Certification | ❌ | 0.00 | 0 of 68 rows ticked. The file self-declares "this is the blank template". |

**Phase 3: 3 of 10 complete — 72% by weighted score.**

### Phase 4 — Lead Intelligence, Memory and Custom AI Questions

| ID | Task | Status | Score | Note |
|---|---|:---:|---:|---|
| P4-01 | Lead Fact Model | ❌ | 0.90 | All 15 fields + three-layer AI-assumption guard (DB constraint, service raise, post-hoc refusal). But `knowledge_state` has **no production writer**. |
| P4-02 | Lead Memory Event Timeline | ❌ | 0.75 | Append-only enforced; 14 of 19 event types actually emitted. Append-only is ORM-instance level only — a queryset `.update()` bypasses it. |
| P4-03 | Immutable First-Interaction Memory | ✅ | 0.95 | All 12 fields, three-tier immutability, idempotent seal, surfaced in prompt + brief + UI. |
| P4-04 | Latest-Interaction Memory | ❌ | 0.60 | **Audit is stale here** — the refresh task is now dispatched **ungated** from `postcall.py:157`, fixing the exact defect scored against it. Genuinely closer to ✅ than 0.60 suggests. |
| P4-05 | Memory Conflict Resolution | ❌ | 0.70 | Supersede chain + review queue + real Task. But `confirm_fact` bypasses the read-back gate, and evidence defaults to `""` — so a confirm with no evidence sets `explicitly_confirmed=True`. |
| P4-06 | Lead Memory Retrieval Service | ✅ | 0.95 | Exact required priority order, 1,800-char budget, citations, scope assertion. |
| P4-07 | Lead Information Update Tools | ❌ | 0.90 | 9 of 11 by name + 2 deliberately renamed with rationale. `set_next_best_action` writes no audit, no timeline event, no old value. |
| P4-08 | Post-Call Structured Extraction | ❌ | 0.75 | All 14 schema keys, evidence-less items dropped, identity never auto-applied. No per-item timestamp; **no idempotency guard** — a retry can emit a spurious correction nobody said. |
| P4-09 | Custom AI Question Builder | ❌ | 0.85 | All 22 fields, 15 of 15 answer types, 6 endpoints, real-validator preview, full UI. **IDOR on the campaign FK**; four assignment fields stored but never read. |
| P4-10 | Conditional Question Logic | ❌ | 0.70 | All 10 operators, genuine nested recursion, fail-open to ASK, staleness. `appointment_type` and `stage` sources are always empty. |
| P4-11 | Question Set and Template Management | ❌ | 0.85 | Sets, revisions, duplicate, activate, specificity scoring, usage count. No drag-and-drop; set hard-delete orphans attribution. |
| P4-12 | Question Execution During Calls | ❌ | 0.60 | Plan reaches the prompt; required-before-close gate exists. **`next_question` is dead code**; the prompt is built once, so the "ALL DONE" branch can never fire. |
| P4-13 | Real-Time Answer Collection | ✅ | 0.95 | Tool wired end to end, three idempotency layers, all 17 fields, all 8 statuses, snapshot-on-create with `PROTECT`. |
| P4-14 | Answer Validation and Confirmation | ✅ | 0.95 | All 15 types validated, negatives-first yes/no, read-back enforced, failed attempts recorded. |
| P4-15 | Question Answers in the Lead Dashboard | ❌ | 0.70 | Edit/confirm/correct/note/export all present. **`include_in_memory` has zero readers**; corrections overwrite in place with no history. |
| P4-16 | Question Answers in Each Call Record | ❌ | 0.70 | Plan vs actual, skip reasons, completion counts and conflicts all render. Confidence, confirmation badge and timestamp are not shown. |
| P4-17 | Automatic Call Notes | ❌ | 0.80 | Four formats with structural provenance separation. **AI-inferred facts appear in no section**; generation is gated on `enable_ai_scoring`, so "every call" is conditional. |
| P4-18 | Attach Collected Answers to Appointments | ❌ | 0.75 | All five propagation sites; the internal/customer boundary is **the best-executed requirement in the repo**. But dashboard manual booking bypasses the whole tranche. |
| P4-19 | Appointment Preparation Brief | ❌ | 0.85 | All 14 content items, regeneration signal correctly scoped, UI on Appointments. The async task is dead code — the signal rebuilds up to five briefs **synchronously on the live-call path**. |
| P4-20 | Required Question Completion Rules | ❌ | 0.40 | Five-mode enum + gate + four anti-trap mechanisms. But two modes have no behaviour, override has no caller, **there is no API or UI to set the policy**, and it is enforced on 1 of 3 booking paths. |
| P4-21 | Question Analytics Dashboard | ❌ | 0.75 | All 12 metrics + recommendations + no-auto-change guard. Six correctness defects, including double-counted attempts producing **false reword advice**. |

**Phase 4: 4 of 21 complete — 78% by weighted score.**

### Summary

| | 26 July report | This tree |
|---|---|---|
| Phase 3 fully complete | 5 (self-assessed) | **3** (independently verified) |
| Phase 4 fully complete | 8 (self-assessed) | **4** (independently verified) |
| Phase 3 weighted score | — | **72%** |
| Phase 4 weighted score | — | **78%** |
| P3–P9 overall | — | **50%** (30.50 / 61) |
| Appendix C Definition of Done | — | **9 of 23 met** |

**The ✅ count went down while the work went up.** That is not a regression — it is the difference
between a narrative self-assessment and a `file:line` audit. Phase 4 grew from 8 tasks with *any*
implementation to 21 with substantial implementation, and its weighted score is 78%; but only four
tasks survive a strict "fully implemented" test. The 26 July figures were over-read.

---

## What to fix first

The audit's P0 list, in its order:

1. **S1** — tenant-filter the `call_timeline` correlation joins; stop trusting the client `X-Request-ID`.
2. **S2** — give `KnowledgeChunk` a `TenantScopedManager`; make `rag.search` fail closed.
3. **S3** — tenant-scope the lead lookup in `messages_send`.
4. **S6** — switch `voice/tools.py` lead lookup to `for_tenant()`.
5. **S7** — scope the campaign FK in both question serializers.
6. **S4** — drop `--report-only` and the `|| true`; triage the baseline; write the missing `SECURITY_SCANNING.md`.
7. **S5** — Django 5.0.6 → 5.2 LTS; bump `requests`, `gunicorn`, `cryptography`; add a lockfile.
8. **S8/S9** — audit prompt activation and invite issue/accept; stop returning the raw invite token.
9. Add `intelligence` to the migration-safety loop; add `feat/**` to the CI push triggers.

Then the P1 theme, which is the single most valuable thing in the audit: **make what shipped actually
work.** Roughly a dozen subsystems are written, tested and never called. Because each is unit-tested
in isolation, CI stays green while the feature is inert — and no lint rule or coverage signal would
catch it.

---

## Known limitations of this report

1. **Nothing is committed and no tests were run.** CI does not trigger on `feat/**`, so this branch
   has run no CI on push. Every ✅ means "verified present in source", never "the suite is green".
2. **The scoring is inherited, then spot-checked.** I used the independent audit as the evidence base
   rather than re-deriving 31 verdicts. I verified seven of its highest-consequence claims directly;
   six confirmed, one (P4-04) already overtaken by a fix. The remaining verdicts I did not
   independently re-derive.
3. **The tree is a moving target.** It has changed on every one of the three occasions this report
   has been generated. Anything landing after 03:55:43 is not reflected here.
4. **Provider behaviour is unverified by anyone.** Neither this report nor the audit tested against a
   live Twilio, Telnyx, Retell, OpenAI or Google Calendar account, or a real S3/R2 bucket. Every
   provider test in the repo is mocked.
