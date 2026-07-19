# Merge reconciliation status

- **As of:** the `fc72893` baseline; branch now at `cdd134b` (2026-07-19). This
  document records the **reconciliation event** (the two merges and what they
  adopted/parked/removed) at the `fc72893` Phase 1 starting baseline.
- **Scope:** what the fork reconciliation adopted, parked, and removed; the two
  merges involved; our two ports on top. Exact SHAs and filenames only — see
  `BRANCH_TOPOLOGY.md` for the full graph and `docs/adr/ADR-001-authoritative-branch.md`
  for policy.
- Per-file dispositions (adopt/quarantine/reference-only, risks, target phases)
  are workstream 1B's `PARKED_MODULE_INVENTORY.yaml`/`.md`; this document
  records the factual state the inventory classifies.

> **⚠ Post-certification update (2026-07-19).** Phase 1 was certified at
> `0c7fece` (report `ae09d91`, `PASS_WITH_DOCUMENTED_DEFERRED_RISKS`), then
> feature-restoration **Waves 1–4 + a recording rewrite** (`de74b91`..`cdd134b`)
> landed on the same branch. **Much of what is listed below as "parked",
> "removed", or "not delivered yet" has since been restored, routed, or
> reconciled** — the fork-only models were re-introduced under swapnil's
> migration numbering (`crm/0017`, `tenants/0007`–`0009`), the parked API/tenant
> views were routed (Wave 3), and `CallAnalysis` was reconciled into one model
> (Wave 4). Sections below are annotated **[SUPERSEDED …]** where the `fc72893`
> statement no longer holds at `cdd134b`; the current-state truth lives in
> `PARKED_MODULE_INVENTORY.md`, `ROUTE_INVENTORY.md`, and
> `CALL_ANALYSIS_RECONCILIATION.md`. The reconciliation history itself (the two
> merges) is retained as an accurate record of how the tree got here.

## The two merges

### 1. `f9e95bd` — swapnil's fork reconciliation (2026-07-17, on `origin/merge/phase1b`)

`Merge fbnayem/at_ai_calling@feat/voice-agent-phase1b-complete into swapnil/v1.2`
— parents `81327dc` (v1.2 line head) + `ac73cd0` (fork tip). The two repos had
diverged at `3545168` (2026-07-09) and independently reimplemented the same
subsystems: fork 27 commits (137 files, +13108/−463) vs v1.2 16 commits
(58 files, +7221/−251).

**Strategy:** `swapnil/v1.2` is the trunk; its 171 tests are a hard floor. Net
effect: *no file of v1.2 is modified by the merge*; the fork contributes joined
history plus 54 new files (+7575 lines) parked in-tree.

**Verified at `f9e95bd`:** 171 tests OK; `manage.py check` clean;
`makemigrations --check` "No changes detected"; fresh-DB migrate to
`crm.0016`/`tenants.0006` clean; `npm run build` passes.

### 2. `23bd30d` — our integrate merge (2026-07-18, on `integrate/phase1b-merge`)

`Merge remote-tracking branch 'origin/merge/phase1b' into integrate/phase1b-merge`
— parents `4c8d2c5` (fork tip + our Speech-to-Speech Settings removal) +
`511ce49` (`origin/merge/phase1b` tip, which adds `fe015b3` + `511ce49` on top
of `f9e95bd`). **Tree result (verified with `git diff 511ce49 23bd30d`): exactly
swapnil's `511ce49` tree plus a 13-line `docs/CHANGELOG.md` entry.** This keeps
both histories joined while adopting swapnil's reconciled content wholesale;
our differentiators were then re-applied as explicit ports (below), not merge
resolutions.

## Adopted (the runtime)

- **All 22 conflicting files resolved to v1.2 content**, including
  `voice/tools.py`, `voice/agent.py`, `voice/state.py`,
  `crm/services/scheduling.py`, `api/views.py`, `config/settings.py`, frontend
  `client`/pages. `crm/services/datetime_resolver.py` was an add/add conflict —
  both forks wrote it from scratch; v1.2's version won.
- **~28 further auto-merged files were reset to v1.2 content** because the
  textual auto-merge was semantically broken: `crm/models.py` ended up with two
  `class CallAnalysis` definitions, and `tenants/urls.py` imported views whose
  models don't exist in the v1.2 schema.
- **Post-reconciliation v1.2 commits adopted in full:**
  - `fe015b3` — security bugfix from a live curl audit, **regression-blocking
    behavior floor**: the six `fn_*` endpoints use `@authentication_classes([])`
    + `verify_function_token` (DRF runs authentication before permissions, so
    `AllowAny` alone is not enough); `voice/twiml_safe.py` is the single shared
    safe TwiML renderer; `_int_param` guards malformed ints. Regression tests:
    `api/tests/test_function_endpoints.py`, `api/tests/test_input_validation.py`,
    TeXML tests in `test_pipeline.py`, `test_regression_scenarios.py`.
  - `511ce49` — CI: Postgres 16 service, whole-project test discovery,
    `--shuffle`, coverage over `api,crm,tenants,voice` with a 68% gate.

## Parked (in-tree, from the fork, not routed) — at the `fc72893` baseline

> **[SUPERSEDED at `cdd134b`]** This inventory describes the parked state at
> `fc72893`. Restoration Wave 3 (`b82edec`..`381ae60`) has since **routed and
> adopted** several of these: `api/billing.py`, `api/dashboard_views.py`,
> `api/log_views.py` (wired in `backend/api/urls.py`) and
> `tenants/prompt_views.py`, `tenants/onboarding_views.py` (wired in
> `backend/tenants/urls.py`), plus `migrate_prompts` (now functional). See
> `ROUTE_INVENTORY.md`/`PARKED_MODULE_INVENTORY.md` for the current per-file
> disposition. The list below is retained as the merge-time record.

54 files, +7575 insertions, all introduced by `f9e95bd`. At the `fc72893`
baseline, none was imported by runtime code or reachable from any URL route,
with the single exception noted under "Our two ports" (the eval harness is now a
runnable *dev tool*, still not routed at `fc72893`).

**Backend source (33 files):**

| Area | Files |
|---|---|
| Parked API views | `backend/api/billing.py`, `backend/api/dashboard_views.py`, `backend/api/log_views.py` — **all ROUTED since Wave 3** (`api/urls.py`) |
| Parked tenant views | `backend/tenants/{campaign,onboarding,prompt,team,template}_views.py` — `onboarding_views`, `prompt_views`, `team_views`, `template_views` **ROUTED since Wave 3** (`tenants/urls.py`) |
| Tenant support modules | `backend/tenants/{fixtures,log_handler,logctx,permissions,webhooks}.py` |
| Tenant commands | `backend/tenants/management/commands/{purge_system_logs,seed_demo_tenants}.py` |
| CRM analysis/support | `backend/crm/tasks_analysis.py`, `backend/crm/services/extract.py`, `backend/crm/utils/tzfmt.py` |
| CRM commands | `backend/crm/management/commands/{eval_agent,migrate_prompts,seed_test_data}.py` |
| Voice | `backend/voice/realtime.py`, `backend/voice/vision.py`, `backend/voice/eval/{__init__,checkers,harness,judge,report,runner,scenarios}.py` |
| Eval data | `backend/eval_results/.gitignore`, `backend/eval_results/baseline_bundled_efd023638d18.json` |
| Misc | `backend/utils/logging.py` |

**Infrastructure (3):** `backend/Dockerfile`, `docker-compose.yml`,
`nginx/nginx.conf` (not used by CI or the documented dev workflow).

**Documentation (18):** `CHANGELOG_REALTIME_API.md`, `CHANGELOG_VOICE_FIXES.md`,
`docs/CHANGELOG.md`, `docs/architecture.md`, `docs/audit_report.md`,
`docs/deep_research_report.md`, `docs/implementation_plan.md`,
`docs/platform_modules_and_recommendations.md`, `docs/qa_checklist.md`,
`docs/runbooks.md`, `docs/task.md`, `docs/walkthrough.md`, and
`docs/business/{customer_onboarding_checklist,help_center,pricing_and_packaging,sales_deck,sales_offer,support_playbook}.md`.

**Known constraints on the parked code, at the `fc72893` baseline** (why it was
parked, not routed): `voice/realtime.py` imports
`from voice import agent, state, tenancy, tools` — those modules are now v1.2's
implementations, so it needs a real port; `tenants/prompt_views.py` and
`crm/management/commands/migrate_prompts.py` need the fork's `AgentPrompt` model,
whose migration was removed (below); the fork's `CallAnalysis` design
(ai_score/hallucination fields, `crm/tasks_analysis.py`) differs from the adopted
`crm/0016` `CallAnalysis` (rules/score/flags) and must be reconciled before
adoption.

> **[SUPERSEDED at `cdd134b`]** Most of these constraints have been resolved:
> `AgentPrompt` was re-introduced under `crm/0017` (Wave 3), so `prompt_views.py`
> is routed and `migrate_prompts` is functional; `CallAnalysis` was **reconciled
> into a single model** carrying both the deterministic fields *and*
> ai_score/hallucination_detected/objection_handling_score/improvement_suggestions
> (`crm/0018`, Wave 4 — `e026109`), populated by `call_evaluator._llm_qa`. Only
> `voice/realtime.py` remains parked/unrouted (Phase 3, intent-dependent).

## Removed by the reconciliation (all recoverable from `ac73cd0`)

### The 15 fork migrations (exact filenames)

Both forks shared migration history through `crm/0009` + `tenants/0003` (from
the common ancestor `3545168`), then each added its own continuations. Applying
both sets is impossible — **both forks' `tenants/0004` add
`telnyx_tts_voice` to `tenantconfig`**, and `makemigrations --merge` cannot fix
a duplicate-column collision. The fork's continuations were therefore removed;
swapnil's numbering is canonical, and at the `fc72893` baseline the sole leaves
were `crm/0016_calllog_prompt_version_calllog_trace_callanalysis` +
`tenants/0006_tenantconfig_recording_disclosure`.

> **[SUPERSEDED at `cdd134b`]** Wave 3 re-introduced the fork-only models as
> **new** migrations under swapnil's canonical numbering, so the leaves have
> since advanced to `crm/0019_calllog_transcript_turns` +
> `tenants/0009_knowledgesource_content_tenant_is_agency_and_more` (new:
> `crm/0017`–`0019`, `tenants/0007`–`0009`). The duplicate-column collision that
> forced the removal does **not** recur, because these are fresh forward
> migrations, not the fork's removed files.

Removed from `backend/crm/migrations/` (3):

```text
0010_alter_calllog_provider_agentprompt_calllog_prompt_and_more.py   (AgentPrompt model + CallLog.prompt FK)
0011_lead_deleted_at_lead_deleted_by_lead_is_deleted.py              (lead soft-delete)
0012_evalrun_evalresult.py                                           (EvalRun/EvalResult models)
```

Removed from `backend/tenants/migrations/` (12):

```text
0004_tenantconfig_telnyx_fields.py            <- collides with v1.2's 0004 (telnyx_tts_voice)
0005_subscription_monthly_email_and_more.py
0006_tenantconfig_voice_mode.py
0007_tenantconfig_vad_silence_ms.py
0008_tenantconfig_telnyx_account_sid.py
0009_systemlog.py
0010_platformsetting_gemini_api_key_and_more.py
0011_remove_platformsetting_gemini_api_key_and_more.py
0012_alter_tenantconfig_agent_name.py
0013_tenantconfig_business_facts.py
0014_knowledgesource_content_alter_knowledgesource_kind.py
0015_enable_ai_scoring_default_on.py
```

Consequence (at `fc72893`): the fork-only models these migrations created
(`AgentPrompt`, `EvalRun`, `EvalResult`, `SystemLog`, lead soft-delete fields,
`voice_mode`, etc.) did **not** exist in the authoritative schema, and parked
code that imported them stayed parked.

> **[SUPERSEDED at `cdd134b`]** Wave 3 (`b82edec`, `c999504`) **re-introduced**
> these models deliberately — `AgentPrompt`, `MessageTemplate`, `EvalRun`,
> `EvalResult` (`crm/0017`) and `SystemLog`, `TenantInvite`, `TenantWebhook`,
> `VoiceSample`, plus `TenantConfig.telnyx_account_sid` and
> `KnowledgeSource.content` (`tenants/0007`–`0009`) — so they now exist in the
> authoritative schema and the dependent views/commands are routed and
> functional. This was the "Phase 2 / future phase" work referenced here,
> brought forward into the post-certification restoration waves.

### Fork test packages (3)

`backend/crm/tests/`, `backend/tenants/tests/`, `backend/voice/tests/` —
removed because CI's whole-project discovery would collect them and they assert
the fork's contracts, not v1.2's.

### Fork frontend pages (4)

`LeadsBin`, `LiveCalls`, `Logs`, `Prompts` — removed because `tsc` compiles
everything under `src/` and they don't build against v1.2's `client.ts`.

### Recovery

Anything removed or superseded is recoverable byte-for-byte from the archived
fork tip:

```bash
git show ac73cd0:<path>            # e.g. git show ac73cd0:backend/crm/tests/test_scoring.py
git show ac73cd0 --stat            # full list of what the fork contained
```

## Our commits on top (the integrate line)

1. **`4c8d2c5`** (pre-merge, on the fork line) — removed the Speech-to-Speech
   (Realtime) option from `frontend/src/pages/Settings.tsx` (−11 lines).
   The merged v1.2 Settings never had the option; verified absent at `fc72893`
   by grep. This records the product decision that the Realtime mode is not
   offered, which matters for any future adoption of `voice/realtime.py`
   (revisit intent first — Phase 3 pointer in the plan).

2. **`7440035` — port: google-busy** (from fork commit `5736791`). Adds
   `_google_intervals` to `backend/crm/services/scheduling.py` (+21/−1):
   availability and slot computation subtract busy intervals from the tenant's
   synced Google Calendar, **strengthening double-book prevention** (existing
   SlotHold/appointment behavior unchanged). Tests:
   `backend/api/tests/test_scheduling_google.py` (new, 67 lines, 4/4 passing).

3. **`fc72893` — port: wire the offline eval harness** against swapnil's agent.
   Edits `backend/crm/management/commands/eval_agent.py`,
   `backend/voice/eval/{checkers,harness,report}.py`. Status change: the parked
   harness became a **runnable developer tool** (`manage.py eval_agent`) that
   exercises the adopted v1.2 agent. It is not routed, and it **degrades
   gracefully without the removed `AgentPrompt`/`EvalRun` models**: with no pin
   it evals the bundled prompt without touching `AgentPrompt`; a
   `--prompt-id`/`--prompt-name` pin raises a clear `CommandError` ("needs the
   AgentPrompt model, which isn't present on this branch yet") instead of
   crashing on import. Results persist to `backend/eval_results/` JSON, not the
   DB. Full harness adoption (models, `--prompt-id` A/B pinning, DB-persisted
   runs) is deferred to Phase 2. **[SUPERSEDED at `cdd134b`]** — `AgentPrompt`,
   `EvalRun`, and `EvalResult` were re-introduced in Wave 3 (`crm/0017`), so the
   pin path no longer degrades to a `CommandError`; A/B prompt selection is wired
   in `voice/agent.select_active_prompt` with per-version outcome reporting via
   `tenants/prompt_views.prompt_report`.

## Deferred at `fc72893` — now mostly delivered post-certification

The list below was "not delivered yet" at the `fc72893` baseline. Status as of
`cdd134b` (Waves 1–4) is marked inline:

- **Realtime voice** (`voice/realtime.py`): **still deferred.** Parked, unrouted,
  needs porting to v1.2's `voice.agent/state/tools` — Phase 3, after revisiting
  intent (the speech-to-speech Settings option remains removed).
- **`AgentPrompt`/`EvalRun`/`EvalResult` models**: **DELIVERED (Wave 3,
  `crm/0017`).** The models exist; `prompt_views.py` is routed, `migrate_prompts`
  is functional, and A/B prompt selection is wired
  (`voice/agent.select_active_prompt` + `CallLog.prompt` FK).
- **CallAnalysis reconciliation**: **DELIVERED (Wave 4, `crm/0018`,
  `e026109`).** The single `crm.models.CallAnalysis` now carries **both** the
  deterministic fields (rules/score/flags/llm) and
  ai_score/hallucination_detected/objection_handling_score/improvement_suggestions,
  populated by `call_evaluator._llm_qa`. No second model exists — the merge
  happened (see `CALL_ANALYSIS_RECONCILIATION.md`).
- **Doc drift repair** (e.g. `docs/FEATURE_MATRIX.md`'s claims that
  CallAnalysis/`tasks_analysis.py` "never existed" and that Realtime "lives in a
  separate repo" — both existed in the fork, which *is* that repo):
  **DELIVERED (workstream 1H, `eceae17`).**

## Verification snapshot at `cdd134b`

- `git status` clean; branch pushed (`new_origin/integrate/phase1b-merge` =
  `cdd134b`, verified 2026-07-19).
- Migration leaves: `crm/0019_calllog_transcript_turns`,
  `tenants/0009_knowledgesource_content_tenant_is_agency_and_more` (were
  `crm/0016` / `tenants/0006` at the `fc72893` baseline).
- Tests: green on the CI gate (68% coverage floor). At the `0c7fece`
  certification baseline the completion report recorded 244/245 passing — the
  single non-pass is the Python-3.14/Django template `Context.__copy__`
  environment issue, not a code defect (passes on 3.12/3.13). Restoration waves
  added further tests; see the CI run for the exact count at `cdd134b`.
- Security behavior floor from `fe015b3` intact (strengthened by workstream 1G's
  `fn_appointment_booking` idempotency + fail-closed tenant resolution); its
  regression tests remain part of the passing suite.
