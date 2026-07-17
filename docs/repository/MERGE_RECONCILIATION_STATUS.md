# Merge reconciliation status

- **As of:** 2026-07-18, `integrate/phase1b-merge` @ `fc72893`
- **Scope:** what the fork reconciliation adopted, parked, and removed; the two
  merges involved; our two ports on top. Exact SHAs and filenames only — see
  `BRANCH_TOPOLOGY.md` for the full graph and `docs/adr/ADR-001-authoritative-branch.md`
  for policy.
- Per-file dispositions (adopt/quarantine/reference-only, risks, target phases)
  are workstream 1B's `PARKED_MODULE_INVENTORY.yaml`/`.md`; this document
  records the factual state the inventory classifies.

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

## Parked (in-tree, from the fork, not routed)

54 files, +7575 insertions, all introduced by `f9e95bd`. None is imported by
runtime code or reachable from any URL route, with the single exception noted
under "Our two ports" (the eval harness is now a runnable *dev tool*, still not
routed).

**Backend source (33 files):**

| Area | Files |
|---|---|
| Parked API views | `backend/api/billing.py`, `backend/api/dashboard_views.py`, `backend/api/log_views.py` |
| Parked tenant views | `backend/tenants/{campaign,onboarding,prompt,team,template}_views.py` |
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

**Known constraints on the parked code** (why it is parked, not routed):
`voice/realtime.py` imports `from voice import agent, state, tenancy, tools` —
those modules are now v1.2's implementations, so it needs a real port;
`tenants/prompt_views.py` and `crm/management/commands/migrate_prompts.py` need
the fork's `AgentPrompt` model, whose migration was removed (below); the fork's
`CallAnalysis` design (ai_score/hallucination fields, `crm/tasks_analysis.py`)
differs from the adopted `crm/0016` `CallAnalysis` (rules/score/flags) and must
be reconciled before adoption. Do not route parked views and do not create
stand-in models to satisfy their imports.

## Removed by the reconciliation (all recoverable from `ac73cd0`)

### The 15 fork migrations (exact filenames)

Both forks shared migration history through `crm/0009` + `tenants/0003` (from
the common ancestor `3545168`), then each added its own continuations. Applying
both sets is impossible — **both forks' `tenants/0004` add
`telnyx_tts_voice` to `tenantconfig`**, and `makemigrations --merge` cannot fix
a duplicate-column collision. The fork's continuations were therefore removed;
swapnil's numbering is canonical, and the sole leaves are
`crm/0016_calllog_prompt_version_calllog_trace_callanalysis` +
`tenants/0006_tenantconfig_recording_disclosure` (verified against the working
tree).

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

Consequence: the fork-only models these migrations created (`AgentPrompt`,
`EvalRun`, `EvalResult`, `SystemLog`, lead soft-delete fields, `voice_mode`,
etc.) **do not exist in the authoritative schema**. Parked code that imports
them stays parked until a future phase re-introduces the models deliberately
(Phase 2 per the Phase 1 plan).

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
   runs) is deferred to Phase 2.

## Not delivered yet (deliberately deferred, with owners in the Phase 1 plan)

- **Realtime voice** (`voice/realtime.py`): parked, unrouted, needs porting to
  v1.2's `voice.agent/state/tools` — Phase 3, after revisiting intent.
- **`AgentPrompt`/`EvalRun`/`EvalResult` models**: absent; `prompt_views.py`,
  `migrate_prompts.py`, and `--prompt-id` pinning are non-functional until
  Phase 2.
- **CallAnalysis reconciliation**: one model exists (v1.2's, from `crm/0016`);
  the field/behavior diff against the fork design is workstream 1C's
  `CALL_ANALYSIS_RECONCILIATION.md`. No second model will be created.
- **Doc drift repair** (e.g. `docs/FEATURE_MATRIX.md`'s claims that
  CallAnalysis/`tasks_analysis.py` "never existed" and that Realtime "lives in a
  separate repo" — both existed in the fork, which *is* that repo): workstream 1H.

## Verification snapshot at `fc72893`

- `git status` clean; branch pushed (`new_origin/integrate/phase1b-merge` =
  `fc72893`, live-verified 2026-07-18).
- Migration leaves: `crm/0016`, `tenants/0006`; `makemigrations --check` clean.
- Tests: **199/200** — the single error is a Python-3.14/Django template
  `Context.__copy__` environment issue, not a code defect (workstream 1E
  records the Python-version pin decision).
- Security behavior floor from `fe015b3` intact (its regression tests are part
  of the 199 passing).
