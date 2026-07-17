# Phase 1 — Repository Stabilization: Completion Report

**Date:** 2026-07-18 · **Branch:** `integrate/phase1b-merge` (authoritative per ADR-001)
**Start SHA:** `fc72893` (post fork-pull + our two ports) · **End SHA:** `0c7fece`
**Execution:** 8 workstream agents (fable-5, max effort) with disjoint file ownership, verified + committed per-workstream by the orchestrator.

## Executive summary

Phase 1 turned the post-merge repository into a trustworthy, reproducible baseline **without adding product features**. Much of the doc's original infra scope (Postgres CI, whole-project discovery, coverage ratchet, the security bugfix + its regression tests, `.gitignore`, `.env.example`) was already committed by swapnil (`511ce49`, `fe015b3`); the remaining work — branch/parked truth, import boundaries, migration reconciliation, the test-discovery landmine, function-endpoint hardening, documentation truth, and developer setup — is now done and verified.

**Result: `PASS_WITH_DOCUMENTED_DEFERRED_RISKS`.** All Phase-1 goals met; the one non-passing test is a Python-3.14 pre-release env issue (not code), and the remaining risks are explicitly deferred to named later phases.

## Work completed (one commit per workstream)

| WS | Commit | Deliverable |
|----|--------|-------------|
| 1A | `13701e3` | ADR-001 (authoritative branch) + `BRANCH_TOPOLOGY.md` + `MERGE_RECONCILIATION_STATUS.md`, all SHAs git-verified |
| 1B | `d6c2cec` | `PARKED_MODULE_INVENTORY.{yaml,md}` — 32 files, **empirically import-probed** (18 OK / 7 fail / infra), dispositions assigned, none routed |
| 1C | `cbe3df3` | `migrate_prompts` → controlled `CommandError`; `test_import_smoke.py`; `CALL_ANALYSIS_RECONCILIATION.md` + `ROUTE_INVENTORY.md` |
| 1D | `5277497` | read-only `audit_tenant_integrity` command (+ test); `MIGRATION_GRAPH.md` |
| 1E | `ba7497e` | rename `tenants/test_views.py` → `sandbox_views.py` (discovery landmine) + `tenants/urls.py`; `test_phase1_regressions.py` |
| 1G | `39de9fa` | `fn_appointment_booking` idempotency + fail-closed tenant resolution in `api/views.py`; TwiML-parity + fn-hardening tests |
| 1H | `eceae17` | `ARCHITECTURE_CURRENT` / `REPOSITORY_STATUS` / `SECURITY_REGRESSION_NOTES` / `PARKED_MODULES`; repaired stale claims across README + progress reports + FEATURE_MATRIX |
| 1I | `0c7fece` | `Makefile`; completed `.env.example`; `requirements.txt` sentry-sdk note |

**1F (Postgres CI + coverage)** was already committed (`511ce49`) — verified, not re-done.

## Tests

- **Before:** 200 (199 pass on this Python-3.14 venv; 200/200 on 3.12/3.13).
- **After:** **245** (`+45`: import-smoke, tenant-integrity, phase1-regressions, fn-hardening, twiml-parity). **244 pass**; all 45 new tests pass; the 1G hardening broke no existing test.
- **Coverage (`--source=api,crm,tenants,voice`, parked modules omitted per `.coveragerc`):** **72%** (8646 stmts, 2398 miss) — `--fail-under=68` **passes**. (Counting the omitted parked source would drag it to ~56% for reasons unrelated to live-code health, per the `.coveragerc` rationale.)

## Security guarantees — preserved and strengthened

Preserved (regression-blocking, pinned by tests): `fn_*` auth via `@authentication_classes([])` + `verify_function_token`; shared safe TwiML rendering (`voice/twiml_safe.py`); `_int_param` malformed-input guards; tenant isolation; DNC/consent; SlotHold confirmation; double-book prevention.
**Strengthened (1G):** `fn_appointment_booking` is now idempotent on replay (no duplicate SMS/email, keyed on the non-failed CONFIRMATION `Message`); `_resolve_lead(create=True)` now **fails closed** — refuses to create `tenant=NULL` orphans, resolving the tenant deterministically (call metadata `tenant_id` → `TenantPhoneNumber`). A new TwiML-parity test pins Django/relay renderer equivalence.

## Migrations

Leaves unchanged: `crm/0016`, `tenants/0006`; `makemigrations --check` clean; no new/altered migration. New read-only `audit_tenant_integrity` command scans 14 tenant-owned models for null-tenant + cross-tenant-FK rows. Tenant FKs remain nullable (NOT-NULL hardening deferred).

## Known limitations / deferred (with owners)

- **Python 3.14 test error** — `test_celery_enabled_but_unreachable_returns_503` errors on this pre-release Python (Django `Context.__copy__`); passes on 3.12/3.13. *Action: pin venv/CI Python.*
- **Agent Governance (Phase 2):** port `AgentPrompt` (unblocks `--prompt-id` A/B, `prompt_views`, `migrate_prompts`) + reconcile the two `CallAnalysis` designs (`CALL_ANALYSIS_RECONCILIATION.md`) + full eval-harness adoption (`EvalRun`/`EvalResult`).
- **Realtime (Phase 3):** `voice/realtime.py` parked — revisit intent (speech-to-speech UI was removed).
- **Parked-code latent traps (documented, dormant — not routed):** `dashboard_views` `is_deleted`-vs-`is_archived` FieldError; `billing.py` imports only via unpinned `stripe`; `crm/tasks_analysis.py.analyze_call_quality` would `TypeError` on the current `CallAnalysis` if ever called.
- **Production-foundation phase:** NOT-NULL tenant FKs (guarded by the audit command + backfill); Docker/nginx hardening (`.dockerignore`, non-root, TLS).
- **Quick follow-ups (next pass):** guard `import sentry_sdk` in `config/settings.py` (or pin `sentry-sdk`); rename the second discovery-glob landmine `crm/management/commands/test_call.py`; add `integrate/**` to CI push triggers; Postgres **upgrade**-migrate verification (fresh is CI-covered).

## Deployment impact & rollback

- **Ship-together:** Django API + FastAPI relay share `voice/twiml_safe.py` — deploy both.
- **Behavior deltas:** booking-function replays no longer duplicate messages; tenant-unresolvable mid-call creates are now refused (data not silently orphaned — the agent gets the existing controlled recovery line). Register all carrier numbers in `TenantPhoneNumber` so inbound calls always resolve a tenant.
- **Rollback:** revert `13701e3..0c7fece` (each workstream is an atomic commit); no migration or data change to unwind.

## Verification commands (reproducible)

```
cd backend
venv/Scripts/python manage.py check
venv/Scripts/python manage.py makemigrations --check --dry-run
venv/Scripts/python manage.py migrate --plan
venv/Scripts/python -m coverage run --source=api,crm,tenants,voice manage.py test --shuffle
venv/Scripts/python -m coverage report        # >= 68%
venv/Scripts/python manage.py audit_tenant_integrity --json
# frontend: npm ci && npm run typecheck && npm run build
# repo: git diff --check ; git status --short
```

## Release decision

**`PASS_WITH_DOCUMENTED_DEFERRED_RISKS`** — Phase 1 changed repository *quality*, not product behavior. Promote `integrate/phase1b-merge` → `main` after the two operational confirmations (Python pin for a fully-green suite; the CI `integrate/**` trigger) land, per ADR-001.
