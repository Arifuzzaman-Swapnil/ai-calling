# Parked Modules — the short version (Phase 1H)

- **As of:** 2026-07-19, `integrate/phase1b-merge` @ `cdd134b` (originally authored at `fc72893`;
  revised after the Wave 1-4 merges routed several modules and landed the missing models).
- **Authoritative inventory** (per-file: origin, import status, routing, missing
  dependencies, security/tenant-isolation risk, disposition, target phase):
  [repository/PARKED_MODULE_INVENTORY.md](repository/PARKED_MODULE_INVENTORY.md)
  (summary) and
  [repository/PARKED_MODULE_INVENTORY.yaml](repository/PARKED_MODULE_INVENTORY.yaml)
  (machine-readable record). This page is only the orientation.

## What "parked" means

When swapnil reconciled the fbnayem fork into the v1.2 trunk (merge `f9e95bd`), the v1.2
tree won every overlap and the fork's unique modules were kept **in-tree but unrouted** —
parked — instead of deleted. Parked code is not dead code and not live code: it is a
deliberate holding state, invisible to the runtime (`manage.py check` is clean; no URL
conf or routed module imports it) and excluded from the CI coverage gate
(`backend/.coveragerc`).

Since then, the **Wave 1-4 merges have promoted 9 of these entries out of the parked state**
by routing them (or wiring their middleware) and landing the models they needed — see the
ADOPTED rows below. `manage.py check` is still clean and the *remaining* parked modules are
still unimported by any routed code.

## The shape of the inventory (32 entries)

- **9 ADOPTED** — *no longer parked*: routed into a URLconf or wired into settings by the
  Wave 3/4 merges. The seven views `api/{billing,dashboard_views,log_views}` and
  `tenants/{prompt_views,onboarding_views,team_views,template_views}`, plus the support
  modules `tenants/logctx.py` (middleware wired) and `tenants/permissions.py` (imported by
  the routed admin views). Retained in the inventory for provenance.
- **20 ADOPT_IN_LATER_PHASE** — wanted, with a target phase (e.g. `voice/realtime.py` →
  Phase 3; the eval-harness → Phase 2; `voice/vision.py`, `tenants/webhooks.py` → later).
- **1 QUARANTINE** — `tenants/campaign_views.py`, the only module still failing at import:
  its `Campaign`/`CampaignStep`/`LeadEnrollment` models never landed. (Every other model
  that used to block imports — `AgentPrompt`, `TenantInvite`, `MessageTemplate`, `SystemLog`,
  `TenantWebhook` — is now in-tree.)
- **2 REFERENCE_ONLY** — kept as design input, not for adoption as-is (notably
  `crm/tasks_analysis.py` — now an *unrouted duplicate writer* to `CallAnalysis` after the
  reconciliation landed; see
  [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md)).

Notable specifics:

- **The offline eval harness is fully runnable** — `voice/eval/*` + `manage.py eval_agent` —
  imports clean, is a registered command, and has a committed baseline in
  `backend/eval_results/`. Its model-backed extras (`--prompt-id` pinning, DB-persisted
  `EvalRun`/`EvalResult` runs) now **work**, because those models landed in Wave 3; the
  graceful-degradation guards remain only as defense-in-depth.
- **`voice/realtime.py`** (speech-to-speech) is still parked, not routed, and its Settings UI
  option was removed (`4c8d2c5`). It is *in this repository* — older docs saying it
  "lives in a separate repo" meant the fork, which has since been merged in.
- **Four frontend pages** (LeadsBin, LiveCalls, Logs, Prompts) were removed rather than
  parked; they are recoverable intact from `ac73cd0`
  (`git show ac73cd0:frontend/src/pages/<Name>.tsx`) — and all four now have their backend
  endpoints routed on the current tree.
- **Deployment artifacts** (`backend/Dockerfile`, `docker-compose.yml`,
  `nginx/nginx.conf`) are parked too — present but not CI-exercised and not
  production-ready.

## Ground rules (unchanged from Phase 1)

1. **Don't route a still-parked view until its security gates exist** — recorded per file
   in the inventory (e.g. `tenants/webhooks.py` still has no SSRF egress guard). Where a gate
   *was* added, routing followed: `template_views`' test-send gained the DNC/`SuppressedNumber`
   check and is now routed.
2. **Do not create fake/stub models** to satisfy a parked import — the one remaining
   quarantined module (`campaign_views`) waits for its real `Campaign`/`CampaignStep`/
   `LeadEnrollment` models. (`AgentPrompt`, `SystemLog`, `MessageTemplate`, `TenantInvite`,
   `TenantWebhook` have since landed properly.)
3. **Do not delete parked code casually** — dispositions and target phases are recorded;
   removal or adoption is a per-phase decision, not cleanup.
4. When a subsystem is adopted, also delete its `backend/.coveragerc` omission so the
   coverage gate starts counting it. **This still lags** — the nine now-ADOPTED modules
   remain in the omit list and are due to be removed.

Subsystem-level status tags (WORKING / PARKED / …) live in
[ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md).
