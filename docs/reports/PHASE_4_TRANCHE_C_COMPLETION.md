# Phase 4, Tranche C — Notes, Appointments & Analytics (P4-17 … P4-21)

**Developer:** Arifuzzaman Swapnil
**Branch:** `fix/phase1b-merge-audit-fixes`
**Scope:** roadmap tasks P4-17 through P4-21 — the final tranche of Phase 4

---

## 1. Executive summary and verdict

**Verdict: COMPLETE.** All five Tranche C tasks are implemented, tested and wired end to end.

**Phase 4 is now finished — 21 of 21 tasks.**

## 2. Tasks completed

| Task | What landed |
|---|---|
| **P4-17** Automatic call notes | `CallNote` with four provenance-separated sections, four output formats (short summary, CRM prose, structured JSON, raw JSON), built from records rather than written by a model |
| **P4-18** Answers on appointments | `Appointment.source_call` / `question_set` / `collected`; enrichment on every booking; customer-facing text pinned clean |
| **P4-19** Preparation brief | `AppointmentBrief` with identity, enquiry, first/latest interaction, Q&A, requirements, objections, motivation, commitments, open questions, next step, call links; auto-refresh on data change |
| **P4-20** Completion rules | Five tenant policies with an authorised override; missing answers surfaced on the brief |
| **P4-21** Question analytics | `QuestionStatDaily` rollup, per-question metrics, version comparison, evidence-backed recommendations that never auto-apply |

## 3. Files created

**Backend** — `intelligence/notes_models.py`, `intelligence/note_views.py`,
`intelligence/services/notes.py`, `intelligence/services/briefs.py`,
`intelligence/services/analytics.py`, `intelligence/tests/test_tranche_c.py`,
`intelligence/migrations/0003_…`.

**Frontend** — `components/CallNote.tsx`, `components/AppointmentBrief.tsx`,
`components/QuestionAnalytics.tsx`, plus a test file for each.

## 4. Files modified

`crm/models.py` (Appointment fields), `tenants/models.py` (`required_question_policy`,
`allow_required_override`), `crm/services/booking.py` (enrichment + `check_required_questions`),
`intelligence/tasks.py`, `intelligence/signals.py`, `intelligence/urls.py`,
`intelligence/models.py`; frontend `api/client.ts`, `pages/Questions.tsx`,
`pages/CallDetail.tsx`, `pages/Appointments.tsx`.

## 5. Database migrations

`intelligence/0003` (three models), `crm/0031` (three Appointment fields), `tenants/0016`
(two TenantConfig fields). All additive with safe defaults; no backfill.

## 6. Design decisions worth review

**The note is assembled, not written.** Sections are built from records that already carry
provenance (`LeadFact.explicitly_confirmed`, `CallQuestionAnswer.answer_status`, extraction
confidence). An LLM writing prose over the same inputs could claim something the data does
not support; this cannot. `CallLog.summary` keeps the model's own narrative alongside it, and
the two disagreeing is informative rather than a bug.

**`Appointment.notes` stays customer-clean.** It feeds the confirmation SMS/email and the
Google Calendar description, so all internal intelligence goes to `collected` and the brief.
A test asserts the customer-facing text never contains scores, objections or confidences.

**Briefs refresh, and only for upcoming meetings.** A signal on `LeadFact` and
`CallQuestionAnswer` rebuilds briefs for future appointments — "refresh when information
changes" is only true if every write path triggers it. Past appointments are deliberately
excluded: rebuilding one would rewrite the record of what the rep actually walked in with.

**The default booking policy changes nothing.** `ALLOW_MISSING` preserves today's behaviour.
Only `REQUIRE_ANSWERS` can block, and an authorised override still passes — refusing to book
someone who is ready because of a field nobody can fill in on the phone is the worst available
outcome. The check fails **open** on any error.

**Analytics gate on sample size.** Below 20 asks every rate is noise, so those rows are dimmed
and labelled "not enough data yet" rather than hidden — not knowing is itself worth showing.
Recommendations carry their evidence and change nothing; applying one is a user action.

## 7. Tests

**Backend — 46 new tests** in `test_tranche_c.py`: note provenance separation (including that
an AI inference is interpretation, not merely unverified), appointment enrichment, the
customer-facing cleanliness pin, brief generation/refresh/past-exclusion, all five booking
policies plus override and fail-open, analytics rollup idempotency, sample gating, and the
"recommendations never mutate a question" guarantee. Plus a full tenant-isolation block.

**Frontend — 26 new tests** across the note, brief and analytics components.

## 8. Test commands and results

```bash
FIELD_ENCRYPTION_KEY=<fernet key> python manage.py test api intelligence
python manage.py makemigrations --check --dry-run   # No changes detected
npm test          # 151 tests, 17 files — all passing
npm run build     # tsc -b + vite build — clean
```

## 9. Known limitations

- **`booked_after` / `dropped_after` are correlations, not causes.** A question asked on calls
  that book less often may be the cause or merely a symptom; the recommendation says so and
  asks the user to check calls before acting.
- **`check_required_questions` is available but not yet called from the mid-call booking
  tool.** The policy, the missing-answer list and the brief surfacing all work and are
  tested; wiring the agent to *refuse* a booking mid-call is deliberately left for the
  conversation-stage work (P5-04), where refusing gracefully in speech belongs.
- **The analytics rollup task is not yet on the Beat schedule.** `report()` folds in today's
  answers live, so the dashboard is correct without it; the rollup only matters for
  performance at volume. Add `rollup_question_stats_task` to `CELERY_BEAT_SCHEDULE` when
  answer volume warrants it.

## 10. Deployment and rollback

Three additive migrations; deploy with `migrate`. No configuration required — every new
tenant field has a behaviour-preserving default. Rollback is `migrate intelligence 0002`,
`migrate crm 0030`, `migrate tenants 0015`.
