# Repository Status (Phase 1H)

- **As of:** 2026-07-18. Statements about branch tips are snapshots of that date — when
  in doubt, `git` wins (see
  [repository/BRANCH_TOPOLOGY.md](repository/BRANCH_TOPOLOGY.md), live-verified the
  same day).
- **Authoritative branch:** `integrate/phase1b-merge` @ `fc72893`
  (`fc728935f200a65776ed6543adb872b44d7474c0`), hosted on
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
scheduling) and `fc72893` (wired offline eval harness) — the current tip, containing
everything from both histories.

| Ref | SHA | Meaning |
|---|---|---|
| `integrate/phase1b-merge` (local + `new_origin`) | `fc72893` | **Authoritative** — all Phase 1 work lands here |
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

## Working-state snapshot (at `fc72893`, 2026-07-18)

- `manage.py check`: clean. `makemigrations --check`: clean. Migration leaves:
  `crm/0016`, `tenants/0006` ([MIGRATION_GRAPH.md](MIGRATION_GRAPH.md)).
- Tests: **199/200 at this snapshot** — the single error is a Python-3.14/Django
  template `Context.__copy__` *environment* issue, not a code defect (the suite is
  200/200 on Python 3.12/3.13; CI pins 3.12). Do not treat these numbers as living
  facts: **the latest CI run is the source of truth for test and coverage counts.**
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

## Deferred (deliberate, with owners in later phases)

- **Phase 2 — Agent Governance:** `AgentPrompt`/`EvalRun`/`EvalResult` models; reconcile
  the two CallAnalysis designs
  ([repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md));
  unlock `prompt_views`, `--prompt-id` A/B pinning, full eval-harness adoption.
- **Phase 3 — Realtime:** adopt (or consciously drop) the parked `voice/realtime.py`.
- **Later:** parked campaign/billing/team/onboarding/log/dashboard views; remaining fork
  differentiators (code-level DNC detector, name-scrubber, low-score alerting,
  prompt-versioning UI, turn-taking/silence watchdog), each reconciled against the
  trunk's equivalents; deployment artifacts; tenant-FK non-nullability.

## Verify it yourself

```bash
git status                                   # clean tree expected
git rev-parse integrate/phase1b-merge        # fc728935f200a65776ed6543adb872b44d7474c0 (as of this doc)
cd backend
venv/Scripts/python.exe manage.py check
venv/Scripts/python.exe manage.py makemigrations --check --dry-run
venv/Scripts/python.exe manage.py showmigrations crm tenants | tail
# full suite + coverage (what CI runs; slow):
venv/Scripts/python.exe -m coverage run --source=api,crm,tenants,voice manage.py test --shuffle
venv/Scripts/python.exe -m coverage report --fail-under=68
```
