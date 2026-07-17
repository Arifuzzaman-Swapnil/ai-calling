# Parked Module Inventory — Phase 1B

Classification of every **parked** file on `integrate/phase1b-merge` (tip `fc72893`): code that
is in-tree but unrouted / not integrated, kept from the fbnayem fork
(`feat/voice-agent-phase1b-complete` @ `ac73cd0`) through the phase1b reconciliation merge.
The machine-readable record (all fields, per file) is
[`PARKED_MODULE_INVENTORY.yaml`](PARKED_MODULE_INVENTORY.yaml) — this page is the summary.

**Ground rules honored:** no parked view was routed, no missing model was implemented or faked,
no tenant FK was touched. This workstream produced documentation only.

## How import status was determined (not guessed)

Every backend module was **actually imported** with the project interpreter
(`backend/venv/Scripts/python.exe`, Python 3.14.5) after full `django.setup()`
(`DJANGO_SETTINGS_MODULE=config.settings`). Outcome: **18 IMPORTS_OK / 7 IMPORT_FAILS** —
every failure is an `ImportError` naming a model that does not exist on this tree.

Routing was confirmed by grep: `tenants/urls.py`, `api/urls.py` and `config/urls.py` contain
**zero** references to any parked module (`tenants/urls.py` imports only
`admin_views, auth_views, config_views, kb_views, sheets_views, test_views`; `api/urls.py`
imports only `api.views`), and `voice/relay_server.py` never imports `voice.realtime`.
`manage.py check`: *System check identified no issues (0 silenced)* — the broken parked modules
cannot affect the runtime because nothing reachable imports them.

Corroboration: `backend/.coveragerc` omits this same set from the 68 % CI coverage gate
(provenance comment: phase1b merge `f9e95bd`), with the instruction to delete each entry as its
subsystem is ported.

## Models missing on this tree (the cause of every import failure)

`AgentPrompt`, `EvalRun`/`EvalResult`, `TenantInvite`, `Campaign`/`CampaignStep`/`LeadEnrollment`,
`MessageTemplate`, `SystemLog`, `TenantWebhook`.

## Summary table

| File | Import status | Routed | Disposition | Target phase |
|---|---|---|---|---|
| `voice/realtime.py` | OK | no | ADOPT_IN_LATER_PHASE | Phase 3 (Realtime) — revisit intent first |
| `voice/eval/harness.py` | OK | CLI only | ADOPT_IN_LATER_PHASE | Phase 2 (full adoption) — **runnable now** |
| `voice/eval/checkers.py` | OK | CLI only | ADOPT_IN_LATER_PHASE | Phase 2 |
| `voice/eval/scenarios.py` | OK | CLI only | ADOPT_IN_LATER_PHASE | Phase 2 |
| `voice/eval/judge.py` | OK | CLI only | ADOPT_IN_LATER_PHASE | Phase 2 |
| `voice/eval/report.py` | OK | CLI only | ADOPT_IN_LATER_PHASE | Phase 2 |
| `voice/eval/runner.py` | OK | CLI only | ADOPT_IN_LATER_PHASE | Phase 2 |
| `crm/management/commands/eval_agent.py` | OK (registered command) | CLI | ADOPT_IN_LATER_PHASE | Phase 2 — **runnable now** |
| `tenants/prompt_views.py` | **FAILS** (`AgentPrompt`) | no | QUARANTINE | Phase 2 (Agent Governance) |
| `crm/management/commands/migrate_prompts.py` | **FAILS** (`AgentPrompt`) | listed, crashes | QUARANTINE | Phase 2 |
| `tenants/team_views.py` | **FAILS** (`TenantInvite`) | no | QUARANTINE | Later (team management) |
| `tenants/campaign_views.py` | **FAILS** (`Campaign`) | no | QUARANTINE | Later (campaigns) |
| `tenants/onboarding_views.py` | OK | no | ADOPT_IN_LATER_PHASE | Later (onboarding) |
| `tenants/template_views.py` | **FAILS** (`MessageTemplate`) | no | QUARANTINE | Later (templates) — DNC gate required |
| `api/log_views.py` | **FAILS** (`SystemLog`) | no | QUARANTINE | Later (observability) |
| `api/dashboard_views.py` | OK | no | ADOPT_IN_LATER_PHASE | Later (dashboard) — `is_deleted`→`is_archived` fix required |
| `api/billing.py` | OK (venv-only: `stripe` unpinned) | no | ADOPT_IN_LATER_PHASE | Later (billing) |
| `voice/vision.py` | OK | no (orphaned) | ADOPT_IN_LATER_PHASE | Later (KB ingestion) |
| `crm/tasks_analysis.py` | OK | no | REFERENCE_ONLY | Phase 2 (CallAnalysis reconciliation input) |
| `crm/services/extract.py` | OK | no | ADOPT_IN_LATER_PHASE | Phase 2 |
| `crm/utils/tzfmt.py` | OK | no (orphaned) | ADOPT_IN_LATER_PHASE | Later (notifications) |
| `tenants/permissions.py` | OK | no | ADOPT_IN_LATER_PHASE | Phase 2 / Later |
| `tenants/logctx.py` | OK | no (middleware unwired) | ADOPT_IN_LATER_PHASE | Later (observability) |
| `tenants/fixtures.py` | OK | no (orphaned) | REFERENCE_ONLY | Later (onboarding) |
| `tenants/webhooks.py` | **FAILS** (`TenantWebhook`) | no | QUARANTINE | Later (integrations) — SSRF guard required |
| `backend/Dockerfile` | n/a (not built by CI) | — | ADOPT_IN_LATER_PHASE | Later (deployment) — `.dockerignore` required |
| `docker-compose.yml` | n/a (not exercised by CI) | — | ADOPT_IN_LATER_PHASE | Later (deployment) |
| `nginx/nginx.conf` | n/a (not exercised by CI) | — | ADOPT_IN_LATER_PHASE | Later (deployment) — TLS required |
| `frontend/src/pages/LeadsBin.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later — backend already routed |
| `frontend/src/pages/LiveCalls.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later (with `dashboard_views`) |
| `frontend/src/pages/Logs.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later (with `SystemLog` stack) |
| `frontend/src/pages/Prompts.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Phase 2 (with `AgentPrompt`) |

Totals: 32 entries — 23 ADOPT_IN_LATER_PHASE, 7 QUARANTINE, 2 REFERENCE_ONLY.

## Key findings

**The eval harness is runnable today.** All six `voice/eval/*` modules and the `eval_agent`
command import clean and the command is registered (`manage.py help` → `[crm] eval_agent`).
A committed baseline exists (`backend/eval_results/baseline_bundled_efd023638d18.json`). Only
the model-backed extras are deferred: `--prompt-id/--prompt-name` pinning raises a **controlled**
`CommandError` ("needs the AgentPrompt model"), and `report.persist_run` catches the
`EvalRun`/`EvalResult` `ImportError` and returns `None` (JSON scorecard still written). This is
the graceful-degradation pattern the plan wants replicated.

**`migrate_prompts` crashes uncontrolled.** Invoking it today prints a raw
`ImportError: cannot import name 'AgentPrompt'` traceback (verified by running it). Workstream 1C
owns converting that into a clear message — same pattern as `eval_agent`. The same failure class
exists in `tenants/management/commands/purge_system_logs.py` (missing `SystemLog`; outside this
task's assigned list — flagged as a follow-up).

**Two views import fine but would break at runtime.**
- `api/dashboard_views.py`: `funnel_metrics`/`export_csv` filter `Lead.is_deleted` — the current
  model uses `is_archived`/`archived_at` → `FieldError` on invocation. `live_calls` itself is
  compatible.
- `api/billing.py`: imports only because `stripe` happens to be installed in the venv — it is
  **not pinned in `requirements.txt`**, and none of the `STRIPE_*`/`FRONTEND_URL` settings exist
  (every view would `AttributeError`).

**`crm/tasks_analysis.py` is the CallAnalysis conflict.** It writes the parked design
(`ai_score`/`hallucination_detected`/`objection_handling_score`/`improvement_suggestions`) into a
model that today has `rules`/`score`/`flags`/`llm` and is populated by
`crm/services/call_evaluator.py` — running it would `TypeError`. It also early-returns anyway
because `TenantConfig.enable_ai_scoring` doesn't exist. It is kept REFERENCE_ONLY as the parked
side of 1C's `CALL_ANALYSIS_RECONCILIATION.md`; its quality-alerting behavior is a differentiator
to re-port deliberately in Phase 2.

**Security preconditions recorded for future adoption** (none are live risks today — nothing
imports these modules):
- `tenants/template_views.py` `test_send_template` sends SMS to any caller-supplied number with
  **no DNC/`SuppressedNumber` or consent check** — must gain the suppression gate before it is
  ever routed (DNC suppression is a preserve-at-all-costs invariant). Its `preview_template`
  renders caller-supplied Django templates server-side (keep the context plain-string only).
- `tenants/webhooks.py` posts to tenant-configured URLs with **no SSRF egress guard** (in-repo
  pattern to reuse: `voice/url_guard.py`) and would carry lead PII off-platform; delivery is
  synchronous.
- `backend/Dockerfile` has **no `.dockerignore`**: `COPY . /app/` would bake `venv/`,
  `db.sqlite3`, `media/`, debug logs, and any local `.env` into image layers. Runs as root.
- `nginx/nginx.conf` fronts 443 (published by compose) with **no TLS server block** and no rate
  limiting; compose expects a root-level `.env` while the committed example is
  `backend/.env.example`.
- `voice/realtime.py` has an import-time side effect (attaches a `FileHandler` writing
  `realtime_debug.log`) and takes tenant context from carrier stream parameters — tenant
  resolution parity with `relay_server` must be re-verified in Phase 3.
- `tenants/team_views.py` invite flow has no rate limit on token acceptance and resolves the
  tenant via `memberships.first()` instead of `require_tenant`.

**Tenant isolation:** every parked DRF view that queries tenant data scopes with
`require_tenant(request)` / `tenant_for_user` filters (verified per file; see YAML). The
exceptions are the `memberships.first()` pattern (team/billing/onboarding — ambiguous for
multi-membership users, to be replaced with `require_tenant` at adoption) and `api/log_views`'s
deliberate, staff-only `?scope=all` escape hatch.

**Frontend recovery map.** The four removed pages live intact on
`feat/voice-agent-phase1b-complete` @ `ac73cd0`
(`git show ac73cd0:frontend/src/pages/<Name>.tsx`). Fork routes were `/leads/bin`, `/calls/live`,
`/logs`, `/prompts`. `LeadsBin` is the earliest candidate to return — its backend endpoints
(`lead_restore`/`lead_purge`, `is_archived`-based) are already routed on the current tree.

## Verification appendix (repeatable)

```text
# import probe (18 OK / 7 FAIL) — django.setup() then importlib.import_module per module
backend/venv/Scripts/python.exe  (Python 3.14.5, DJANGO_SETTINGS_MODULE=config.settings)

# routing: expect NO output (exit 1) from both
grep -n "prompt_views\|team_views\|campaign_views\|onboarding_views\|template_views\|log_views\|dashboard_views\|billing\|realtime\|vision\|tasks_analysis\|logctx\|fixtures\|tzfmt" \
    backend/tenants/urls.py backend/api/urls.py backend/config/urls.py
grep -n "realtime" backend/voice/relay_server.py

# runtime health despite parked breakage
cd backend && venv/Scripts/python.exe manage.py check   # → 0 issues

# broken-command behavior (documented current state)
venv/Scripts/python.exe manage.py migrate_prompts        # → raw ImportError (1C will make this a controlled message)
```
