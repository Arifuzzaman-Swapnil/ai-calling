# Last Day Changes — 2026-07-17

**Branch:** `merge/phase1b` · **Base:** `swapnil/v1.2` (`81327dc`)
**Commits:** 3 (`f9e95bd` → `fe015b3` → `511ce49`)

---

## TL;DR

Three commits landed: a **fork-reconciliation merge** (parks code, changes no runtime
behaviour), a **4-bug fix** from a live curl audit (the only behavioural change — makes 6
endpoints work + closes an injection hole), and **CI hardening** (SQLite → Postgres, coverage
gate). Tests went **171 → 200 (all green)**; coverage gate set at **68%** (measured 69%).

---

## 1. Merge — `f9e95bd`
*Merge `fbnayem/at_ai_calling@feat/voice-agent-phase1b-complete` into `swapnil/v1.2`*

Joins a diverged sibling repo's 27-commit history into ours.

- **54 new files parked in-tree, none wired up** — 0 of 9 view modules routed. No file of
  ours was modified; nothing deleted from our side.
- Conflicts resolved **to ours**; ~28 textually-clean-but-semantically-broken files reset to
  v1.2; their 15 migrations, test packages, and 4 frontend pages removed (duplicate-column
  collision + build breakage).
- Brings in the real prizes as **inert source**: `voice/realtime.py` (speech-to-speech),
  `voice/eval/*` harness, plus billing / logs / team / onboarding / prompt views, Docker/nginx
  infra, and ~19 docs.
- **Blocked by the missing `AgentPrompt` model** — `prompt_views.py`, `migrate_prompts`, and
  `eval_agent --prompt` ImportError until it's ported.
- Adds **no working feature today** — everything is parked for incremental porting.

## 2. Four API bugs — `fe015b3`
*8 files, +547 / −28. Tests 171 → 200 (+29), each verified RED before the fix.*

| # | Bug | Severity | Fix |
|---|-----|----------|-----|
| 1 | `/api/functions/*` unauthenticatable — every Retell call 401'd (JWT auth claimed the `Bearer` scheme before the view ran) | **Critical** — 6 dead endpoints | `@authentication_classes([])` on all 6 `fn_*` views (ordering below `@api_view` is load-bearing) |
| 2 | TeXML/TwiML injection via unsanitized `voice` param on a public unsigned endpoint | **High** — attacker markup in carrier-executed doc | New shared `voice/twiml_safe.py`; also fixed raw `provider`, `&`-in-greeting, render-time voice allowlist |
| 3 | Unguarded `int()` → HTTP 500 on `?days`/`?limit`/`?lead_id` (+ `days` overflow) | **Medium** | `_int_param` helper clamps before use; `/availability` falls back to default |
| 4 | `header_row="0"` silently stored (truthy string) → sheet's *last* row read as header | **Medium** — silent data corruption | Validated `1..1000`, returns **400** (persisted config, not a read filter) |

**New tests:** `test_function_endpoints.py`, `test_input_validation.py`, `test_pipeline.py`.

⚠️ **Ship notes:** Fix 1 makes 6 endpoints live for the first time — `fn_appointment_booking`
has no idempotency (retries double-send SMS+email) and `FUNCTION_TOKEN` is a single unscoped
global secret. Confirm `RETELL_FUNCTION_TOKEN` is real before these are reachable. The Django
API and FastAPI relay **must ship together** (TeXML fix spans both).

## 3. CI hardening — `511ce49`
*6 files, +4,619 / −5.*

- **SQLite → Postgres 16** in CI. This matters: `select_for_update` is a **no-op on SQLite**,
  so the double-booking concurrency guards (`SlotHoldConfirmationGateTests`,
  `RaceSafeRescheduleTests`) were never truly verified until now.
- **Dropped the app-label denylist** — `test api crm tenants` silently excluded `voice/`;
  discovery now walks the whole project. Added `--shuffle` to surface inter-test coupling.
- **First-ever coverage gate:** `coverage report --fail-under=68` (measured **69%**), plus
  `coverage==7.6.1` and `.coveragerc`.
- Also committed progress docs (`PROJECT_PROGRESS_REPORT_FULL.md`, `TODAY_CHANGES_2026-07-15.md`)
  and gitignored the binary `.coverage` DB.

---

## Status at a glance

| Dimension | State |
|---|---|
| Test suite | **200 passing** (was 171) |
| Runtime behaviour changed | Bugfix only — 6 endpoints + 2 TwiML renderers + 2 input paths |
| Merged modules wired up | **0 of 9** (parked) |
| Coverage gate | 68% floor, 69% measured |
| CI database | Now Postgres 16 (was SQLite) |

## Top follow-ups
1. Port `voice/realtime.py` against our `agent`/`state`/`tenancy`/`tools`, add relay route.
2. Add `AgentPrompt` model → unblocks `prompt_views`, `migrate_prompts`, `eval_agent`.
3. Reconcile the two `CallAnalysis` designs before wiring `tasks_analysis.py`.
4. Correct `docs/FEATURE_MATRIX.md:17-18` (claims Realtime/`CallAnalysis` "never existed").

> Full detail for commits 1–2 is in [CHANGES_merge_phase1b.md](CHANGES_merge_phase1b.md).
