# Phase 4, Tranche B — Custom AI Questions (P4-09 … P4-16)

**Developer:** Arifuzzaman Swapnil
**Branch:** `fix/phase1b-merge-audit-fixes`
**Scope:** roadmap tasks P4-09 through P4-16

---

## 1. Executive summary and verdict

**Verdict: COMPLETE.** All eight Tranche B tasks are implemented, tested and wired end to
end — from the builder UI, through selection and validation, into the live call, onto the
lead profile and the call record.

A tenant can now define the questions their AI representative must ask, group them into
versioned sets targeted at particular campaigns/services/directions, have the agent weave
them into calls one at a time, and see every answer with the evidence behind it.

Phase 4 overall now stands at **16 of 21 tasks**. Tranche C (P4-17 … P4-21 — call notes,
appointment briefs, question analytics) is untouched.

## 2. Tasks completed

| Task | What landed |
|---|---|
| **P4-09** Question builder | `AIQuestion` with all 15 answer types, required/active/archive, ordering, campaign/call-type/service/appointment-type/direction assignment, spoken variations, live spoken preview |
| **P4-10** Conditional logic | All 10 operators, 7 sources, nested all/any groups, authoring-time validation, plain-English summaries |
| **P4-11** Sets & templates | `QuestionSet` + `QuestionSetItem`, 10 workflow kinds, duplication, ordering, activation with versioning, many-to-many membership, usage count, version history |
| **P4-12** Execution during calls | Plan built per call, one question at a time, skip-already-known, rephrase via variations, impatience stops optional questions |
| **P4-13** Real-time answer capture | `record_question_answer` tool + `CallQuestionAnswer`, all 8 statuses, version/wording snapshots, idempotent |
| **P4-14** Validation & confirmation | Type-driven validation for all 15 types, read-back required for 7 critical types, empty-required blocked, failed attempts recorded |
| **P4-15** Answers on the lead | Answers panel with status, confidence, source call, evidence, history, conflicts, manual edit/confirm/correct/note, memory-inclusion toggle |
| **P4-16** Answers on the call | Plan-vs-actual, skip reasons, exact spoken wording, completion counts, rejected-attempt counts |

## 3. Files created

**Backend** — `backend/intelligence/`: `questions.py` (models), `question_serializers.py`,
`question_views.py`, `services/validation.py`, `services/conditions.py`,
`services/selection.py`, `services/answers.py`, `migrations/0002_…`,
`tests/test_questions.py`, `tests/test_answers.py`, `tests/test_question_api.py`.

**Frontend** — `src/pages/Questions.tsx`, `src/components/QuestionEditor.tsx`,
`src/components/LeadAnswers.tsx`, plus `Questions.test.tsx` and `LeadAnswers.test.tsx`.

## 4. Files modified

`backend/voice/tools.py` (the `record_question_answer` tool + schema + profile),
`backend/voice/agent.py` (`_question_plan_context` prompt block),
`backend/voice/script.py` (`question_plan_for`, plan attached on every dial),
`backend/voice/state.py` (`asked_question_keys`), `backend/intelligence/models.py`
(re-export), `backend/intelligence/urls.py`; frontend `api/client.ts`, `App.tsx`,
`Sidebar.tsx`, `LeadDetail.tsx`, `CallDetail.tsx`.

## 5. Database migrations

`intelligence/0002` — six models, three unique constraints, two indexes. Additive only; no
backfill and no changes to existing tables, so rollback is `migrate intelligence 0001`.

## 6. Design decisions worth review

**Answers snapshot what was asked.** `CallQuestionAnswer` stores `question_version`,
`question_text_snapshot` and the literal `spoken_question`. Rewording a question later cannot
rewrite history — the lead profile flags when an answer predates the current wording and
shows both. This is P4-13's headline requirement and it drove the whole model.

**Deleting a question is impossible by design.** The FK is `PROTECT` and the delete endpoint
archives instead. A hard delete would make every historical call record unreadable.

**A confirmed answer becomes a `LeadFact`.** Without that promotion the same question gets
asked on every future call — the loop that P4-12's "skip already confirmed information"
depends on. Unconfirmed answers deliberately do *not* promote.

**Validation failures are conversational turns.** Every rejection returns a sentence the
agent says aloud ("I want to get that exactly right — could you spell the email out?"), not
an error code. After three failures the tool tells the agent to stop and move on (P4-20's
"never trap a caller", landing early because the attempt cap lives here).

**Conditions fail OPEN.** An unknown operator, malformed rule or missing context evaluates to
*ask the question*, logged. A typo in a condition must never silently stop a required question
being asked. Authoring-time validation catches the mistakes properly, where they can be fixed.

**The condition builder is one level deep.** The engine supports arbitrary nesting; the UI
edits a flat all/any list because two levels of boolean logic in a modal is where usability
collapses. Deeper trees authored via the API round-trip untouched.

**Two roadmap tool names were not added** (carried over from Tranche A):
`request_human_followup` and `mark_do_not_contact` already exist as `create_human_followup`
and `mark_dnc`. A second name for an identical action makes the model choose inconsistently.

## 7. Tests

**Backend — 132 new tests** across three modules:
- `test_questions.py` (57): every operator, nested groups, fail-open safety, all 15 answer
  types, non-answer classification, plan building, skip reasons, set selection, impatience.
- `test_answers.py` (34): recording, validation failures, refusal/unknown, fact promotion,
  **snapshot immutability under question edits**, the live tool through `run_tool`, prompt
  injection, idempotent replay.
- `test_question_api.py` (44): CRUD, versioning, preview, sets, membership atomicity,
  answers, and a full tenant-isolation block (forged ids → 404 on every endpoint).

**Frontend — 35 new tests** covering the builder, condition editor, live preview, set
management, answers panel and call-record block.

## 8. Test commands and results

```bash
# backend
FIELD_ENCRYPTION_KEY=<fernet key> python manage.py test api intelligence
python manage.py makemigrations --check --dry-run   # No changes detected

# frontend
npm test        # 125 tests, 14 files — all passing
npm run build   # tsc -b + vite build — clean
```

## 9. Known limitations

- **Fully spelled-out amounts are not parsed.** "five hundred thousand" is rejected and the
  agent asks again; "about 500k" and "around $750,000" parse. Speech-to-text emits digits in
  practice, and a partial English number parser would mis-read "two hundred and fifty
  thousand" — recording a wrong budget is worse than one extra turn. Pinned by a test.
- **Spoken phone digits.** "two one two five five five…" is rejected in favour of asking the
  caller to read the number back; digit-string input normalises correctly.
- **Plan cap of 12 questions per call**, required-first. Truncation is logged, and dropped
  questions appear in the call record's skip list with reason `plan_limit`.
- **`P4-11` drag-and-drop** is implemented as keyboard-accessible ▲/▼ controls rather than
  pointer dragging — no new dependency, and it works for keyboard and screen-reader users.

## 10. Deployment and rollback

Additive migration; deploy with `migrate`. No configuration changes. Tenants with no question
set are entirely unaffected — `question_plan_for` returns `{}` and calls run exactly as
before, which is also the rollback posture: deactivate the sets and the feature goes quiet
without a code change.
