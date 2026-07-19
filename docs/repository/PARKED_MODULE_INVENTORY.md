# Parked Module Inventory — Phase 1B

Classification of every file that **was parked** on `integrate/phase1b-merge`: code kept from the
fbnayem fork (`feat/voice-agent-phase1b-complete` @ `ac73cd0`) through the phase1b reconciliation
merge that was in-tree but unrouted / not integrated.
The machine-readable record (all fields, per file) is
[`PARKED_MODULE_INVENTORY.yaml`](PARKED_MODULE_INVENTORY.yaml) — this page is the summary.

> **Revised at HEAD `cdd134b` (2026-07-19).** The original inventory was written at the `fc72893`
> snapshot (2026-07-18). Since then the Wave 1-4 merges landed the previously-missing models and
> **routed** several formerly-parked views, so many entries have been reclassified below from
> PARKED to **ADOPTED**. Entries are retained here for provenance. The only module still failing
> to import is `tenants/campaign_views.py` (its `Campaign` models never landed).

**Ground rules (as originally authored):** the documentation workstream itself routed nothing and
faked no model. The routing/model changes recorded below were made by the Wave 1-4 feature merges,
not by this doc.

## How import status was determined (not guessed)

Every backend module was **actually imported** with the project interpreter
(`backend/venv/Scripts/python.exe`, Python 3.14.5) after full `django.setup()`
(`DJANGO_SETTINGS_MODULE=config.settings`). Outcome at HEAD `cdd134b`: **24 IMPORTS_OK /
1 IMPORT_FAIL** — the only remaining failure is `tenants/campaign_views.py` (`ImportError`:
`Campaign` from `crm.models`). *(Original `fc72893` snapshot: 18 OK / 7 FAIL; the Wave 3/4 merges
landed the other six modules' models.)*

Routing has **changed**: several formerly-parked views are now wired. `api/urls.py` imports and
routes `api.billing`, `api.dashboard_views`, `api.log_views`; `tenants/urls.py` imports and routes
`onboarding_views`, `prompt_views`, `team_views`, `template_views` (alongside `admin_views,
auth_views, config_views, kb_views, sandbox_views, sheets_views`). The observability pipeline is
wired too (`TenantLogContextMiddleware` in `MIDDLEWARE`, `DBLogHandler` in `LOGGING`,
`require_tenant` → `set_current_tenant_id`). `voice/relay_server.py` still never imports
`voice.realtime`. `manage.py check`: *System check identified no issues (0 silenced)*.

Corroboration lag: `backend/.coveragerc` still omits the now-routed modules (`api/billing.py`,
`api/dashboard_views.py`, `api/log_views.py`, `tenants/prompt_views.py`, `tenants/onboarding_views.py`,
`tenants/team_views.py`, `tenants/template_views.py`, `tenants/logctx.py`, `tenants/log_handler.py`)
from the 68 % CI coverage gate (provenance comment: phase1b merge `f9e95bd`) — **those omissions
now lag the routing and are due to be deleted** so the gate starts counting the adopted subsystems.

## Models missing on this tree (the cause of the remaining import failure)

Only `Campaign` / `CampaignStep` / `LeadEnrollment` are still absent (blocking `campaign_views`).
The Wave 3/4 merges landed the rest: `AgentPrompt`, `EvalRun`, `EvalResult`, `MessageTemplate`
(crm `0017`) and `SystemLog` (tenants `0007`), `TenantInvite` / `TenantWebhook` (tenants `0009`),
`VoiceSample` (tenants `0004`). `CallAnalysis.ai_score`+ and the `CallLog.prompt` FK arrived in
crm `0018`, `CallLog.transcript_turns` in crm `0019` (the current crm migration leaf).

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
| `tenants/prompt_views.py` | OK | **yes** | **ADOPTED** | routed (`settings/prompts*`) — A/B attribution live |
| `crm/management/commands/migrate_prompts.py` | OK | CLI (functional) | ADOPT_IN_LATER_PHASE | **runnable now** — backfill legacy prompts |
| `tenants/team_views.py` | OK | **yes** | **ADOPTED** | routed (`team/*`) — hardening follow-ups |
| `tenants/campaign_views.py` | **FAILS** (`Campaign`) | no | QUARANTINE | Later (campaigns) — **only remaining import fail** |
| `tenants/onboarding_views.py` | OK | **yes** | **ADOPTED** | routed (`onboarding/wizard`) |
| `tenants/template_views.py` | OK | **yes** | **ADOPTED** | routed (`settings/templates*`) — DNC gate present |
| `api/log_views.py` | OK | **yes** | **ADOPTED** | routed (`logs/*`) — pipeline wired |
| `api/dashboard_views.py` | OK | **yes** | **ADOPTED** | routed (`calls/live`, funnel, exports) — `is_archived` fix landed |
| `api/billing.py` | OK (`stripe` pinned) | **yes** | **ADOPTED** | routed (`billing/*`, `webhooks/stripe`) |
| `voice/vision.py` | OK | no (orphaned) | ADOPT_IN_LATER_PHASE | Later (KB ingestion) |
| `crm/tasks_analysis.py` | OK | no | REFERENCE_ONLY | reconciliation done; unrouted duplicate writer |
| `crm/services/extract.py` | OK | no | ADOPT_IN_LATER_PHASE | Phase 2 |
| `crm/utils/tzfmt.py` | OK | no (orphaned) | ADOPT_IN_LATER_PHASE | Later (notifications) |
| `tenants/permissions.py` | OK | **yes** (via routed views) | **ADOPTED** | live (gates prompt/template/team admin) |
| `tenants/logctx.py` | OK | **yes** (wired) | **ADOPTED** | observability pipeline wired |
| `tenants/fixtures.py` | OK | no (orphaned) | REFERENCE_ONLY | Later (onboarding) |
| `tenants/webhooks.py` | OK | no | ADOPT_IN_LATER_PHASE | Later (integrations) — SSRF guard required |
| `backend/Dockerfile` | n/a (not built by CI) | — | ADOPT_IN_LATER_PHASE | Later (deployment) — `.dockerignore` required |
| `docker-compose.yml` | n/a (not exercised by CI) | — | ADOPT_IN_LATER_PHASE | Later (deployment) |
| `nginx/nginx.conf` | n/a (not exercised by CI) | — | ADOPT_IN_LATER_PHASE | Later (deployment) — TLS required |
| `frontend/src/pages/LeadsBin.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later — backend already routed |
| `frontend/src/pages/LiveCalls.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later — backend `calls/live` **now routed** |
| `frontend/src/pages/Logs.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later — backend `logs/*` **now routed** |
| `frontend/src/pages/Prompts.tsx` | absent (recoverable @ `ac73cd0`) | no | ADOPT_IN_LATER_PHASE | Later — backend `settings/prompts*` **now routed** |

Totals: 32 entries — **9 ADOPTED** (no longer parked: routed into a URLconf or wired into
settings), 20 ADOPT_IN_LATER_PHASE, 1 QUARANTINE (`campaign_views`), 2 REFERENCE_ONLY.

## Key findings

**The eval harness is runnable today — including the model-backed extras.** All six
`voice/eval/*` modules and the `eval_agent` command import clean and the command is registered
(`manage.py help` → `[crm] eval_agent`). A committed baseline exists
(`backend/eval_results/baseline_bundled_efd023638d18.json`). The extras that were previously
deferred now **work**, because `AgentPrompt`/`EvalRun`/`EvalResult` landed in Wave 3 (crm `0017`):
`--prompt-id/--prompt-name` pinning resolves a real prompt version, and `report.persist_run` now
creates `EvalRun`/`EvalResult` rows (DB run history). The lazy-import `CommandError` /
`try/except → None` guards remain only as defense-in-depth for older trees. *(Note: `report.py`'s
own docstring still says these models "were removed on the merged tree" — that comment is now
stale; a code-side fix, out of scope for this doc.)*

**`migrate_prompts` is now functional (was: crashed uncontrolled).** `AgentPrompt` landed in
Wave 3, so the command runs and backfills legacy `TenantConfig.agent_prompt` text into versioned
rows. It keeps a defensive lazy-import `CommandError` guard (mirrors `eval_agent`) that only trips
on a tree predating migration `0017`. The formerly-parallel failure in
`tenants/management/commands/purge_system_logs.py` is likewise resolved — `SystemLog` is in-tree.

**The two "break at runtime" views are now fixed and routed.**
- `api/dashboard_views.py`: the `is_deleted` bug is gone — `funnel_metrics`/`export_csv`/`live_calls`
  now filter `Lead.objects.filter(is_archived=False)` (verified), matching current archive
  semantics. Routed at `calls/live`, `metrics/funnel`, `exports`.
- `api/billing.py`: `stripe==11.4.1` is now **pinned** in `requirements.txt`, and
  `STRIPE_*`/`FRONTEND_URL` are all defined in `settings`; `checkout`/`portal` refuse cleanly with
  `503` when `STRIPE_SECRET_KEY` is unset. Routed at `billing/*`, `webhooks/stripe`. Remaining
  follow-ups: `stripe_webhook` still fail-opens (`200` no-op) when `STRIPE_WEBHOOK_SECRET` is unset,
  and tenant resolution still uses `memberships.first()` rather than `require_tenant`.

**`crm/tasks_analysis.py` — the CallAnalysis conflict is resolved (reconciliation done, Wave 4).**
The single `crm.models.CallAnalysis` now carries **both** the deterministic
`rules`/`score`/`flags`/`llm` **and** `ai_score`/`hallucination_detected`/
`objection_handling_score`/`improvement_suggestions`, so this file's writes no longer `TypeError`;
`TenantConfig.enable_ai_scoring` also now exists (default `True`). The routed populator of the AI
fields is `crm/services/call_evaluator.py` (`_llm_qa`). It stays **REFERENCE_ONLY** not because of
a model gap but because it is an **unrouted duplicate writer** to the OneToOne `CallAnalysis`
(Celery autodiscovery only picks up `tasks.py`); its quality-alerting behavior is a differentiator
to re-port deliberately. `CALL_ANALYSIS_RECONCILIATION.md` is now a historical record.

**Security notes.** Some of these modules are now **routed (live)**; the rest remain
preconditions for future adoption:
- `tenants/template_views.py` (**now routed**) — the DNC precondition is **satisfied**:
  `test_send_template` now imports `crm.models.SuppressedNumber` and skips send when
  `SuppressedNumber.is_suppressed(e164, tenant=tenant)`, preserving the DNC-suppression invariant.
  That gate is *why* it could be routed. Remaining caution: `preview_template` renders
  caller-supplied Django templates server-side — keep the context plain-string only.
- `tenants/team_views.py` (**now routed**) — recorded-at-parking items are now **live** and worth
  re-auditing: no rate limit on invite-token acceptance, invite email delivery used
  `fail_silently=True`, and tenant resolution still uses `memberships.first()` instead of
  `require_tenant`.
- `api/billing.py` (**now routed**) — `stripe_webhook` fail-opens (`200` no-op) when
  `STRIPE_WEBHOOK_SECRET` is unset; make it fail closed. Tenant resolution via `memberships.first()`.
- `tenants/webhooks.py` (**still unrouted**) posts to tenant-configured URLs with **no SSRF egress
  guard** (in-repo pattern to reuse: `voice/url_guard.py`) and would carry lead PII off-platform;
  delivery is synchronous. Now imports cleanly (`TenantWebhook` landed) but stays parked until the
  SSRF guard + async delivery exist.
- `backend/Dockerfile` has **no `.dockerignore`**: `COPY . /app/` would bake `venv/`,
  `db.sqlite3`, `media/`, debug logs, and any local `.env` into image layers. Runs as root.
- `nginx/nginx.conf` fronts 443 (published by compose) with **no TLS server block** and no rate
  limiting; compose expects a root-level `.env` while the committed example is
  `backend/.env.example`.
- `voice/realtime.py` (**still orphaned**) has an import-time side effect (attaches a `FileHandler`
  writing `realtime_debug.log`) and takes tenant context from carrier stream parameters — tenant
  resolution parity with `relay_server` must be re-verified in Phase 3.

**Tenant isolation:** every DRF view that queries tenant data scopes with
`require_tenant(request)` / `tenant_for_user` filters (verified per file; see YAML). The
exceptions are the `memberships.first()` pattern (`team_views`/`billing`/`onboarding_views` —
ambiguous for multi-membership users; now that these are routed, replacing it with `require_tenant`
is a live follow-up) and `api/log_views`'s deliberate, staff-only `?scope=all` escape hatch.

**Frontend recovery map.** The four removed pages live intact on
`feat/voice-agent-phase1b-complete` @ `ac73cd0`
(`git show ac73cd0:frontend/src/pages/<Name>.tsx`). Fork routes were `/leads/bin`, `/calls/live`,
`/logs`, `/prompts`. **All four now have their backend routed** on the current tree — `LeadsBin`
(`lead_restore`/`lead_purge`, `is_archived`-based), `LiveCalls` (`calls/live`), `Logs` (`logs/*`),
and `Prompts` (`settings/prompts*`) — so each is ready to recover as soon as the frontend is
restored.

## Verification appendix (repeatable)

```text
# import probe (cdd134b: 24 OK / 1 FAIL) — django.setup() then importlib.import_module per module
backend/venv/Scripts/python.exe  (Python 3.14.5, DJANGO_SETTINGS_MODULE=config.settings)
#   only remaining FAIL: tenants/campaign_views.py (ImportError: Campaign)

# routing: these NOW MATCH (the views are wired) — billing/dashboard_views/log_views in api/urls.py,
# onboarding_views/prompt_views/team_views/template_views in tenants/urls.py
grep -n "billing\|dashboard_views\|log_views" backend/api/urls.py
grep -n "onboarding_views\|prompt_views\|team_views\|template_views" backend/tenants/urls.py
# still NO match (genuinely unrouted): campaign_views, realtime, vision, tasks_analysis, tzfmt, fixtures
grep -n "campaign_views" backend/tenants/urls.py            # → no output
grep -n "realtime" backend/voice/relay_server.py            # → no output

# observability pipeline wiring
grep -n "TenantLogContextMiddleware\|log_handler.DBLogHandler" backend/config/settings.py
grep -n "set_current_tenant_id" backend/tenants/utils.py

# runtime health
cd backend && venv/Scripts/python.exe manage.py check   # → 0 issues

# migrate_prompts is now FUNCTIONAL (AgentPrompt in-tree; defensive CommandError guard only)
venv/Scripts/python.exe manage.py migrate_prompts        # → migrates legacy prompts (no traceback)
```
