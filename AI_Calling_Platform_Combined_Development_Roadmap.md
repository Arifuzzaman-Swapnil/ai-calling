# AI CALLING PLATFORM

## Combined Development Roadmap and Developer Task Specification

Production Operations | Lead Intelligence | Memory | Prompt Learning | Custom Questions | Sales Performance

| | |
|---|---|
| **Prepared for** | Abedin Tech |
| **Assigned developer** | Arifuzzaman Swapnil |
| **Source baseline** | Phase 2 Independent Verification Report, branch merge/phase1b-final, commit c75e491 |
| **Roadmap scope** | Phases 3 to 9 |
| **Document date** | 25 July 2026 |

**CONFIDENTIAL - DEVELOPMENT ASSIGNMENT**

---

## 1. Document Purpose

This document combines the verified Phase 2 follow-up tasks, the complete product intelligence roadmap, and the custom AI question-and-answer requirements into one developer-ready assignment. It is intended to be used for sprint planning, implementation, review, testing and final acceptance.

> **Verified starting point**
>
> The independent report verified 13 of 14 Phase 2 workstreams as fully implemented. Shared idempotency was the only partial item: four operations use the common ledger directly, while Calendar creation and usage recording are protected by other duplicate-safe mechanisms. The next roadmap therefore focuses on operational UI, lead intelligence, conversation quality and safe learning instead of repeating completed infrastructure work.

## 2. Product Goals

- Make the platform easier to operate without server access or command-line tools.
- Make lead information evidence-backed, correction-aware and tenant-safe.
- Preserve both the first interaction and the latest interaction for every lead.
- Generate a fresh, relevant call plan before every call.
- Allow users to create questions the AI must ask and collect answers during calls.
- Show collected answers in the dashboard, call notes, lead profile and appointment details.
- Improve opening, discovery, objection handling, booking and closing quality.
- Create a safe self-learning system that proposes prompt improvements without uncontrolled prompt drift.
- Measure prompt, model, provider and question performance against real business outcomes.

## 3. Delivery Principles

- Complete one phase at a time with migrations, tests, documentation and a completion report.
- All data access and writes must be tenant-scoped and permission-checked.
- All high-risk operations must be idempotent, auditable and replay-safe.
- No AI-generated assumption may be saved as a confirmed lead fact.
- Production prompts must not be rewritten directly from one completed call.
- Historical call records, question versions and prompt snapshots must remain immutable.
- Operational controls must never expose raw secrets, tokens or unredacted sensitive information.

## 4. Roadmap Overview

| Section | Scope |
|---|---|
| Phase 3 | Operational Dashboard and Remaining Phase 2 Work |
| Phase 4 | Lead Intelligence, Memory and Custom AI Questions |
| Phase 5 | Dynamic Prompt and Call-Plan System |
| Phase 6 | Safe Self-Learning and Prompt Improvement |
| Phase 7 | Natural, Accurate Sales Conversations |
| Phase 8 | Knowledge Accuracy and RAG Upgrade |
| Phase 9 | Testing, Measurement and Production Certification |
| Appendix A | Required Development Standards |
| Appendix B | Sprint Assignment Sequence |
| Appendix C | Consolidated Definition of Done |
| Appendix D | Required Completion Report Format |

## 5. Priority Levels

| Priority | Meaning | Expected handling |
|---|---|---|
| Critical | Security, tenant isolation, call correctness or core data accuracy | Implement and test before dependent features |
| High | Major product, sales or operational value | Include in the assigned phase and release |
| Medium | Important usability, analytics or efficiency improvement | Implement after critical paths are stable |

---

## Phase 3 - Operational Dashboard and Remaining Phase 2 Work

Goal: finish the small remaining hardening items and make the production capabilities usable by operators from the React dashboard.

### P3-01 - Complete Shared Idempotency Adoption

**Priority:** Critical

**Objective:** Standardise Google Calendar creation and usage recording on the common IdempotencyRecord service.

**Requirements**
- Use deterministic keys for Calendar event creation and usage/billing events.
- Detect the same key with a different payload and return a conflict.
- Persist completed result references and controlled retry status.
- Retain existing unique constraints and row-lock protections as secondary safeguards.
- Expose all high-risk operations through one audit ledger.

**Acceptance criteria**
- Concurrent duplicate tasks create one Calendar event.
- Concurrent duplicate usage events create one usage record.
- All six protected operation types are visible in the idempotency audit trail.
- Automated concurrency and replay tests pass.

### P3-02 - Feature Flags and Emergency Controls Dashboard

**Priority:** High

**Objective:** Expose the already-built feature flag and emergency-control backend safely to authorised staff.

**Requirements**
- Manage global, environment, tenant, user and percentage-rollout flags.
- Include emergency stop, outbound calls, SMS, email, recordings, KB ingestion, provider dispatch and Calendar writes.
- Require confirmation and a written reason for high-impact changes.
- Show who changed a flag, when it changed and its current scope.
- Use clear red warning states for platform-wide stops.
- Audit every write and prevent tenant admins from changing platform-wide flags.

### P3-03 - Platform-Wide Number Suppression Dashboard

**Priority:** High

**Objective:** Allow authorised staff to manage the global suppression list without direct API or Django admin access.

**Requirements**
- Add, remove and search suppressed numbers through secure hashing.
- Store reason, creator and creation date.
- Prevent suppressed numbers from being called or messaged by any tenant.
- Require confirmation before removal.
- Audit every create and delete action.
- Never display raw stored numbers when only hashes are retained.

### P3-04 - System Health Dashboard

**Priority:** High

**Objective:** Create a safe operational view over existing health and metadata endpoints.

**Requirements**
- Display Django API, FastAPI relay, PostgreSQL, Redis, Celery worker, Celery Beat, object storage, telephony providers, OpenAI and Google Calendar status.
- Display build SHA, environment, deployment time and release version.
- Use Healthy, Degraded, Unavailable and Unknown states.
- Show safe messages only; never expose stack traces or secrets.
- Restrict detailed dependency information to staff.

### P3-05 - Dead-Letter Queue Dashboard

**Priority:** High

**Objective:** Make failed task visibility, replay and review available to authorised staff.

**Requirements**
- Create staff-only REST endpoints for listing, filtering, reviewing, replaying and discarding dead-letter records.
- Filter by tenant, task, date, status and error category.
- Show safe error details and replay results.
- Require typed confirmation for bulk replay or discard.
- Audit every replay, discard and review action.

### P3-06 - System, Activity and Call Logs Interface

**Priority:** High

**Objective:** Connect existing log endpoints to a searchable operations page.

**Requirements**
- Filter by tenant, lead, call, provider, correlation ID, error category, severity, user, webhook type and date range.
- Follow one call across Django, relay and Celery using correlation IDs.
- Show a call lifecycle timeline.
- Support safe CSV export.
- Preserve redaction of phones, emails, tokens and secrets.

### P3-07 - Recording Lifecycle Visibility

**Priority:** High

**Objective:** Show the real recording state instead of only a processing spinner or hidden player.

**Requirements**
- Display Pending, Stored, Verified, Failed, Expired and Deleted states.
- Show safe failure reasons and verification status.
- Allow authorised retry for failed recording ingestion.
- Show retention expiry and source provider.
- Allow authorised deletion with confirmation and audit logging.

### P3-08 - Real Object Storage Deployment

**Priority:** High

**Objective:** Move production recordings from local disk to a configured private object store.

**Requirements**
- Add django-storages and the selected provider SDK.
- Use separate development, staging and production storage settings.
- Use private buckets and signed download URLs.
- Configure retention and lifecycle deletion.
- Verify object integrity after upload.
- Add storage health checks and recovery documentation.

### P3-09 - Make Security Scans Release-Blocking

**Priority:** Critical

**Objective:** Convert report-only dependency and container scans into real release gates.

**Requirements**
- Block critical vulnerabilities.
- Block high vulnerabilities unless an approved, expiring exception exists.
- Return non-zero exit codes from required audit and container scan steps.
- Attach clear reports to failed workflow runs.
- Require all mandatory checks before production approval.

### P3-10 - Complete Live Staging Certification

**Priority:** Critical

**Objective:** Execute the existing certification plan against a real staging environment and record evidence.

**Requirements**
- Test Twilio, Telnyx, inbound, outbound, Realtime, interruption, voicemail, busy/no-answer retry and provider failure.
- Test booking, rescheduling, confirmations, DNC, recording verification, worker recovery, dead-letter replay, backup restore and rollback.
- Test tenant isolation and duplicate-safety under concurrency.
- Attach logs, screenshots, call IDs and timestamps.
- Record failures, fixes and final certification status.

---

## Phase 4 - Lead Intelligence, Memory and Custom AI Questions

Goal: create an evidence-backed lead intelligence layer that preserves relationship history, supports custom questions and supplies accurate context to every future call and appointment.

### P4-01 - Lead Fact Model

**Priority:** Critical

**Objective:** Store every important lead fact with evidence, confidence and history instead of relying only on mutable lead columns.

**Requirements**
- Create LeadFact with tenant, lead, fact key, raw value, normalised value, source, source call, evidence, transcript turn, confidence, confirmation status, first-seen time, last-confirmed time, current status and superseded reference.
- Support identity, needs, preferences, budget, location, timeline, financing, decision-maker, communication preferences, objection and follow-up facts.
- Separate unknown, not asked, refused and not applicable states.
- Never save an AI assumption as a confirmed fact.

```
LeadFact
- tenant / lead / fact_key
- fact_value / normalised_value
- source_type / source_call / evidence_text / evidence_turn_id
- confidence / explicitly_confirmed
- first_seen_at / last_confirmed_at / status / superseded_by
```

### P4-02 - Lead Memory Event Timeline

**Priority:** Critical

**Objective:** Maintain an append-only timeline of important relationship changes.

**Requirements**
- Support fact added, confirmed and corrected events.
- Support preference, objection, commitment, follow-up, appointment, contact correction, consent and relationship-stage events.
- Never silently overwrite important historical information.
- Allow timeline filtering by call, event type and date.

### P4-03 - Immutable First-Interaction Memory

**Priority:** High

**Objective:** Preserve the original relationship context even after later changes.

**Requirements**
- Store original source, form message, service interest, campaign and UTM values, urgency, location, budget, expectation, objection, consent and first contact result.
- Prevent later updates from deleting the original snapshot.
- Show the first-interaction summary in the lead profile and future call context when relevant.

### P4-04 - Latest-Interaction Memory

**Priority:** Critical

**Objective:** Maintain a concise operational snapshot of the most recent relationship state.

**Requirements**
- Store latest outcome, confirmed requirements, current objection, sentiment, appointment, promised follow-up, unresolved questions, contact preference and next best action.
- Give latest confirmed information higher prompt priority than older history.
- Update automatically after every call, message or appointment change.

### P4-05 - Memory Conflict Resolution

**Priority:** Critical

**Objective:** Detect corrections and disagreements instead of overwriting values silently.

**Requirements**
- Give explicit caller corrections priority.
- Preserve old values and evidence.
- Mark older values as superseded when confirmed.
- Create a confirmation task for low-confidence conflicts.
- Require read-back confirmation for email, phone, address, appointment time and other critical values.

### P4-06 - Lead Memory Retrieval Service

**Priority:** Critical

**Objective:** Retrieve only relevant memory for the current call objective.

**Requirements**
- Prioritise open commitments, latest confirmed facts, upcoming appointments, latest interaction, first interaction and relevant older objections.
- Avoid injecting the complete history into every prompt.
- Return citations to the source call, message or form record.
- Apply tenant, lead and permission scoping.

### P4-07 - Lead Information Update Tools

**Priority:** Critical

**Objective:** Allow the live agent to record confirmed information safely during the call.

**Requirements**
- Add update_lead_identity, record_lead_fact, confirm_lead_fact, correct_lead_fact, record_preference, record_objection, record_commitment, record_followup_request, set_next_best_action, request_human_followup and mark_do_not_contact.
- Require evidence and confirmation fields.
- Apply idempotency and tenant scoping to every tool call.
- Record old and new values and write audit events.

### P4-08 - Post-Call Structured Extraction

**Priority:** Critical

**Objective:** Extract structured relationship intelligence after every completed call.

**Requirements**
- Extract identity updates, verified facts, preferences, motivations, pain points, objections, commitments, unanswered questions, next action, relationship summary, opening analysis, closing analysis and evidence spans.
- Store confidence, speaker, transcript evidence, timestamp, confirmation and conflict status for every extracted item.
- Send low-confidence or conflicting items to a review queue.
- Run asynchronously and idempotently.

```json
{
  "identity_updates": [],
  "verified_facts": [],
  "preferences": [],
  "motivations": [],
  "pain_points": [],
  "objections": [],
  "lead_commitments": [],
  "business_commitments": [],
  "unanswered_questions": [],
  "next_best_action": {},
  "relationship_summary": "",
  "opening_analysis": {},
  "closing_analysis": {},
  "evidence_spans": []
}
```

### P4-09 - Custom AI Question Builder

**Priority:** Critical

**Objective:** Allow authorised users to define the questions the AI representative must ask during calls.

**Requirements**
- Create, edit, archive, enable, disable and reorder questions.
- Mark questions required or optional.
- Assign questions to campaigns, call types, services, appointment types, inbound calls or outbound calls.
- Support previewing the spoken wording and reviewing collected answers.
- Support short text, long text, yes/no, single choice, multiple choice, number, currency, date, time, date-time, phone, email, address, rating and custom structured answers.

```
AIQuestion
- tenant / title / question_text / spoken_variations / internal_key
- answer_type / answer_options / validation_rules
- is_required / is_active / display_order
- campaign / call_type / service_interest / appointment_type
- ask_on_inbound / ask_on_outbound / condition_rules
- created_by / created_at / updated_at
```

### P4-10 - Conditional Question Logic

**Priority:** Critical

**Objective:** Ask questions only when their business and conversation conditions are met.

**Requirements**
- Support equals, not equals, contains, not contains, empty, not empty, greater than, less than, before and after operators.
- Allow conditions based on another answer, lead status, call stage, campaign, service and appointment type.
- Skip questions whose answers are already confirmed.
- Ask for confirmation when existing answers are stale, incomplete or conflicting.
- Support nested all/any condition groups.

### P4-11 - Question Set and Call Template Management

**Priority:** High

**Objective:** Group questions into reusable, versioned call templates.

**Requirements**
- Create question sets for buyer, seller, rental, investor, mortgage, support, appointment confirmation, follow-up, re-engagement and custom workflows.
- Allow duplication, drag-and-drop ordering, activation, versioning and assignment to campaigns or agents.
- Allow one question to belong to multiple sets.
- Show usage count and version history.

### P4-12 - AI Question Execution During Calls

**Priority:** Critical

**Objective:** Integrate the selected question set into the fresh call plan and conversation-stage engine.

**Requirements**
- Ask one question at a time and weave questions naturally into the conversation.
- Skip already confirmed information.
- Rephrase when the caller does not understand.
- Ask follow-ups for incomplete answers.
- Validate structured values and confirm important information.
- Stop optional questioning when the lead is impatient or ready to book.
- Save refused, unknown, skipped and not-provided states accurately.
- Complete required questions before closing when reasonably possible.

### P4-13 - Real-Time Answer Collection

**Priority:** Critical

**Objective:** Save each answer during the call with a dedicated, idempotent tool.

**Requirements**
- Add record_question_answer with question ID, answer, normalised answer, evidence, confidence, confirmation and status.
- Store the question version and exact spoken question.
- Support Answered, Partially answered, Not asked, Skipped, Refused, Unknown, Needs confirmation and Conflicts with existing information.
- Never allow later question edits to change historical answer records.

```
CallQuestionAnswer
- tenant / call_log / lead / question / question_version
- question_text_snapshot / spoken_question
- raw_answer / normalised_answer / answer_status
- confidence / evidence_text / transcript_turn_id
- explicitly_confirmed / answered_at / created_at / updated_at
```

### P4-14 - Answer Validation and Confirmation

**Priority:** Critical

**Objective:** Validate answers according to their configured type and require confirmation for important information.

**Requirements**
- Validate and normalise email, phone, date, time, timezone, currency, number range and choice values.
- Require read-back confirmation for name corrections, email, phone, appointment date/time, address, budget used for qualification, consent and DNC requests.
- Prevent required questions from being marked complete with empty values.
- Record failed validation attempts and the final accepted answer.

### P4-15 - Question Answers in the Lead Dashboard

**Priority:** High

**Objective:** Show the latest confirmed answers and complete answer history on the lead profile.

**Requirements**
- Display question, latest answer, status, confidence, source call, date, confirmation, previous answers, evidence, edits, conflicts and related appointment.
- Filter by call and question set.
- Show unanswered required questions and conflicts.
- Allow authorised manual edits, confirmation, correction, internal notes and export.
- Let users choose which answers should be included in future call memory.

### P4-16 - Question Answers in Each Call Record

**Priority:** High

**Objective:** Show the plan and actual question execution for every call.

**Requirements**
- Display selected required and optional questions.
- Show questions skipped because the answer was already known.
- Display exact spoken question, answer, evidence, confidence, confirmation, timestamp and follow-up status.
- Show completion counts and conflicts.
- Include answers in call notes and post-call summary.

### P4-17 - Automatic Call Notes

**Priority:** Critical

**Objective:** Generate structured, evidence-aware notes for every call.

**Requirements**
- Include purpose, outcome, key lead information, questions, answers, corrections, objections, preferences, appointment, commitments, unresolved questions, follow-up and next action.
- Produce short dashboard summary, full structured note, human-readable CRM note and JSON output.
- Separate confirmed facts, unconfirmed information, AI interpretation and outstanding questions.

### P4-18 - Attach Collected Answers to Appointments

**Priority:** Critical

**Objective:** Carry relevant call information into every AI-booked appointment.

**Requirements**
- Link the lead, source call, question set, questions and answers, summary, service interest, purpose, requirements, budget, location, timeline, objections, requests and open questions.
- Include a preparation note for the human representative.
- Send relevant information to the internal appointment record, Google Calendar description, CRM, representative notification and integration webhooks.
- Do not include internal AI scores or private staff notes in customer-facing confirmations.

### P4-19 - Appointment Preparation Brief

**Priority:** High

**Objective:** Give the assigned human representative a complete briefing without requiring them to replay the call.

**Requirements**
- Include identity, original enquiry, first interaction, latest interaction, questions and answers, confirmed requirements, objections, motivation, budget, timeline, communication preference, commitments, open questions and recommended next step.
- Link the call record, transcript and recording when authorised.
- Generate or refresh the brief when appointment-relevant information changes.

### P4-20 - Required Question Completion Rules

**Priority:** High

**Objective:** Allow tenants to control booking behaviour when required questions remain unanswered.

**Requirements**
- Support allow booking with missing answers, require answers, allow authorised override, book and notify representative, schedule follow-up, or assign completion to a human.
- Never trap a caller in a long conversation to complete optional information.
- Show missing required answers clearly in the booking and preparation brief.

### P4-21 - Question Analytics Dashboard

**Priority:** High

**Objective:** Measure whether each question helps qualification and booking or creates friction.

**Requirements**
- Track selected count, asked count, answer rate, refusal rate, partial answer rate, confirmation rate, conflict rate, answer time, drop-off, booking rate, skips and confusion.
- Compare question versions and ordering.
- Recommend rewording, optional status, reordering, removal or conditional logic.
- Never change production questions automatically without approval.

---

## Phase 5 - Dynamic Prompt and Call-Plan System

Goal: replace stale scripts and a monolithic prompt with versioned components, provider-aware tools, fresh per-call strategy and explicit conversation stages.

### P5-01 - Versioned Prompt Components

**Priority:** Critical

**Objective:** Split the live prompt into independently versioned and testable components.

**Requirements**
- Create components for safety, compliance, identity, tenant sales policy, approved facts, call type, lead memory, current objective, conversation stage, objection playbook, tools, opening and closing.
- Store version, status, owner, created date, reason and approval status.
- Snapshot all component versions on each call.

### P5-02 - Provider-Specific Tool Prompting

**Priority:** Critical

**Objective:** Ensure the prompt mentions only tools that are actually registered and available for the active provider and mode.

**Requirements**
- Prevent Retell-specific names from appearing in OpenAI mode.
- Prevent instructions for transfer, DNC or end-call tools when those tools are unavailable.
- Generate the tool instruction block dynamically.
- Add tests that compare prompt tool references with the registered tool list.

### P5-03 - Fresh Call Plan for Every Call

**Priority:** Critical

**Objective:** Generate a new CallPlan from the latest memory, answers, campaign and call goal before every call.

**Requirements**
- Include objective, lead stage, opening, known facts, missing facts, questions not to repeat, questions to ask, likely objections, approved responses, relevant knowledge, next action and closing goal.
- Snapshot memory, prompt, question set and knowledge versions.
- Do not reuse an old lead script unchanged.

### P5-04 - Conversation Stage Engine

**Priority:** Critical

**Objective:** Control conversation progress with explicit stages and exit conditions.

**Requirements**
- Implement OPENING, IDENTITY_CONFIRMATION, PERMISSION, DISCOVERY, QUALIFICATION, VALUE_MATCH, OBJECTION, COMMITMENT, SCHEDULING, CLOSING and POST_CALL.
- Define objective, required fields, optional fields, allowed tools, maximum questions, exit conditions, recovery and prohibited actions for every stage.
- Persist stage transitions for QA and debugging.

### P5-05 - Opening Strategy Engine

**Priority:** High

**Objective:** Generate a relevant opening for new outbound, returning, scheduled callback, missed-call return, inbound, existing appointment, re-engagement, nurture and previous no-answer scenarios.

**Requirements**
- Confirm the correct person.
- Introduce the agent and business.
- Explain the exact relevant reason for the call.
- Reference real lead information only.
- Ask permission to continue.
- Keep the opening short and natural.

### P5-06 - Opening Performance Metrics

**Priority:** High

**Objective:** Measure whether opening variants improve engagement.

**Requirements**
- Track correct-person rate, permission rate, hang-up within 10/20/30 seconds, lead correction, first interruption, time to first meaningful response, opening sentiment and conversion.
- Segment by prompt version, model, voice and provider.

### P5-07 - Closing Checklist Engine

**Priority:** Critical

**Objective:** Prevent successful calls from ending without confirming the next step and critical information.

**Requirements**
- Verify need, collected information, agreed action, appointment date/time/timezone, correct contact details, business commitment, lead commitment, open questions and follow-up permission.
- Store checklist completion and reasons for any skipped item.
- Use a concise spoken recap before ending.

### P5-08 - Closing Performance Metrics

**Priority:** High

**Objective:** Measure clarity, accuracy and business impact of the closing.

**Requirements**
- Track clear next action, appointment confirmation accuracy, contact confirmation, follow-up permission, unresolved questions, premature hang-up, repetition and no-show rate by closing version.

---

## Phase 6 - Safe Self-Learning and Prompt Improvement

Goal: learn from every call while preventing prompt drift, customer-data leakage and untested production changes.

> **Mandatory learning policy**
>
> Lead memory and lead-specific strategy may update automatically after each call. Global production prompts must change only through proposals, evaluation, approval, controlled rollout and rollback.

### P6-01 - Expanded Call Quality Evaluation

**Priority:** Critical

**Objective:** Replace the basic score with a detailed, explainable scorecard.

**Requirements**
- Score opening, relevance, discovery, listening, memory, repetition, fact accuracy, knowledge grounding, objections, tool use, booking, compliance, naturalness, interruption handling, closing and outcome.
- Store per-category evidence and improvement suggestions.
- Make evaluation jobs idempotent and retry-safe.

### P6-02 - Grounded Hallucination Detection

**Priority:** Critical

**Objective:** Judge factual accuracy against the complete call package rather than the transcript alone.

**Requirements**
- Provide prompt snapshot, pre-call memory, approved knowledge, tool results, call plan, availability results, transcript and post-call memory updates to the evaluator.
- Identify the exact unsupported statement and its transcript location.
- Separate factual hallucination from policy violation, misunderstanding and low-confidence transcription.

### P6-03 - Lead-Specific Learning After Every Call

**Priority:** High

**Objective:** Generate a private next-interaction strategy for the same lead.

**Requirements**
- Record what worked, what caused friction, what the lead values, questions not to repeat, likely next objection, best next opening, best offer, contact time and recommended next action.
- Keep this strategy tenant- and lead-specific.
- Version it and cite supporting calls.

### P6-04 - Prompt Proposal System

**Priority:** Critical

**Objective:** Create reviewable prompt changes instead of rewriting production automatically.

**Requirements**
- Create PromptProposal with tenant, skill area, base version, proposed patch, reason, supporting calls, expected improvement, offline score, canary score, status, reviewer and promotion time.
- Support opening, discovery, objection, booking, closing, knowledge, compliance and interruption skill areas.
- Prevent customer-specific content from entering global proposals.

### P6-05 - Learning Signal Clustering

**Priority:** High

**Objective:** Group repeated performance patterns before creating global proposals.

**Requirements**
- Cluster signals such as long introductions, early budget questions, repeated questions, weak objections, confusing confirmations and excessive slot lists.
- Require minimum evidence thresholds.
- Show supporting call examples and distribution across tenants, campaigns and lead types.

### P6-06 - Offline Prompt Evaluation

**Priority:** Critical

**Objective:** Compare proposed prompts against historical and synthetic scenarios before activation.

**Requirements**
- Replay representative transcripts and simulations.
- Compare old and new quality scores, tool calls, facts, compliance, opening, closing, length and cost.
- Run regression checks across all supported call types.
- Reject proposals that leak customer data or reduce critical metrics.

### P6-07 - Canary Testing and Automatic Rollback

**Priority:** Critical

**Objective:** Release approved prompts to controlled traffic and roll back when guardrails fail.

**Requirements**
- Use sticky assignment per lead.
- Maintain control and treatment groups.
- Enforce minimum sample sizes and statistical/operational thresholds.
- Compare conversion, errors, hallucination, DNC, duration and booking accuracy.
- Automatically stop or roll back unsafe variants.

### P6-08 - Prompt Management Dashboard

**Priority:** High

**Objective:** Provide a complete UI for prompt versions, experiments and proposals.

**Requirements**
- Show active versions, weights, call count, conversion, quality, hallucination, objection, opening and closing metrics.
- Allow approve, reject, activate, pause and rollback actions.
- Display version diff and supporting evidence.
- Audit every production prompt change.

---

## Phase 7 - Natural, Accurate Sales Conversations

Goal: improve voice reliability, interruption behaviour, question selection, objection handling and next-action decisions.

### P7-01 - Realtime Voice Configuration

**Priority:** Critical

**Objective:** Make voice behaviour configurable per tenant or AI representative.

**Requirements**
- Configure model, voice, language, speech speed, interruption sensitivity, silence duration, VAD mode, maximum response length, maximum call duration, background-noise handling and fallback mode.
- Remove hardcoded preview model and voice defaults from production behaviour.
- Snapshot the configuration on every call.

### P7-02 - Full Realtime Interruption Handling

**Priority:** Critical

**Objective:** Keep the model conversation state aligned with what the caller actually heard.

**Requirements**
- Clear carrier playback, cancel the active model response, track played audio, truncate unheard assistant content and rebuild the transcript accurately.
- Prevent duplicate audio after cancellation.
- Test low, normal and aggressive interruption settings.

### P7-03 - Carrier Adapter Layer

**Priority:** Critical

**Objective:** Separate provider-specific media protocols from the Realtime session engine.

**Requirements**
- Create base, Twilio, Telnyx and Retell adapters.
- Normalise audio, start, media, mark, interruption, stop and error events.
- Keep provider TwiML/TeXML and codec rules inside adapters.
- Add protocol replay tests for each provider.

### P7-04 - Smart Question Selection

**Priority:** Critical

**Objective:** Choose the next question based on stage, known facts, required gaps, patience, sentiment, duration and readiness.

**Requirements**
- Ask one question at a time.
- Never repeat confirmed answers unnecessarily.
- Stop qualification when the lead is ready to book.
- Prioritise questions that change the next best action.
- Reduce or skip optional questions when the lead shows impatience.

### P7-05 - Objection Intelligence

**Priority:** High

**Objective:** Create an approved, measurable objection-handling library.

**Requirements**
- Store objection type, example phrases, acknowledgement, clarifying question, approved response, prohibited claims, next action, success rate, tenant, industry and stage.
- Capture objection evidence during calls.
- Require approval before promoting new global responses.

### P7-06 - Next Best Action Engine

**Priority:** High

**Objective:** Recommend the best operational action after each interaction.

**Requirements**
- Use lead stage, intent, engagement, urgency, past outcomes, objection, appointment, channel preference, time since contact and tenant rules.
- Support call now, callback, send information, ask one missing question, book, transfer, nurture, pause and stop-contact outcomes.
- Store the reason and confidence for every recommendation.

---

## Phase 8 - Knowledge Accuracy and RAG Upgrade

Goal: make factual responses traceable, approved, current and scalable beyond a small in-memory similarity search.

### P8-01 - Knowledge Approval Workflow

**Priority:** Critical

**Objective:** Separate crawled or uploaded content from approved production facts.

**Requirements**
- Support Draft, Approved, Rejected and Expired states.
- Store source URL, title, approver, dates, tenant, region, service, fact category and version.
- Treat newly crawled website content as draft until approved.
- Audit approvals and changes.

### P8-02 - Hybrid Knowledge Retrieval

**Priority:** High

**Objective:** Combine lexical, vector and metadata retrieval with reranking.

**Requirements**
- Use keyword search, vector similarity, metadata filters, source priority, freshness and approval state.
- Rerank retrieved results before prompt injection.
- Return internal citations for every factual answer.
- Measure retrieval quality and latency.

### P8-03 - Knowledge Conflict Detection

**Priority:** Critical

**Objective:** Detect contradictory business facts before the agent uses them.

**Requirements**
- Identify conflicting hours, contact details, service areas, offers, pricing and policies.
- Block automatic publication of unresolved conflicts.
- Create a review queue and record the selected authoritative value.

### P8-04 - Knowledge Freshness Monitoring

**Priority:** High

**Objective:** Detect changed, removed, expired or stale knowledge sources.

**Requirements**
- Schedule checks for website changes, broken URLs, source removal and review age.
- Notify the tenant before replacing approved facts.
- Show diffs between approved and newly crawled content.

---

## Phase 9 - Testing, Measurement and Production Certification

Goal: prove tenant safety, call correctness, business performance and release readiness through repeatable automated and live tests.

### P9-01 - Tenant Isolation Test Suite

**Priority:** Critical

**Objective:** Test isolation across every data and tool path.

**Requirements**
- Cover leads, memory, questions, answers, appointments, prompts, knowledge, recordings, calls, webhooks and tools.
- Test missing tenant context, forged IDs and cross-tenant phone matches.
- Fail closed and log security events.

### P9-02 - Sales Conversation Evaluation Dataset

**Priority:** Critical

**Objective:** Create a representative scenario library for prompt, model and release evaluation.

**Requirements**
- Include new buyer/seller, returning caller, wrong person, busy, angry, interruptions, accent, noise, email spelling, corrections, appointment changes, DNC, transfer, legal question, unavailable time, objections, provider failure and tool failure.
- Define expected facts, tool calls, prohibited statements, stage progression and outcome for each scenario.
- Include custom-question execution and answer validation scenarios.

### P9-03 - End-to-End Automated Call Tests

**Priority:** Critical

**Objective:** Run synthetic tests across providers, modes and core workflows.

**Requirements**
- Test Twilio and Telnyx text and Realtime modes.
- Test inbound, outbound, booking, rescheduling, DNC, transfer, voicemail, interruption, recording and post-call extraction.
- Test custom questions, answer capture, call notes and appointment brief generation.
- Run scheduled canary calls and alert on failures.

### P9-04 - Sales Performance Dashboard

**Priority:** High

**Objective:** Measure call quality and business outcomes in one dashboard.

**Requirements**
- Show contact, meaningful conversation, appointment, transfer, callback, DNC and no-answer rates.
- Show duration, opening success, closing success, information completeness, memory corrections, objection success, prompt performance, provider performance and model performance.
- Show cost per qualified lead and cost per appointment.
- Allow filtering by tenant, campaign, question set, prompt, model, provider and date.

---

## Appendix A - Required Development Standards

- Database migration and rollback notes where data models change.
- Backend implementation and API contract.
- Frontend implementation for all user-facing tasks.
- Tenant scoping and permission checks.
- Audit logging for sensitive writes.
- Idempotency and replay safety for side effects.
- Structured errors with correlation IDs.
- Unit tests, integration tests and concurrency tests.
- Security and privacy review.
- Operational documentation and runbook updates.
- Screenshots or recorded evidence for user-facing work.
- Exact completion commit SHA.

### Engineering constraints

- Do not store raw secrets in logs, UI responses or audit messages.
- Do not create tenant-null lead or memory records in production paths.
- Do not allow one caller or one failed call to rewrite the global prompt.
- Do not mutate historical question, prompt, call-plan or memory snapshots.
- Do not send private internal notes or quality scores in customer-facing booking confirmations.
- Do not mark inferred information as explicitly confirmed.

## Appendix B - Recommended Sprint Assignment Sequence

### Sprint 1 - Operations and certification

- P3-01 to P3-10
- Close idempotency standardisation
- Build operator UI
- Make scans blocking
- Complete live staging evidence

### Sprint 2 - Lead intelligence foundation

- P4-01 to P4-08
- Lead facts and memory events
- First/latest interaction memory
- Conflict handling
- Lead update tools
- Structured extraction

### Sprint 3 - Custom questions and appointment intelligence

- P4-09 to P4-21
- Question builder and sets
- Conditional execution
- Real-time answers
- Dashboard views
- Call notes
- Appointment preparation brief

### Sprint 4 - Dynamic call strategy

- P5-01 to P5-08
- Prompt components
- Provider-aware tools
- Fresh call plans
- Conversation stages
- Opening and closing engines

### Sprint 5 - Safe learning

- P6-01 to P6-08
- Expanded QA
- Grounded hallucination detection
- Lead-specific learning
- Prompt proposals
- Evaluation and canary rollout

### Sprint 6 - Voice and sales intelligence

- P7-01 to P7-06
- Realtime upgrades
- Carrier adapters
- Interruption handling
- Smart questions
- Objection intelligence
- Next best action

### Sprint 7 - Knowledge and production measurement

- P8-01 to P9-04
- Knowledge approval and hybrid retrieval
- Conflict/freshness monitoring
- Evaluation dataset
- End-to-end tests
- Sales dashboard

> **Recommended immediate assignment**
>
> Assign Sprint 1 and Sprint 2 first. After the data and memory foundation is accepted, continue with Sprint 3 so custom questions, collected answers and booking briefs are built on stable evidence-backed lead records.

## Appendix C - Consolidated Definition of Done

- All critical production controls can be operated from authorised dashboard pages.
- All six high-risk operations use a consistent, auditable duplicate-safety strategy.
- Release security scans block unsafe production deployments.
- Real staging certification has completed evidence.
- Every lead fact can be traced to evidence, source and confidence.
- First interaction and latest interaction are preserved separately.
- Corrections never silently destroy historical information.
- Users can create, order, version and condition custom AI questions.
- The AI asks the correct questions naturally and avoids repeating confirmed answers.
- Answers are validated, evidence-backed and visible on the lead and call dashboards.
- Call notes include questions, answers, objections, commitments and unresolved items.
- AI-booked appointments include relevant collected information and a human preparation brief.
- A fresh CallPlan is generated before every call.
- The prompt contains only tools available for the current provider and mode.
- Openings are tailored to call type and measured.
- Closings verify contact details, appointment details, commitments and next steps.
- Post-call learning updates lead memory and lead-specific strategy automatically.
- Global prompt changes require proposal, evaluation, approval, canary testing and rollback protection.
- Realtime interruption handling keeps model state aligned with audio actually heard.
- Knowledge used in calls is approved, current, conflict-checked and traceable.
- Tenant isolation, synthetic calls and end-to-end tests pass.
- Sales outcomes, quality, prompt, question, model and provider performance are measurable.
- Every completed phase includes code, tests, documentation, evidence and exact commit SHA.

## Appendix D - Required Completion Report Format

1. Executive summary and phase verdict
2. Tasks completed and tasks deferred
3. Files created
4. Files modified
5. Database migrations
6. API endpoints and schemas
7. Frontend pages and components
8. Permissions, tenant scoping and audit controls
9. Tests added
10. Test commands and results
11. Screenshots and operational evidence
12. Known limitations and risks
13. Deployment and rollback steps
14. Documentation and runbooks updated
15. Exact commit SHA and branch
16. Independent verification checklist

> **Acceptance process**
>
> No phase should be marked complete from narrative alone. The completion report must be checked against the actual source code, migrations, frontend, automated tests and live evidence where the task requires an external provider or staging environment.

## Source Basis

This roadmap combines: (1) the Phase 2 Independent Verification Report dated 25 July 2026 for branch merge/phase1b-final at commit c75e491; (2) the prior full audit and roadmap discussion covering production hardening, lead memory, prompt architecture, safe self-learning, opening and closing optimisation; and (3) the additional requirement that dashboard users can define questions for the AI representative, collect structured answers during calls, display them in call and lead views, and attach relevant information to bookings.
