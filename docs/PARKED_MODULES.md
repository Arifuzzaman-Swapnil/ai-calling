# Parked Modules — the short version (Phase 1H)

- **As of:** 2026-07-18, `integrate/phase1b-merge` @ `fc72893`.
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
conf or routed module imports any of it) and excluded from the CI coverage gate
(`backend/.coveragerc`).

## The shape of the inventory (32 entries)

- **23 ADOPT_IN_LATER_PHASE** — wanted, with a target phase (e.g. `voice/realtime.py` →
  Phase 3; the eval-harness extras → Phase 2; dashboards/billing/onboarding → later).
- **7 QUARANTINE** — currently *cannot* work: each fails at import on a model that does
  not exist on this tree (`AgentPrompt`, `TenantInvite`, `Campaign*`, `MessageTemplate`,
  `SystemLog`, `TenantWebhook`). They stay quarantined until their phase implements the
  models properly.
- **2 REFERENCE_ONLY** — kept as design input, not for adoption as-is (notably
  `crm/tasks_analysis.py`, the fork's side of the CallAnalysis conflict — see
  [repository/CALL_ANALYSIS_RECONCILIATION.md](repository/CALL_ANALYSIS_RECONCILIATION.md)).

Notable specifics:

- **Runnable today (the exception):** the offline eval harness — `voice/eval/*` +
  `manage.py eval_agent` — imports clean, is a registered command, and has a committed
  baseline in `backend/eval_results/`. Only its model-backed extras (`--prompt-id`
  pinning, DB-persisted runs) are deferred to Phase 2; they degrade gracefully today.
- **`voice/realtime.py`** (speech-to-speech) is parked, not routed, and its Settings UI
  option was removed (`4c8d2c5`). It is *in this repository* — older docs saying it
  "lives in a separate repo" meant the fork, which has since been merged in.
- **Four frontend pages** (LeadsBin, LiveCalls, Logs, Prompts) were removed rather than
  parked; they are recoverable intact from `ac73cd0`
  (`git show ac73cd0:frontend/src/pages/<Name>.tsx`).
- **Deployment artifacts** (`backend/Dockerfile`, `docker-compose.yml`,
  `nginx/nginx.conf`) are parked too — present but not CI-exercised and not
  production-ready.

## Ground rules (unchanged from Phase 1)

1. **Do not route a parked view** — several are missing security gates the live system
   guarantees (recorded per file in the inventory: e.g. `template_views`' test-send has
   no DNC/suppression check; `tenants/webhooks.py` has no SSRF egress guard).
2. **Do not create fake/stub models** to satisfy a parked import — quarantined modules
   wait for their real phase (`AgentPrompt` and friends are Phase 2+ work).
3. **Do not delete parked code casually** — dispositions and target phases are recorded;
   removal or adoption is a per-phase decision, not cleanup.
4. When a subsystem is adopted, also delete its `backend/.coveragerc` omission so the
   coverage gate starts counting it.

Subsystem-level status tags (WORKING / PARKED / …) live in
[ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md).
