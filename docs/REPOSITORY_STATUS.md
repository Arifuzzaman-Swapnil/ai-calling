# Repository Status (Phase 1H)

- **As of:** 2026-07-19. Statements about branch tips are snapshots of that date — when
  in doubt, `git` wins (see
  [repository/BRANCH_TOPOLOGY.md](repository/BRANCH_TOPOLOGY.md), live-verified the
  same day).
- **Authoritative branch:** `integrate/phase1b-merge` @ `cdd134b`
  (`cdd134bad48f3edcb874ced451e3e6f7f49c54b3`), hosted on
  `new_origin` = `github.com/fbnayem/at_ai_calling`. Decision + policy:
  [adr/ADR-001-authoritative-branch.md](adr/ADR-001-authoritative-branch.md).
  `main` (on `origin` = `github.com/Arifuzzaman-Swapnil/ai-calling`) is updated only
  after Phase 1J certification.

## Topology in one paragraph

The project diverged on 2026-07-09 at `3545168` into swapnil's trunk (16 commits →
`swapnil/v1.2` line head `81327dc`) and the fbnayem fork (27 commits → tip `ac73cd0`).
Swapnil reconciled the fork into his trunk at `f9e95bd` (v1.2 wins overlaps; fork
uniques parked in-tree), then added the live-audit **security bugfix `fe015b3`** and the
CI/coverage commit `511ce49` (= `origin/merge/phase1b` tip). Our integration line starts
from the fork tip: `4c8d2c5` (remove the speech-to-speech Settings option) → merge
`23bd30d` (adopts `origin/merge/phase1b`) → ports `7440035` (Google-Calendar-aware
scheduling) and `fc72893` (wired offline eval harness) → then **Waves 1-4 + a recording
rewrite** land the fork's previously-deferred features onto the trunk (prompt/eval
governance models `AgentPrompt`/`EvalRun`/`EvalResult`, the CallAnalysis reconciliation,
per-tenant Telnyx creds, `SystemLog` capture, the silence watchdog, native Telnyx
recordings) up to the current tip `cdd134b`, containing everything from both histories.

| Ref | SHA | Meaning |
|---|---|---|
| `integrate/phase1b-merge` (local + `new_origin`) | `cdd134b` | **Authoritative** — all Phase 1 work lands here (was `fc72893` before Waves 1-4) |
| `origin/main` | `874e637` | Phase 0 only; promotion target after 1J |
| `origin/merge/phase1b` | `511ce49` | swapnil's reconciliation branch tip (contains `fe015b3`); fully merged into ours at `23bd30d` |
| `swapnil/v1.2` line head | `81327dc` | what the reconciliation actually merged (published branch ref lags at `ae34001` — see the topology doc's caveat) |
| `feat/voice-agent-phase1b-complete` | `ac73cd0` | fork tip; recovery source for parked/removed files |
| Security bugfix anchor | `fe015b3` | fn_* auth, TeXML injection, unguarded `int()` — regression-blocking ([SECURITY_REGRESSION_NOTES.md](SECURITY_REGRESSION_NOTES.md)) |

All other `feat/*`/`fix/*` branches are frozen historical fork branches (read-only per
ADR-001). Full graph, full SHAs, ancestry proofs:
[repository/BRANCH_TOPOLOGY.md](repository/BRANCH_TOPOLOGY.md); what the merge
adopted/parked/removed:
[repository/MERGE_RECONCILIATION_STATUS.md](repository/MERGE_RECONCILIATION_STATUS.md).

## Working-state snapshot (at `cdd134b`, 2026-07-19)

- `manage.py check`: clean. `makemigrations --check`: clean. Migration leaves:
  `crm/0019`, `tenants/0009` ([MIGRATION_GRAPH.md](MIGRATION_GRAPH.md)).
- Tests: green on the pinned CI interpreter (Python 3.12). A single known failure under
  Python **3.14** is a Django template `Context.__copy__` *environment* issue, not a code
  defect (the suite is clean on 3.12/3.13). Do not treat any hardcoded totals as living
  facts — they drift with every wave: **the latest CI run is the source of truth for test
  and coverage counts.**
- CI (`.github/workflows/ci.yml`): Postgres 16 service; system checks; migration
  consistency; fresh migrate; whole-project test discovery (no app-label denylist) with
  `--shuffle`; coverage over `api,crm,tenants,voice` with a **68% gate** (measured
  against `backend/.coveragerc`, which omits parked fork code); frontend typecheck +
  production build.
  - Known gap: the workflow's push triggers cover `main`, `swapnil/**`, `merge/**` —
    **not** `integrate/**`; pushes to the authoritative branch only get CI via a PR.
    (Owned by workstream 1F.)
- Hygiene: `.gitignore` covers `.coverage`, `db.sqlite3`, `.env` (with
  `!.env.example`); `backend/.env.example` exists.
- Subsystem truth (WORKING / PARTIALLY IMPLEMENTED / PARKED / PLANNED / DEPRECATED):
  [ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md).

## Phase 1 (Repository Stabilization) — where it stands

Phase 1 turns this merge result into one trustworthy baseline: no new product features,
all existing behavior + the `fe015b3` security fix preserved. Already-verified-done
before the workstreams started: Postgres CI + whole-project discovery + shuffle +
coverage gate (`511ce49`); the security bugfix and its regression tests (`fe015b3`);
`.gitignore`/`.env.example` hygiene; the two ports (`7440035`, `fc72893`).

Documentation produced by Phase 1 so far:

| Workstream | Deliverables |
|---|---|
| 1A branch truth | [adr/ADR-001-authoritative-branch.md](adr/ADR-001-authoritative-branch.md), [repository/BRANCH_TOPOLOGY.md](repository/BRANCH_TOPOLOGY.md), [repository/MERGE_RECONCILIATION_STATUS.md](repository/MERGE_RECONCILIATION_STATUS.md) |
| 1B parked classification | [repository/PARKED_MODULE_INVENTORY.md](repository/PARKED_MODULE_INVENTORY.md) + [.yaml](repository/PARKED_MODULE_INVENTORY.yaml) |
| 1C import/runtime boundary | [ROUTE_INVENTORY.md](ROUTE_INVENTORY.md), [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md), import-smoke tests, controlled `migrate_prompts` message |
| 1D migrations | [MIGRATION_GRAPH.md](MIGRATION_GRAPH.md), read-only `manage.py audit_tenant_integrity` |
| 1E–1G tests/hardening | `tenants/test_views.py` → `sandbox_views.py` rename, regression-gap tests, `fn_appointment_booking` idempotency, fail-closed tenant resolution, TwiML parity test |
| 1H docs (this set) | [ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md), this file, [SECURITY_REGRESSION_NOTES.md](SECURITY_REGRESSION_NOTES.md), [PARKED_MODULES.md](PARKED_MODULES.md), README/legacy-doc drift repair |
| 1J certification | `docs/reports/PHASE_1_STABILIZATION_COMPLETION_REPORT.md` (final gate; then `main` is updated) |

## Landed since the Phase 1 baseline (Waves 1-4 + recording rewrite)

What earlier drafts filed under "Phase 2 — Agent Governance" and "Later" has since merged
(verify against [ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md) and the migration graph):

- `AgentPrompt`/`EvalRun`/`EvalResult`/`MessageTemplate` models (`crm/0017`); the two
  CallAnalysis designs **reconciled** into the one model (`crm/0018`,
  [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md));
  `prompt_views` routed with live A/B attribution (`CallLog.prompt` + `prompt_report`),
  `--prompt-id/--prompt-name` eval pinning, and `EvalRun`/`EvalResult` persistence.
- Fork differentiators now in-tree and wired: native Telnyx call recording, AI call-QA
  scoring + low-score/hallucination alerting, per-tenant Telnyx creds, `SystemLog` capture,
  the name-on-reaction scrubber, and the turn-taking/silence watchdog; the
  log/dashboard/billing/team/onboarding views are routed.

## Still deferred (deliberate, with owners in later phases)

- **Phase 3 — Realtime:** adopt (or consciously drop) the parked `voice/realtime.py`.
- **Later:** the still-parked `tenants/campaign_views.py` (needs `Campaign`/`CampaignStep`/
  `LeadEnrollment` models, which don't exist on this tree); the fork frontend pages
  (`Prompts.tsx`, LeadsBin, LiveCalls, Logs — recoverable at `ac73cd0`); the S3 media
  backend (live-unverified against a real bucket); deployment artifacts; tenant-FK
  non-nullability.

## Verify it yourself

```bash
git status                                   # clean tree expected
git rev-parse integrate/phase1b-merge        # cdd134bad48f3edcb874ced451e3e6f7f49c54b3 (as of this doc)
cd backend
venv/Scripts/python.exe manage.py check
venv/Scripts/python.exe manage.py makemigrations --check --dry-run
venv/Scripts/python.exe manage.py showmigrations crm tenants | tail
# full suite + coverage (what CI runs; slow):
venv/Scripts/python.exe -m coverage run --source=api,crm,tenants,voice manage.py test --shuffle
venv/Scripts/python.exe -m coverage report --fail-under=68
```
