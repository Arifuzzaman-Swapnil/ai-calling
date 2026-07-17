# ADR-001: `integrate/phase1b-merge` is the authoritative branch

- **Status:** Accepted
- **Date:** 2026-07-18
- **Phase:** Phase 1 — Repository Stabilization (workstream 1A)
- **Companion documents:** `docs/repository/BRANCH_TOPOLOGY.md` (exact commit graph),
  `docs/repository/MERGE_RECONCILIATION_STATUS.md` (what the merge adopted, parked, and removed)

## Context

This codebase lived in two repositories that diverged on 2026-07-09 at commit
`3545168` (`Add built-in scheduler, Google Calendar sync, and no-answer lifecycle`,
the tip of `swapnil/v-1.0`) and then independently reimplemented the same
subsystems:

| Line | Repository | Commits after `3545168` | Head of the line |
|---|---|---|---|
| swapnil trunk (`swapnil/v1.2`) | `origin` = `github.com/Arifuzzaman-Swapnil/ai-calling` | 16 (58 files, +7221/−251) | `81327dc` |
| fbnayem fork (`feat/voice-agent-phase1b-complete`) | `new_origin` = `github.com/fbnayem/at_ai_calling` | 27 (137 files, +13108/−463) | `ac73cd0` |

Swapnil reconciled the fork into his trunk at merge commit `f9e95bd`
(2026-07-17, on `origin/merge/phase1b`): the v1.2 tree won every overlap, the
fork's 54 unique files (+7575 lines) were parked in-tree, and the fork's 15
migrations, 3 test packages, and 4 frontend pages were removed (details in
`MERGE_RECONCILIATION_STATUS.md`). Two more commits followed on that branch: the
live-audit security bugfix `fe015b3` and the CI/coverage-gate commit `511ce49`
(the branch tip).

We then built **`integrate/phase1b-merge`**: starting from the fork tip
`ac73cd0`, we removed the Speech-to-Speech option (`4c8d2c5`), merged
`origin/merge/phase1b` at `23bd30d` — resolving the tree to swapnil's content
plus a 13-line CHANGELOG entry — and ported two fork differentiators on top:
Google-Calendar-aware scheduling (`7440035`) and the wired offline eval harness
(`fc72893`, the current tip). This branch joins both histories and carries the
best verified state of the project: 199/200 tests (the single error is a
Python-3.14/Django template `Context.__copy__` environment issue, not code),
`manage.py check` clean, migration leaves `crm/0016` + `tenants/0006`.

Multiple branches now claim to be "the project". A single declared source of
truth is required before any further stabilization work.

## Decision

**`integrate/phase1b-merge` (currently `fc72893`, pushed to
`new_origin/integrate/phase1b-merge`) is the authoritative branch.** All Phase 1
work lands here. Every other branch is frozen input, historical record, or a
promotion target.

Relation of every other branch to the authoritative branch:

| Branch | SHA | Role from now on |
|---|---|---|
| `origin/main` | `874e637` | **Promotion target, frozen.** Contains Phase 0 only (v-1.0 work + the seven early-v1.2 commits merged by PR #1). Not a development branch. Updated only as described under "Release policy". |
| `origin/swapnil/v1.2` | published ref `ae34001`; line head `81327dc` | **Superseded donor, read-only.** Its full history (through `81327dc`) is an ancestor of the authoritative branch via `f9e95bd`. No new work lands here. Note: the published branch ref on GitHub sits two commits behind the line head; `81327dc` reached `origin` only as an ancestor of `merge/phase1b`. |
| `origin/merge/phase1b` | `511ce49` | **Consumed input, frozen.** Fully contained in the authoritative branch via merge `23bd30d`. Kept as the record of swapnil's reconciliation + bugfix + CI commits. |
| `feat/voice-agent-phase1b-complete` (fbnayem fork tip, local + `new_origin`) | `ac73cd0` | **Historical archive, read-only.** In the authoritative branch's ancestry. Its tree is the recovery source for every file the reconciliation removed or parked: `git show ac73cd0:<path>`. |
| `origin/swapnil/v-1.0` | `3545168` | Historical: the divergence point (merge-base of the two lines). |
| `origin/swapnil/v-1.1` | `a8131c5` | Historical: superseded staging line, **not** an ancestor of the mainline (its content re-landed as `7ee96f4`..`b5f5c14`). |
| Local/`new_origin` `feat/*`, `fix/*`, `docs/ai-artifacts` | various | Historical fork feature branches, already contained in (or superseded by) `ac73cd0`'s history. Read-only. |

### Merge policy (during Phase 1)

1. All changes land on `integrate/phase1b-merge` as **bounded, per-workstream
   commits** (one workstream = one commit), verified before commit
   (`manage.py check`, compile checks, targeted tests; full suite + coverage
   gate per the Phase 1 verification list).
2. No direct commits or pushes to `main`, `swapnil/v1.2`, `merge/phase1b`, or
   any historical fork branch.
3. Work from other contributors is taken **only** as a reviewed merge into
   `integrate/phase1b-merge`, with the existing test suite as a hard floor and
   the security/behavior invariants below preserved.
4. Behavior floor (regression-blocking, from `fe015b3` and the fork
   reconciliation): the six `fn_*` endpoints authenticate via
   `@authentication_classes([])` + `verify_function_token` (auth runs before
   permissions — `AllowAny` alone is insufficient); `voice/twiml_safe.py` is the
   single shared safe TwiML renderer; `_int_param` guards malformed integers;
   tenant isolation, DNC suppression, consent handling, SlotHold confirmation,
   and double-book prevention are never weakened.

### Release policy

- **`main` is updated only after Phase 1J certification** — the
  `PHASE_1_STABILIZATION_COMPLETION_REPORT.md` decision is PASS (or
  PASS_WITH_DOCUMENTED_DEFERRED_RISKS with sign-off).
- Promotion is a merge (or fast-forward where possible) of
  `integrate/phase1b-merge` into `main`, tagged with the certified SHA. No
  cherry-picked partial promotions.
- Until that promotion, anything deployed or demonstrated is built from
  `integrate/phase1b-merge` at an identified SHA, never "latest `main`".

### Hotfix policy

- **Before promotion:** hotfixes are normal commits on
  `integrate/phase1b-merge` (branch `hotfix/<topic>` off it if review is
  needed, merge back). There is no separately deployed `main` to patch.
- **After promotion:** hotfix branches are cut from `main`, merged to `main`,
  then merged forward into the then-current integration branch in the same
  change so the lines cannot diverge again. A hotfix that exists only on one of
  the two is a defect.
- Every hotfix carries a regression test (the `fe015b3` pattern:
  `api/tests/test_function_endpoints.py`, `test_input_validation.py`).

## Consequences

- One branch answers "what is the project's state": `integrate/phase1b-merge`.
  Docs, CI, and reports reference its SHAs explicitly (no vague "latest").
- `main` remains stale (Phase 0) until 1J certification; consumers of `main`
  must not treat it as current until then. This is deliberate.
- The fork's removed/parked material stays recoverable forever through the
  archived `ac73cd0`; nothing is lost by freezing the fork branches.
- Re-merging from the frozen donors is prohibited, which prevents the
  duplicate-migration and duplicate-`CallAnalysis` failure modes documented in
  `MERGE_RECONCILIATION_STATUS.md` from recurring.
- The two-remote situation (`origin` = swapnil's repo, `new_origin` = fbnayem's
  fork, where the authoritative branch currently lives) is acceptable during
  Phase 1; consolidating hosting is a post-certification decision.
