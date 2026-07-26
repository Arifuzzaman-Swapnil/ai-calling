# Independent Verification Report — AI Calling Platform

**Date:** 27 July 2026
**Repo:** `Ai-Calling-NaimVai`
**Branch:** `feat/phase3-ops-dashboards-and-lead-memory`
**Commit SHA:** `f3cf6dc065274af1f889bb4d1b422904d220fe8b`
**Verified against:** `AI_Calling_Platform_Combined_Development_Roadmap.pdf` — 25 pages, Phases 3–9 plus Appendices A–D
**Scope requested:** P3–P5 and all appendices. P6–P9 recorded for Appendix C completeness.

**Method.** Line-level source verification across the backend Django project (excluding `backend/venv/`), 107 migrations, 83 frontend TypeScript/TSX files, 62 backend test modules (1,190 test methods), 17 frontend test files (166 tests), and 3 GitHub Actions workflows. No requirement is marked implemented without a `file:line` citation. Absences were confirmed by explicit repo-wide search, not inferred. Items that could not be established from source are listed in §9 as Not Verified rather than assumed either way.

---

## 1. Executive Summary and Overall Completion

Scoring: each requirement is weighted equally within its phase. Fully = 1.0, Partially = fractional against the requirement's own bullet list, Not = 0.

| Scope | Reqs | Score | % |
|---|---:|---:|---:|
| **Phase 3** — Operational Dashboard and Remaining Phase 2 Work | 10 | 7.15 | **72%** |
| **Phase 4** — Lead Intelligence, Memory and Custom AI Questions | 21 | 16.35 | **78%** |
| **Phase 5** — Dynamic Prompt and Call-Plan System | 8 | 1.55 | **19%** |
| **P3–P5 subtotal (assigned scope)** | **39** | **25.05** | **64%** |
| Phase 6 — Safe Self-Learning | 8 | 1.90 | 24% |
| Phase 7 — Natural, Accurate Sales Conversations | 6 | 1.65 | 28% |
| Phase 8 — Knowledge Accuracy and RAG | 4 | 0.30 | 8% |
| Phase 9 — Testing, Measurement and Certification | 4 | 1.60 | 40% |
| **Total P3–P9** | **61** | **30.50** | **50%** |

**Appendix C Definition of Done: 9 of 23 items met.**

Blocking failures against Appendix C: release security scans do not block (P3-09); no staging certification evidence (P3-10); no fresh CallPlan per call (P5-03); no conversation-stage engine (P5-04); no prompt proposal / evaluation / canary / rollback chain (P6-04, P6-06, P6-07); knowledge is neither approved nor conflict-checked before use (P8-01, P8-03); no end-to-end synthetic call tests (P9-03).

### Two findings that most change the picture

**1. Phase 5 is essentially not started — verified, not inferred.** A repo-wide search across `backend/` for `CallPlan`, `call_plan`, `PromptComponent`, `prompt_component`, `ConversationStage`, `IDENTITY_CONFIRMATION`, `VALUE_MATCH`, `closing_checklist` and `opening_variant` returns **zero matches**. `voice/script.py:165-166` reuses `lead.call_script` unchanged with no staleness check — the direct opposite of "a fresh CallPlan before every call."

**2. The dominant failure mode is written-but-uninvoked code.** Each of the following is implemented, unit-tested, and has **zero production callers**: `selection.next_question`, `tools_for()` / `TOOL_PROFILES`, `refresh_latest_interaction_task`, `refresh_appointment_brief_task`, `include_in_memory`, `evidence_turn_id`, `AnswerStatus.PARTIAL`, `ReviewKind.NEEDS_READBACK`, five `MemoryEventType` values, four `AIQuestion` assignment fields, and the `opening_analysis` / `closing_analysis` blobs that are extracted and paid for on every call and read by nothing. Because each is tested in isolation, the suite stays green while the feature is inert. This is why prior narrative completion reports over-read the delivered state, and it is the single most important thing to correct in the team's definition of done.

---

## 2. Requirement-by-Requirement Verification

Legend: ● Fully · ◐ Partially · ○ Not Implemented

### Phase 3 — Operational Dashboard and Remaining Phase 2 Work

| ID | Verdict | Evidence | Gap |
|---|---|---|---|
| **P3-01** Shared idempotency adoption | ◐ 0.9 | `crm/services/idempotency.py:75` `acquire()`; conflict branch `:103`; six operations on the ledger — `calendar:create` `crm/services/google_calendar.py:498`, `usage:record` `tenants/usage.py:38`, `call:start` `crm/services/retell.py:70`, `webhook:retell` `api/views.py:390`, `fn:book` `api/views.py:919`, `recording:store` `voice/recording.py:325`. Set pinned by `api/tests/test_idempotency_adoption.py:301`. Threaded concurrency `api/tests/test_concurrency.py:136,206` | **`req_hash` is passed by only 2 of the 6 call sites**, so "detect the same key with a different payload and return a conflict" is inert for `call:start`, `webhook:retell`, `fn:book` and `recording:store`. `usage.record` never calls `mark_failed`, leaving rows `PROCESSING` until lease expiry |
| **P3-02** Feature flags and emergency controls | ● 1.0 | `tenants/flags.py:77` `is_enabled` covering global / environment / tenant / user / percentage with rank resolution `:60-74`; written reason mandatory server-side `tenants/admin_views.py:123`; typed confirmation `frontend/src/pages/ops/FeatureFlags.tsx:511,541`; `IsAdminUser` `:101,186`; audit `flags.py:138,160`; change-history tab `FeatureFlags.tsx:602` | **No `UniqueConstraint` on `FeatureFlag`** (`tenants/models.py:342`) — concurrent writes to the same 4-tuple can both insert, after which `update_or_create` raises `MultipleObjectsReturned`. Flag deletion requires no written reason. Two keys are documented but unenforced (honestly badged in the UI) |
| **P3-03** Number suppression dashboard | ◐ 0.9 | `crm/models.py:339` + `is_suppressed()` `:381` (global rows now block every tenant); normalise-then-hash `tenants/admin_views.py:375`; enforced at all send paths `crm/utils/consent.py:72,111,144`; hash prefix only `admin_views.py:208-227`; re-key migration `crm/migrations/0032` | UI lacks the tenant, date-range and hash-prefix filters the backend supports (`Suppressions.tsx:59-65` vs `client.ts:321`). Reason not enforced server-side on create. `DELETE ?tenant_slug` returns HTTP 200 and writes an unsuppress audit row while removing nothing (`admin_views.py:397`) |
| **P3-04** System health dashboard | ● 1.0 | `api/health_probes.py` — all 11 probes at `:84,97,107,122,148,181,213,264,283,313`; four states `:34-37`; build SHA / environment / build time / release `:88-93`; `_safe_detail` funnel `:67`; staff-only `api/health_views.py:33`; secret-leak suite `api/tests/test_health_overview.py:104` | Storage probe performs a real write per uncached poll. Telephony and OpenAI are configuration-presence checks, not live probes (documented as deliberate) |
| **P3-05** Dead-letter queue dashboard | ◐ 0.8 | `api/dead_letter_views.py` — 6 routes, all `IsAdminUser`; typed confirmation computed server-side `:228`; redaction `:52`; audit `crm/services/dead_letters.py:68`; conditional-UPDATE claim `:95` | **UI is missing the tenant, date-range and error-category filters** despite full backend and typed-client support. Discard/review refusals return HTTP 200 with `ok:false`, which the UI reports as success |
| **P3-06** System, activity and call logs | ◐ 0.6 | `api/log_views.py` — 5 routes; lifecycle timeline `:383`; CSV formula-injection guard `api/csv_utils.py:17,33-39`; redaction `crm/utils/log_redaction.py:20-60` wired to both console and DB handlers; correlation Django→Celery `config/celery.py:18-39` | **Cross-tenant leak — see S1.** **`SystemLog.error_category` has no production writer**, so that filter is permanently empty. **No correlation propagation into the FastAPI relay** (`voice/relay_server.py`: 0 matches). UI is missing the lead, call and user filters. The `/logs?correlation_id=` deep link from `CallDetail` is dead — `Logs.tsx` never reads search params |
| **P3-07** Recording lifecycle visibility | ● 1.0 | Seven real states `crm/models.py:419-429`; ten stable error codes `:431-446`; sha256 re-verification `voice/recording.py:397-407`; retry `api/recording_views.py:49`; deletion staff-only + typed + audited `:129-188`; UI `frontend/src/components/RecordingPlayer.tsx:188` | Retry is `IsAuthenticated` rather than staff-gated, and unthrottled — any tenant member can dispatch a re-download and reset an idempotency ledger with `force:true` |
| **P3-08** Real object storage deployment | ◐ 0.8 | `backend/requirements.txt:57,61`; `config/settings.py:221-259`; boot validation `config/validation.py:60-89`; signed URLs `api/views.py:651-667`; purge beat `config/celery.py:81`; `verify_stored_objects.py`, `migrate_media.py`; `docs/operations/OBJECT_STORAGE.md` | **Never run against a real bucket** — every test mocks `FileSystemStorage.url`. Bucket-side lifecycle, CORS and versioning controls are prose only. Signed URLs default **off** |
| **P3-09** Release-blocking security scans | ○ 0.15 | Policy engine `scripts/audit_gate.py` (389 lines, `BLOCKING = {critical, high}` `:48`), `.github/security-exceptions.yml` with expiry and 2-approver criticals, 24 tests `api/tests/test_audit_gate.py` | **The gate is inert.** `release.yml:33,36` use `\|\| true`; `:49,140` pass `--report-only`; `:103,112` set trivy `exit-code: "0"`. A CRITICAL finding exits 0, so `deploy.yml:44` `verify-release` accepts the run as proof of scanning. `docs/operations/SECURITY_SCANNING.md`, referenced at `release.yml:53`, **does not exist**. `ci.yml` contains no scanning at all |
| **P3-10** Live staging certification | ○ 0.0 | `docs/operations/STAGING_CERTIFICATION.md:1-7` self-declares "**This file is the blank template**" | **0 of 68 rows ticked** (`grep -c "\[x\]"` returns 0; `grep -c "\[ \]"` returns 68). `docs/reports/certification/` does not exist. No call IDs, timestamps, screenshots or sign-off anywhere |

### Phase 4 — Lead Intelligence, Memory and Custom AI Questions

| ID | Verdict | Evidence | Gap |
|---|---|---|---|
| **P4-01** Lead fact model | ◐ 0.9 | `intelligence/models.py:133` — all 15 required fields `:148-193`; 11 fact categories `:52-67`; four knowledge states `:82-94`; three-layer AI-assumption guard: DB `CheckConstraint` `:212-215`, service raise `services/facts.py:145`, post-hoc refusal `:255` | **`knowledge_state` has no production writer.** `services/answers.py:82-93` returns before `_promote_to_fact`, so a caller's refusal never becomes a `REFUSED` fact, and `services/retrieval.py:170`'s "do NOT ask again" line can never fire |
| **P4-02** Lead memory event timeline | ◐ 0.75 | `intelligence/models.py:251`; append-only enforced via `save()` / `delete()` raising `:293-302`; 14 of 19 types emitted; API filters by call / type / date `views.py:203-234` | **Five declared types are never emitted**: `NEXT_ACTION_SET`, `DNC_MARKED`, `CALL_COMPLETED`, `MESSAGE_SENT`, `NOTE_ADDED`. Append-only is ORM-instance level only — a queryset `.update()` or `.delete()` bypasses it entirely |
| **P4-03** Immutable first-interaction memory | ● 0.95 | `intelligence/models.py:310`; all 12 fields `:325-347`; three-tier immutability `:367-392`; idempotent `seal()` `:394`; get-or-create only `services/snapshots.py:45,76`; surfaced in prompt `retrieval.py:249`, brief `briefs.py:163`, UI `LeadMemory.tsx:230` | `expectation` and `objection` are always blank — no caller passes `extra`. Only `utm_source` and `utm_campaign` captured. **Sealing runs only inside the LLM extraction branch** (see P4-04) |
| **P4-04** Latest-interaction memory | ◐ 0.6 | `intelligence/models.py:413`; all 9 fields `:431-450`; `refresh_latest` `services/snapshots.py:104`; prompt priority `retrieval.py:282,324` | **No refresh after a call unless LLM extraction succeeds.** `services/extraction.py:123-126` returns before `_apply`, and the whole dispatch is gated on `enable_ai_scoring` (`voice/postcall.py:142`). There is no `post_save` receiver on `CallLog`. `refresh_latest_interaction_task` (`intelligence/tasks.py:86`) exists for exactly this and is **dispatched from nowhere** |
| **P4-05** Memory conflict resolution | ◐ 0.7 | `_confidence_wins` `facts.py:107-119`; `_supersede` `:456-473` backed by partial unique constraint `models.py:205`; review queue `MemoryReviewItem` + real `crm.Task` `facts.py:305-356`; read-back keys `:52-60` enforced `:158` | **`facts.confirm_fact` bypasses the read-back gate entirely** (`:252-273`), and `_ConfirmLeadFactArgs.evidence` defaults to `""` — so `confirm_lead_fact(key="identity.email")` with no evidence sets `explicitly_confirmed=True`. `ReviewKind.NEEDS_READBACK` has no producer. The `timeline.appointment` key is never written. Review tasks are created with no `user=` assignment |
| **P4-06** Lead memory retrieval service | ● 0.95 | `services/retrieval.py:282` implements the exact required priority order; budget `MAX_BLOCK_CHARS = 1800` `:43` enforced at `:89`; citations `:55,110`; scope assertion `:298-305` | No message/SMS citations — no collector reads `crm.Message`. Commitments have no fulfilled state, so every past promise is re-injected at priority 1 forever (`:137-149`) |
| **P4-07** Lead information update tools | ◐ 0.9 | `voice/tools.py` — 9 of 11 by name (schemas `:385-550`, handlers `:1828-2013`, dispatch `:2173-2181`); the remaining 2 deliberately renamed to `create_human_followup` and `mark_dnc` with rationale at `:381-384`; evidence required in 8 schemas; idempotency `run_tool:2241`; audit on every `facts` path | `set_next_best_action` writes **no audit, no timeline event and no old value** (`:2003-2009`). `mark_dnc` writes no `LeadMemoryEvent`. Tenant filter is applied only `if tenant is not None` (`:806,815`) — see S6 |
| **P4-08** Post-call structured extraction | ◐ 0.75 | All 14 schema keys `services/extraction.py:49-64`; per-item confidence / speaker / evidence `:205-224` with no-evidence items dropped `:216`; review queue `:301`; identity never auto-applies `:267-289`; async Celery task `intelligence/tasks.py:20` | **No timestamp per item** — `evidence_turn_id` has no writer anywhere in the repo, so evidence deep-linking is dead. **No explicit idempotency guard**; a retry re-invokes the LLM at `temperature=0.1` and can supersede prior rows, emitting a spurious `FACT_CORRECTED` no caller ever said |
| **P4-09** Custom AI question builder | ◐ 0.85 | `intelligence/questions.py:105` — all 22 fields; 15 of 15 answer types `:33-49`; 6 endpoints `question_views.py:40-165`; archive-not-delete `:93` backed by `PROTECT`; preview runs the real validator `:204`; UI `pages/Questions.tsx` + `components/QuestionEditor.tsx` | **IDOR: the `campaign` FK is unscoped** — see S7. `is_archived` is client-writable, bypassing set cleanup and audit. **`campaign`, `call_type`, `service_interest` and `appointment_type` are stored and serialized but never read by selection, and are not editable in the UI** |
| **P4-10** Conditional question logic | ◐ 0.7 | All 10 operators `services/conditions.py:119-130`; genuine recursion for nested all/any `:156-170`; fail-open to ASK `:151`; staleness via `stale_after_days` `services/selection.py:145-177` and `_decide:326` | **The `appointment_type` and `stage` sources are always `""`** — `build_plan:265` never supplies them, so conditions on those can only match `empty`. `AnswerStatus.PARTIAL` is never persisted (`answers.py:100-103`) despite having readers. Stale answers are re-asked without a "is this still right?" framing |
| **P4-11** Question set and template management | ◐ 0.85 | `questions.py:244` + `QuestionSetItem:291`; revisions `:204`; duplicate `question_views.py:293`; activate `:328`; specificity scoring `selection.py:76-133`; `usage_count` `:285` | **No drag-and-drop** — up/down buttons only. Set-level `campaign` and `agent_name` are API-only. `CallQuestionAnswer` has no `question_set_version` despite the activation bump being justified by exactly that. Set hard-delete orphans historical attribution via `SET_NULL` |
| **P4-12** Question execution during calls | ◐ 0.6 | Plan reaches the prompt `voice/script.py:181` and `voice/agent.py:459,198-260`; skip-already-known `_decide:329`; rephrase on validation rejection `voice/tools.py:2119`; **required-questions-before-close gate `voice/tools.py:1543-1572`** plus booking gate `:1359` | **`selection.next_question` is dead code** (0 production callers) — one-question-at-a-time and impatience gating are prompt-advisory only. **`ready_to_book` has no producer anywhere.** The system prompt is built once at `init_session`, so the "ALL DONE" branch (`agent.py:221`) can never fire and answered questions remain listed for the whole call. Rephrase is wired to validation failure, not to a spoken confusion cue |
| **P4-13** Real-time answer collection | ● 0.95 | Tool registered end to end `voice/tools.py:551,751,789,2033,2183`; three idempotency layers including `uniq_answer_per_call_question` `questions.py:385`; all 17 fields `:327-365`; all 8 statuses `:64-80`; snapshot-on-create plus `PROTECT` FK | The `partial` status is unreachable in production (consequence of P4-10) |
| **P4-14** Answer validation and confirmation | ● 0.95 | All 15 types validated `services/validation.py:375-391`; negatives-checked-first yes/no `:143`; `READBACK_TYPES` `questions.py:55` enforced `answers.py:107`; fact-level read-back `facts.py:52-60`; `AnswerValidationAttempt` `questions.py:398` records failures | No `AnswerType.NAME`, so a name asked as short text never triggers read-back at the question layer. `validation.py:259` imports `voice.tools._parse_money` — an `intelligence → voice` layering inversion in the hot path |
| **P4-15** Answers in the lead dashboard | ◐ 0.7 | `question_views.py:360`; `components/LeadAnswers.tsx:89`; edit / confirm / correct / internal note / export all present; CSV export `api/dashboard_views.py:185` | **`include_in_memory` has zero readers** — the "choose which answers reach future call memory" control is behaviourally inert. **A dashboard correction overwrites the row in place; there is no answer-level history.** Confidence is serialized but never rendered. No question-set filter control. `unanswered_required` ignores which set applies to the lead |
| **P4-16** Answers in each call record | ◐ 0.7 | `question_views.py:460`; `CallQuestionsBlock` `LeadAnswers.tsx:377`; plan vs actual, skip reasons, completion counts and conflicts all rendered; answers in notes `services/notes.py:215` and post-call summary `voice/postcall.py:266` | Confidence, confirmation badge and timestamp are not rendered in this block. The plan is read from `CallLog.script`, but **inbound plans are built at `init_session` and may never be persisted there** (see §9) |
| **P4-17** Automatic call notes | ◐ 0.8 | `intelligence/notes_models.py:21`; four formats (`short_summary`, `crm_note`, `structured` ≡ the JSON output); provenance separation `services/notes.py:108,136,41` with explanatory UI `components/CallNote.tsx:136-194`; idempotent `update_or_create` `:82` | **AI-inferred `LeadFact`s appear in no section of the note at all** — `notes.py:136` excludes them from unconfirmed, and `_interpretation_section:162` only ever receives the extraction blob. Generation is gated on `enable_ai_scoring`, so "every call" is conditional. No dedicated identity or follow-up block |
| **P4-18** Attach collected answers to appointments | ◐ 0.75 | `crm/models.py:564-579` (`source_call`, `question_set`, `collected`); payload `services/briefs.py:57-78`; **all five propagation sites** `briefs.py:80,296,357` plus `crm/services/google_calendar.py:331-348`. **The internal-vs-customer-facing boundary is enforced structurally** — allowlist `google_calendar.py:308-328`, closed context dict `crm/tasks.py:178-185`, template modules that cannot reference the internal payload, and two negative regression tests | **Dashboard manual booking bypasses the entire tranche** — `api/views.py:1656-1679` calls `scheduling.create_booking` directly: no `collected`, no brief, no rep notification, no webhook and no P4-20 policy check. REST `fn_book_appointment` (`api/views.py:930`) omits `call_log=`, so `source_call` is NULL on that path. `notify_rep` only ever emails `tenant.owner` |
| **P4-19** Appointment preparation brief | ◐ 0.85 | `notes_models.py:69`; all 14 content items `briefs.py:149-196`; regeneration signal `intelligence/signals.py:163-198` correctly scoped to future booked non-test appointments; UI `components/AppointmentBrief.tsx` on `pages/Appointments.tsx:169` | **`refresh_appointment_brief_task` is dead code** — the signal instead rebuilds up to five briefs **synchronously on the live-call tool path**, inflating `version` on every answer recorded. `generated_by` is `on_delete=CASCADE`, so deleting a staff user deletes their briefs. Not reachable from `LeadDetail` |
| **P4-20** Required question completion rules | ◐ 0.4 | Five-mode enum `tenants/models.py:150-164`; `check_required_questions` `crm/services/booking.py:95-134`; four "never trap a caller" mechanisms including fail-open `:131` and hold-stays-active `voice/tools.py:1364`; surfaced in the brief and rep email | **`schedule_followup` and `assign_to_human` are enum labels with no behaviour** — `booking.py:124-127` collapses all three non-strict modes into one return. **`override=True` has no production caller.** **There is no API and no UI to set the policy** (`tenants/config_views.py:27-34` omits both fields; frontend search returns 0 hits), so no tenant can leave the `allow_missing` default. Enforced on **1 of the 3 booking paths** |
| **P4-21** Question analytics dashboard | ◐ 0.75 | `notes_models.py:112`; **all 12 required metrics** computed `services/analytics.py:66-114` and exposed `:268-289`; recommendations `:311-362` gated on `MIN_SAMPLE = 20`; explicit no-auto-change guard `:314-317` with a test pinning it; beat task `config/celery.py:104` | Six correctness defects: `?campaign=` silently ignored for all historical rows (`:161-182`); `failed_attempts` double-counted across question versions (`:106-114`), directly inflating `confusion_rate` and producing false `reword` advice; `_merge_today` double-counts once the rollup has covered today (`:175`); UTC vs `America/New_York` day-boundary skew hides today's answers for ~4–5 h daily; `_merge_today` drops answer time and display order; `booking_rate` is reconstructed from a rounded rate (`:299`) and systematically under-reports |

### Phase 5 — Dynamic Prompt and Call-Plan System

**Verified global negative:** repo-wide search across `backend/` for `CallPlan`, `call_plan`, `PromptComponent`, `prompt_component`, `ConversationStage`, `IDENTITY_CONFIRMATION`, `VALUE_MATCH`, `closing_checklist` and `opening_variant` returns **zero matches**.

| ID | Verdict | What exists | What the roadmap requires that is absent |
|---|---|---|---|
| **P5-01** Versioned prompt components | ◐ 0.3 | Monolithic `AgentPrompt` (`crm/models.py:1015`) with `content` / `version` / `is_active` / `weight`. The 13 named "components" exist as ad-hoc runtime string blocks inside `voice/agent.py:370-431` | No `PromptComponent` model. No owner, reason or approval status — `is_active` is the entire lifecycle. **`CallLog.prompt_version` hashes the fully rendered prompt, which embeds a minute-resolution timestamp (`agent.py:130-172`) and live calendar slots — so it is a per-call nonce, not a version key, and cannot group or compare anything** |
| **P5-02** Provider-specific tool prompting | ◐ 0.4 | The required test **does exist** — `api/tests/test_phase1_regressions.py:256-283` asserts every tool-like name in the rendered prompt appears in `OPENAI_TOOLS`; plus `api/tests/test_pipeline.py:1138` blocks stale Retell names | The tool block is **hand-written markdown** (`knowledge/agent_prompt_realestate.md:3-10`) naming 18 of 28 registered tools — all 10 Phase-4 memory tools are undocumented to the model. **`tools_for()` and `TOOL_PROFILES` (`voice/tools.py:2217-2230`) have zero production callers**; live paths pass the flat `OPENAI_TOOLS` (`agent.py:627,735`). Transfer / DNC / end-call are deliberately never suppressed (`tools.py:2211`). The test checks prompt ⊆ registered, never the reverse |
| **P5-03** Fresh call plan for every call | ○ 0.15 | The **question plan** is genuinely regenerated every dial (`voice/script.py:181-183` → `selection.build_plan`) and snapshots `question_set_version` | **No `CallPlan`.** `script_for_dial:165-166` reuses `lead.call_script` unchanged with **no staleness check** — a script edited once is pinned to that lead permanently, a behaviour codified by `intelligence/tests/test_answers.py:324`. 5 of 12 required fields present; objective, lead stage, missing facts, next action and closing goal all absent. No memory or knowledge version snapshot |
| **P5-04** Conversation stage engine | ○ 0.0 | Prose call flows in `knowledge/agent_prompt_realestate.md:109-220` | **0 of 11 stages.** No per-stage objective, required/optional fields, allowed tools, max questions, exit conditions, recovery or prohibited actions. No transitions persisted — `voice/postcall.py:51-62` builds a trace with no stage. `services/conditions.py:132-134` names P5-04 as future work and `stage` is always `""`. (`relationship_stage` in `intelligence/models.py:451` is lead lifecycle, not conversation stage) |
| **P5-05** Opening strategy engine | ◐ 0.3 | `voice/tenancy.py:121-149` `greeting()` — two branches | **2 of 9 scenarios.** The permission ask exists only on the outbound default and is silently lost whenever a tenant sets `welcome_greeting`. **Live self-contradiction: identity confirmation is instructed at `agent_prompt_realestate.md:111-112` and explicitly forbidden at `:36-38`**, so whether the correct person is ever confirmed is left to model chance. Hardcoded fallback business name at `tenancy.py:142` |
| **P5-06** Opening performance metrics | ○ 0.1 | Conversion only, grouped by prompt only (`tenants/prompt_views.py:86-125`) | 1 of 9 metrics. **`opening_analysis` — correct-person, permission asked, reason given — is extracted and persisted on every call (`extraction.py:87,140`) and read by nothing.** No model / voice / provider segmentation; **`CallLog` has no voice field at all**. Interruption counts and turn timestamps are captured raw and never derived |
| **P5-07** Closing checklist engine | ◐ 0.25 | One-shot required-question deferral `voice/tools.py:1543-1572`; booking read-back in prompt prose; three post-hoc QA rules `crm/services/call_evaluator.py:66-90` | No checklist model or engine. 2 of 9 items verified. **Completion and skip reasons are never stored** — `end_call_deferred` is not in the persisted trace. A spoken recap exists only on the booking path; DNC, callback and transfer outcomes get none. `closing_analysis` is captured and, like `opening_analysis`, never read |
| **P5-08** Closing performance metrics | ○ 0.05 | — | No "closing version" concept exists. 0 of 8 metrics aggregated. The deterministic closing rules are not even surfaced in `prompt_report`. **No-show rate is structurally uncomputable — `AppointmentStatus` (`crm/models.py:142-145`) has no `NO_SHOW` value** |

### Phases 6–9 (outside the assigned scope; recorded for Appendix C)

| ID | Verdict | Note |
|---|---|---|
| P6-01 Expanded quality evaluation | ◐ | 7 deterministic rules (`crm/services/call_evaluator.py:51-142`) against 16 required categories; opening, relevance, discovery, listening, memory, repetition, fact accuracy, knowledge grounding, interruption handling and closing are all absent as scored categories. Idempotent via `update_or_create:156` |
| P6-02 Grounded hallucination detection | ○ | Production input is `transcript[:8000]` only (`call_evaluator.py:212`), producing a bare boolean with no statement location and no taxonomy. Grounded judging exists **offline only** (`voice/eval/judge.py:22`) |
| P6-03 Lead-specific learning | ◐ | `LeadLatestInteraction` covers roughly 4 of 9 required fields; explicitly mutable and unversioned by design (`intelligence/models.py:414`) |
| P6-04 Prompt proposal system | ○ | `PromptProposal`: **0 hits repo-wide** |
| P6-05 Learning signal clustering | ○ | 0 hits |
| P6-06 Offline prompt evaluation | ◐ | A real harness exists: `voice/eval/*`, 17 scenarios, baseline diff `report.py:128-159`. **But `diff_baseline`'s `regressed` list is computed and discarded** (`crm/management/commands/eval_agent.py:119-123`) — a prompt that regresses without tripping a hard gate exits 0. No customer-data-leak checker |
| P6-07 Canary testing and rollback | ○ | Weighted A/B only (`AgentPrompt.weight`); selection is per-call weighted-random, **not sticky per lead**; no control/treatment labelling, no minimum sample size, **no rollback path** |
| P6-08 Prompt management dashboard | ◐ | Create / activate / deactivate / report plus UI. No approve/reject, no version diff, no rollback. **`tenants/prompt_views.py` contains zero `audit.log` calls** — production prompt changes are unaudited, a direct Appendix A violation |
| P7-01 Realtime voice configuration | ◐ | Voice, language and model are per tenant; interruption sensitivity, silence windows and STT model are global env only; speech speed, VAD mode, max response length, max call duration, noise handling and fallback mode are absent. Voice id and sensitivity are not snapshotted per call |
| P7-02 Full interruption handling | ◐ | Transcript truncation and repair `voice/agent.py:793-821`. No model-response cancel, no played-audio tracking, no carrier clear frame. `VOICE_STREAMING` defaults **off** with an in-code note to re-enable "once barge-in is hardened". No test across low/normal/aggressive sensitivity |
| P7-03 Carrier adapter layer | ○ | Search for `class .*Adapter` returns 0. Provider logic is inline `if provider == "telnyx"` (`voice/relay_server.py:125-172`) with three sibling dial modules and no shared interface. TwiML parity tests exist but are markup contracts, not WebSocket protocol replay |
| P7-04 Smart question selection | ◐ | Logic written and tested; **never invoked at runtime** |
| P7-05 Objection intelligence | ○ | No library model; only a scalar `objection_handling_score` |
| P7-06 Next best action engine | ◐ | Storage plus reason and confidence exist; the producer is a single LLM field, not a rules engine; outcomes are free text with no enumerated set |
| P8-01 Knowledge approval workflow | ○ | `KnowledgeSource.status` holds ingestion outcomes (`pending` / `ingested` / `error: …`), not Draft/Approved/Rejected/Expired. No approver, approval dates, version, region, service or fact category. Crawled content becomes retrievable immediately |
| P8-02 Hybrid knowledge retrieval | ○ | `voice/rag.py:148-162` loads **every tenant chunk into memory** and computes pure-Python cosine. No keyword search, no metadata beyond tenant, no reranking, no quality or latency measurement |
| P8-03 Knowledge conflict detection | ○ | Not found (the lead-fact contradiction detection in P4 is a different feature) |
| P8-04 Knowledge freshness monitoring | ○ | No beat entry, no recrawl / last-checked / review-due fields, no content diffing |
| P9-01 Tenant isolation test suite | ◐ | Strong where present: `api/tests/test_isolation.py` (28 tests), `test_tenant_safety.py` fail-closed, `test_tenant_integrity.py` 14-model scan; forged IDs and cross-tenant phone matches covered. **Memory, questions and answers have no dedicated isolation tests in `test_isolation.py`**; no security-event emission on violation |
| P9-02 Evaluation dataset | ◐ | 17 scenarios with expected facts and prohibited statements. No per-scenario expected tool calls, no stage progression, no declared outcome, **no custom-question execution scenarios** |
| P9-03 End-to-end automated call tests | ○ | No synthetic cross-provider tests; no scheduled canary calls; no canary alerting |
| P9-04 Sales performance dashboard | ◐ | Roughly 7 of 17 metrics. **No cost per qualified lead and no cost per appointment.** **All three metrics endpoints read zero query parameters** — no date, campaign, question-set, prompt, model or provider filter |

---

## 3. Security Issues (ranked)

| # | Severity | Finding | Location |
|---|---|---|---|
| **S1** | **Critical** | **Cross-tenant log disclosure.** `call_timeline` joins `SystemLog` and `AuditLog` on `correlation_id` with **no tenant filter**, while `CorrelationIdMiddleware` accepts a **client-supplied** `X-Request-ID` matching `^[A-Za-z0-9._-]{8,64}$` and persists it to `CallLog.correlation_id`. Tenant A can pin a chosen correlation id, place a call, then read tenant B's log messages and audit actions through its own call timeline. Every other query in the file goes through `_scope()`; these do not. | `api/log_views.py:451,457`; `utils/middleware.py:19-24`; `crm/services/telephony.py:99` |
| **S2** | **Critical** | **Fail-open cross-tenant knowledge read.** `rag.search` starts from `KnowledgeChunk.objects.all()` and filters only `if tenant is not None`; the result is injected verbatim into the LLM prompt. Reachable from `voice/tools.py:1494` whenever `_session_tenant` returns `None`. `KnowledgeChunk` has no `TenantScopedManager`, so the fail-closed idiom is unavailable. | `voice/rag.py:148-150,165-170` |
| **S3** | **High** | **Unscoped lead write on a public webhook.** `messages_send` is `AllowAny`, validated against a **single global** Twilio auth token rather than a per-tenant one, then does `Lead.objects.filter(id=data.get("lead_id"))` with no tenant filter — and can trigger `revoke_all()` (a DNC write) or an SMS send against any tenant's lead. | `api/views.py:1380-1393`; `api/auth.py:71` |
| **S4** | **High** | **Release gate is inert.** Both the dependency and image gates run `--report-only`; scanners run with `\|\| true` and `exit-code: "0"`. A CRITICAL finding produces a green `release.yml` run, which `deploy.yml:44` then accepts as proof that scanning occurred. | `.github/workflows/release.yml:33,36,49,103,112,140` |
| **S5** | **High** | **Django 5.0.6 is end-of-life** — the 5.0 series ended April 2025 and receives no further security patches; 5.0.6 is also ~8 security releases behind within its own series. `requests==2.32.3` (netrc credential leakage), `gunicorn==22.0.0` (request smuggling) and `cryptography==43.0.1` are also behind. No lockfile or hash pinning, so transitive deps float. | `backend/requirements.txt:2,8,35,67` |
| **S6** | **High** | **Same fail-open pattern on lead lookup.** `Lead` *does* have a fail-closed `for_tenant()`, but `_lead_qs` deliberately uses `filter(...)` with a conditional tenant clause, so an unresolved tenant yields an unscoped lookup by id or phone. | `voice/tools.py:805-807,815` |
| **S7** | **Medium** | **IDOR on campaign assignment.** `AIQuestionSerializer.campaign` and `QuestionSetSerializer.campaign` fall back to DRF's default `Campaign.objects.all()`, which is unscoped (`TenantScopedManager.all()` does not filter). A tenant admin can bind another tenant's campaign id. No test covers it. | `intelligence/question_serializers.py:28,143`; `crm/models.py:32-45,172` |
| **S8** | **Medium** | **Invite token returned in the API response body**, and the entire invite issue/accept flow — the privilege grant itself — is **unaudited**. | `tenants/team_views.py:41,43-67` |
| **S9** | **Medium** | **Production prompt changes are unaudited.** `tenants/prompt_views.py` contains zero `audit.log` calls despite activate/deactivate changing what live calls say. Appendix A requires audit logging for sensitive writes. | `tenants/prompt_views.py:42,61,130` |
| **S10** | **Medium** | **`ENCRYPTION_ALLOW_LEGACY_PLAINTEXT` defaults to `True`** — unprefixed plaintext credentials are read back silently. Disabling it is a manual documentation step with no boot assertion or CI check. | `tenants/fields.py:80` |
| **S11** | **Medium** | Recording **retry** is `IsAuthenticated` rather than staff-gated, and unthrottled; `force: true` resets an idempotency ledger. Deletion is correctly staff-only, so the two are inconsistent. | `api/recording_views.py:50,100-105` |
| **S12** | **Low** | `stripe_webhook` returns **HTTP 200 when `STRIPE_WEBHOOK_SECRET` is blank** — a silent accept-and-drop. `TokenRefreshView` has no scoped throttle and falls back to the 60/min anon bucket. | `api/billing.py:90-91`; `tenants/urls.py:21` |

---

## 4. Architectural Concerns

1. **Phase 4's write path has an all-or-nothing dependency on the LLM.** `refresh_latest`, `seal_first_interaction` and `build_note` all live inside `extraction._apply`, which is unreachable when the transcript is under 80 characters, the API key is missing, the API throws, or `enable_ai_scoring` is off. Three separate roadmap requirements that say "after every call" therefore degrade together, silently, on the same trigger.
2. **Written-but-uninvoked subsystems** (enumerated in §1). Each is unit-tested in isolation, so CI is green while the feature does nothing. There is no lint rule, coverage signal or CI check that would catch it.
3. **Three divergent booking paths.** `voice/tools.py:1383` (full), `api/views.py:930` (no `source_call`), `api/views.py:1663` (bypasses enrichment, brief, notification, webhook and policy). `crm/services/booking.py:3-6` documents two paths and omits the third.
4. **Fail-open vs fail-closed is inconsistent.** `TenantScopedQuerySet.for_tenant` returns `.none()` on a null tenant — the correct default — but the three highest-risk call sites (`rag.search`, `_lead_qs`, `messages_send`) each route around it with `if tenant is not None`.
5. **Synchronous work on the live-call path.** `refresh_briefs_on_intelligence_change` rebuilds up to five briefs inline on every `CallQuestionAnswer` save, each running `active_facts()` plus a 40-row query. `rag.search` is an O(N) full-table scan per lookup, also on the call path.
6. **Seventeen models carry a `tenant` FK with no `TenantScopedManager`**, including `KnowledgeChunk`, `GoogleAccount` (OAuth tokens), `SheetSource` (service-account JSON) and `TenantWebhook` (secret).
7. **Only 14.8% of views are role-gated** (18 of 122). `IsTenantOwner` and `IsTenantMember` are defined and never used; there is no member-vs-admin read/write split, so a member has full write access to leads, calls, recordings, config and the KB. `tenants/permissions.py` is also in the coverage omit list.
8. **Prompt strategy is prose, not structure.** Phases 5, 6 and 7 all depend on the stage engine and prompt components that do not exist, so their partial credit is uncollectible until P5-01 and P5-04 land. P5-04 in particular is a prerequisite for P4-10's `stage` condition source, P5-02's profile gating and P7-04.

---

## 5. Test Coverage

**1,190 backend tests across 62 files; 166 frontend tests across 17 files. CI runs the backend on PostgreSQL 16 with `coverage --fail-under=68`.** Quality is high where coverage exists — tests assert behaviour and negatives rather than presence (`api/tests/test_health_overview.py:104` seeds a fake secret into every probe and asserts it never surfaces; `intelligence/tests/test_phase4_gaps.py:80` asserts the Calendar description never leaks internal detail; `test_step1_wiring.py` spies on call sites rather than services, specifically to catch dead code).

**Structural gaps:**
- `voice/`, `crm/` and `tenants/` have **no test packages of their own**, yet all three are in the coverage `--source` list. Their coverage is entirely incidental via `api/tests`. This is the main reason the gate sits at 68%.
- `.coveragerc:33,50` omits `tenants/permissions.py` — the authorization layer is excluded from the gate.
- **The frontend has no coverage configuration at all**, and `"lint"` is an alias for `tsc` (`frontend/package.json:12`) — no ESLint config or dependency exists, and CI never invokes lint.
- CI push triggers exclude `feat/**` (`ci.yml:23`), so **this branch runs no CI on push**, and a PR targeting anything other than `main` or `integrate/**` runs none either.
- `migration-safety` loops `for app in crm tenants` (`ci.yml:118`), so **all four `intelligence` migrations bypass the destructive-SQL scan** — the same denylist-by-omission bug the file's own header warns about.
- Concurrency tests are `@skipUnless(_POSTGRES)`. Correct in CI, but a developer on the default SQLite silently loses every race assertion — including the booking `select_for_update` guards and the advisory-lock dedupe — with no warning printed.

**Missing tests, highest value first:** cross-tenant `call_timeline` correlation join; `rag.search` with `tenant=None`; `messages_send` with a cross-tenant lead id; campaign-FK isolation; `confirm_fact` with empty evidence on a read-back-required key; the degraded post-call path's snapshot side effects; `AppointmentListCreateView.create` enrichment and policy; `schedule_followup` / `assign_to_human` behaviour; `rollup_day(today)` combined with `report()`; two question versions within one day; queryset-level bypass of the append-only timeline.

---

## 6. Code Quality Observations

**Strengths — genuinely above average for a project at this stage:**
- Comments explain *why*, including candid admissions of limits: `voice/tools.py:381-384` on the two deliberately renamed tools; `intelligence/notes_models.py:24-29`; `crm/services/google_calendar.py:308-328` on the Calendar allowlist rationale; `ci.yml:8-11` on the app-label bug that had silently excluded `voice/` from coverage.
- The internal-vs-customer-facing boundary — the hardest requirement in Phase 4 — is enforced **structurally rather than by convention**: a strict allowlist in the Calendar description builder, a closed context dict in the notification path, template modules that cannot reference the internal payload at all, and two regression tests pinning the negative. This is the best-executed requirement in the repository.
- Three-layer defence on the "no AI assumption may be saved as a confirmed fact" invariant: a DB `CheckConstraint`, a service-level raise, and a post-hoc refusal in `confirm_fact`.
- `docs/operations/` contains 11 real runbooks (1,412 lines) covering deploy, rollback, database / Redis / provider / storage outage, backup-restore, incident response and secret rotation.

**Weaknesses:**
- `docs/MIGRATION_GRAPH.md` is materially stale: it claims "only two apps own migrations" (three do), and names leaves `crm/0019` and `tenants/0009` when the actual leaves are `crm/0032` and `tenants/0016`. **Twenty migrations have no documented intent or rollback note**, including two data migrations whose `reverse_code` is a silent no-op — a fact documented nowhere.
- `docs/runbooks.md` §4 instructs an operator to hand-write a key-rotation management command that **already exists** (`tenants/management/commands/rotate_encrypted_fields.py`) and is safer, being idempotent and resumable. During a live key-compromise incident this would send someone down the riskier path.
- `docs/operations/SECURITY_SCANNING.md` is referenced by `release.yml:53` and does not exist. There is no dead-letter replay runbook despite the DLQ being a first-class UI surface with bulk destructive actions.
- Three different files are called "runbook" (`RUNBOOK.md`, `docs/runbooks.md`, `docs/operations/`) for three different audiences.
- Dead-code accumulation (§4.2) with no automated check to surface it.

---

## 7. Priority-Ranked Remediation Roadmap

### P0 — Security and release integrity (~3–5 days)
1. **S1** Tenant-filter the `call_timeline` correlation joins (`log_views.py:451,457`); namespace or stop trusting the client `X-Request-ID` (`utils/middleware.py:22`). Add a cross-tenant regression test.
2. **S2** Give `KnowledgeChunk` a `TenantScopedManager`; change `rag.search` to `.for_tenant(tenant)` so it fails closed. Test with `tenant=None`.
3. **S3** Tenant-scope the lead lookup in `messages_send`, resolving tenant from the receiving number.
4. **S6** Switch `voice/tools.py:805,815` to `Lead.objects.for_tenant(tenant)`.
5. **S7** Scope the `campaign` FK queryset in both question serializers; make `is_archived` read-only.
6. **S4** Drop `--report-only` (`release.yml:49,140`) and the `|| true` at `:33,36`; triage the resulting baseline; write `docs/operations/SECURITY_SCANNING.md`.
7. **S5** Upgrade Django 5.0.6 → **5.2 LTS**; bump `requests`, `gunicorn`, `cryptography`; pin `urllib3`; add a lockfile.
8. **S8/S9** Add `audit.log` to prompt create/activate/deactivate and to invite issue/accept; stop returning the raw invite token in the response body.
9. Add `intelligence` to the `migration-safety` app loop; add `feat/**` and `chore/**` to the CI push triggers.

### P1 — Make what shipped actually work (~1.5–2 weeks)
10. **P4-04 / P4-17 degraded path:** dispatch `refresh_latest_interaction_task` and note generation from a `CallLog` post-save (or unconditionally from `postcall.save_call`), independent of `enable_ai_scoring` and of LLM success. Seal the first interaction there too.
11. **P4-05:** enforce `READBACK_REQUIRED_KEYS` inside `facts.confirm_fact`; make `evidence` required on `_ConfirmLeadFactArgs`; emit `ReviewKind.NEEDS_READBACK` when a critical value is downgraded.
12. **P4-18 / P4-20:** route `AppointmentListCreateView.create` through `booking.book_for_lead`; pass `call_log=` from `fn_book_appointment`; implement `schedule_followup` and `assign_to_human`; expose `required_question_policy` and `allow_required_override` in `AgentConfigSerializer` and the Settings UI; wire the override to a real caller.
13. **P4-15:** make `include_in_memory` actually filter `selection.known_answers` and `_promote_to_fact`; add a `CallQuestionAnswerRevision` so dashboard corrections preserve history.
14. **P4-01 / P4-02 / P4-07:** write `knowledge_state` from the refused/unknown answer branch; emit the five dead `MemoryEventType` values; add audit, timeline event and old-value capture to `set_next_best_action` and `mark_dnc`.
15. **P4-21:** fix the six analytics defects — campaign filter, per-version attempt attribution, `_merge_today` overlap and timezone skew, dropped answer-time/order fields, and the truncated booking-rate reconstruction.
16. **P4-19:** call `refresh_appointment_brief_task.delay(...)` from the signal instead of rebuilding synchronously; change `generated_by` to `SET_NULL`.
17. **P4-17:** feed AI-inferred `LeadFact`s into `_interpretation_section`.
18. **P3-06:** write `error_category` from real log call sites; propagate the correlation ID into the FastAPI relay; add the missing lead/call/user UI filters; fix the `/logs?correlation_id=` deep link.
19. **P3-05 / P3-03:** add the missing tenant, date-range, error-category and hash-prefix filter controls; return 409 on discard/review refusal.
20. **P3-01 / P3-02:** pass `req_hash` at the remaining four idempotency call sites; add a `UniqueConstraint` on `FeatureFlag(key, tenant, user, environment)`.
21. **P3-07:** make recording retry staff-gated and throttled.

### P2 — Phase 3 completion (~1 week plus external dependencies)
22. **P3-08:** run a real R2/S3 cutover in staging; verify integrity, signed URLs and lifecycle deletion; record the evidence.
23. **P3-10:** execute the 68-row certification against real staging and record it under `docs/reports/certification/<full-40-char-SHA>/`. Blocked on infrastructure and credentials outside the developer's control — escalate now, since it also gates Appendix C.

### P3 — Phase 5 (~3–4 weeks; the largest single gap)
24. **P5-04 first** — the stage engine unblocks P4-10's `stage` source, P5-02's profile gating and P7-04. Implement 11 stages with per-stage objective, required/optional fields, allowed tools, max questions, exit conditions, recovery and prohibited actions; persist transitions on `CallLog`.
25. **P5-01** — split the prompt into `PromptComponent` rows with version, status, owner, reason and approval; snapshot component versions per call; replace the nonce-like `prompt_version` with a real component-set hash.
26. **P5-03** — build `CallPlan` with all 12 required fields; add staleness expiry to `lead.call_script`; snapshot memory and knowledge versions.
27. **P5-02** — generate the tool instruction block from `tools_for(profile)`; add the reverse test (registered ⊆ prompt).
28. **P5-05 / P5-07** — nine opening scenarios; resolve the identity-confirmation contradiction in the bundled prompt; closing checklist with persisted completion and skip reasons.
29. **P5-06 / P5-08** — surface the already-captured `opening_analysis` and `closing_analysis`; add a `voice` field to `CallLog`; add `AppointmentStatus.NO_SHOW`; aggregate by prompt, model, provider and voice.

### P4 — Phases 6–9 (sequence after P5)
30. P6-04 proposals → P6-06 with regressions made blocking → P6-07 canary with sticky per-lead assignment and automatic rollback.
31. P8-01 approval states → P8-02 hybrid retrieval on a real index (the current O(N) in-memory scan sits on the live-call latency path) → P8-03 and P8-04.
32. P7-03 carrier adapters, P7-05 objection library, P7-01/P7-02 realtime configuration and full interruption handling.
33. P9-01 add memory / question / answer isolation tests; P9-02 add custom-question and expected-tool-call scenarios; P9-03 scheduled canary calls; P9-04 filters and cost metrics.

---

## 8. Recommended Execution Plan to 100%

| Sprint | Weeks | Content | Exit criterion |
|---|---|---|---|
| **S1 Security and gates** | 1 | P0 items 1–9 | S1–S9 closed with regression tests; `release.yml` blocks a deliberately seeded CRITICAL; Django on 5.2 LTS; CI runs on this branch |
| **S2 Phase 4 correctness** | 2–3 | P1 items 10–17 | No inert code path left in Phase 4; every "after every call" requirement fires on the degraded path; the policy is configurable from the UI; all three booking paths converge |
| **S3 Phase 3 closeout** | 4 | P1 18–21 plus P2 22 | Every roadmap-named filter is reachable from the dashboard; a real bucket has been exercised in staging |
| **S4 Certification** | 4–5 (parallel) | P2 23 | 68 of 68 rows evidenced; `docs/reports/certification/<SHA>/` populated and signed off by a non-developer |
| **S5 Stage engine and prompt components** | 6–8 | P3 24–25 | 11 stages persisted; `PromptComponent` versioned and snapshotted; the `stage` condition source is live |
| **S6 Call plan, openings and closings** | 9–10 | P3 26–29 | A fresh `CallPlan` per call; the tool block is generated; opening and closing metrics aggregate by version |
| **S7 Safe learning** | 11–13 | P4 30 | Proposal → offline evaluation (blocking) → canary → automatic rollback works end to end |
| **S8 Knowledge and measurement** | 14–16 | P4 31–33 | Only approved knowledge reaches prompts; hybrid retrieval; scheduled canary calls; sales dashboard filters and cost metrics |

**Verification required at each sprint exit:**
- `cd backend && python manage.py test` against **PostgreSQL** — SQLite silently skips every concurrency test. All 1,190 tests must stay green, and `coverage --fail-under` should be raised as `voice/`, `crm/` and `tenants/` gain their own test packages.
- `cd frontend && npm run test && npm run build`.
- For each requirement closed, run the specific negative test that proves the gap is shut — for example, a cross-tenant `call_timeline` request must omit the foreign rows, and `rag.search(tenant=None)` must return `[]`.
- Each sprint exit requires an Appendix D completion report checked **against the source**, not against the narrative. This audit found several requirements described as complete in existing reports whose runtime behaviour was inert.

---

## 9. Explicitly Not Verified

Stated as unverified rather than assumed either way:

- Runtime behaviour of any live provider (Twilio, Telnyx, Retell, OpenAI, Google Calendar). No staging environment or credentials were available; every provider test in the repo is mocked.
- Whether the S3/R2 signed-URL path works against a real bucket. The existing Phase 3 report states it has never been run against one.
- Whether the test suite currently passes on this branch. CI does not trigger on `feat/**`, and executing the suite would create a test database, which is outside the scope of a read-only audit.
- Whether `CallLog.script` is written on the inbound path — this determines whether P4-16's plan-vs-actual view works for inbound calls. The plan is built at `init_session` into `session.script`; no writer back to `CallLog.script` was located, but `voice/postcall.py` was not exhaustively traced for one.
- Specific CVE identifiers for the outdated dependency pins. Versions and end-of-life status were verified from `requirements.txt`; advisory matching should be performed by enabling `pip-audit` (P0 item 6), which the repo already has tooling for.
- The enumerated model list behind `test_tenant_integrity.py`'s "fourteen models are scanned" claim — the count was read from the test, not from `audit_tenant_integrity.py`.
