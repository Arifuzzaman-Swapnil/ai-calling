# Branch topology

- **As of:** 2026-07-19, `integrate/phase1b-merge` @ `cdd134b` (clean working tree).
  `fc72893` was the Phase 1 starting baseline; `0c7fece` the Phase 1 certification
  point; the branch has since advanced through post-certification restoration
  Waves 1–4 + a recording rewrite to `cdd134b`.
- **Verified with:** `git log --oneline --graph`, `git rev-parse`, `git merge-base
  --is-ancestor`, `git for-each-ref` on the remote-tracking refs (queried
  2026-07-19)
- Every SHA below is exact. If a statement here disagrees with `git`, `git` wins —
  then fix this file.

## Remotes

| Remote | URL | Role |
|---|---|---|
| `origin` | `https://github.com/Arifuzzaman-Swapnil/ai-calling.git` | swapnil's repository (`origin/HEAD` -> `origin/main`) |
| `new_origin` | `https://github.com/fbnayem/at_ai_calling.git` | fbnayem's fork; hosts the authoritative branch |

## Commit graph

Abbreviated to the anchor commits; the two divergent lines are listed in full in
the next section. Time flows upward.

```text
* cdd134b  fix: capture Telnyx call recordings via the native Recordings API
|             <- integrate/phase1b-merge (local, AUTHORITATIVE)
|             <- new_origin/integrate/phase1b-merge
:             (... 20 post-certification restoration commits: Waves 1-4 +
:                 recording rewrite, de74b91..cdd134b — see "Our integration line" ...)
* ae09d91  docs: Phase 1 stabilization completion report (1J) — PASS_WITH_DOCUMENTED_DEFERRED_RISKS
:             (... 8 Phase 1 workstream commits 13701e3..0c7fece, 1A..1I ...)
* 0c7fece  chore(1I): Makefile + complete .env.example + requirements note
|             <- Phase 1 CERTIFIED baseline (End SHA of the completion report)
* fc72893  port: wire the offline eval harness against swapnil's agent
|             <- Phase 1 START baseline (fork-pull + our two ports)
* 7440035  port: scheduling respects synced Google Calendar (no double-booking)
*   23bd30d  Merge 'origin/merge/phase1b' into integrate/phase1b-merge
|\            (parents: 4c8d2c5 + 511ce49; tree = 511ce49's tree + 13-line docs/CHANGELOG.md entry)
| * 511ce49  Add CI coverage gate config, progress reports; keep the 68% gate green post-merge
| |             <- origin/merge/phase1b (tip, verified live)
| * fe015b3  Fix 4 API bugs found by a live curl audit: fn_* auth, TeXML injection, unguarded int()
| |             (the security bugfix; regression-blocking)
| *   f9e95bd  Merge fbnayem/at_ai_calling@feat/voice-agent-phase1b-complete into swapnil/v1.2
| |\            (parents: 81327dc + ac73cd0; the fork reconciliation — see MERGE_RECONCILIATION_STATUS.md)
| * | 81327dc  Add manual QA test guide for Phases 0-6      <- head of the swapnil/v1.2 LINE at merge time
| * | e9c9551  Add Phase 7 verified feature matrix
| * | ae34001  Add Phase 6 Telnyx SMS delivery              <- published origin/swapnil/v1.2 branch REF (live)
| * | dc1dfa2  Add Phase 5 observability, call-quality evaluation, privacy, CI
| * | fa3556a  Add Phase 4 recording hardening, lead lifecycle, disposition messaging
| * | 0de414e  Add Phase 3 structured tool contract and operational call tools
| * | 6665304  Add Phase 2 scheduling and conversation accuracy
| * | 0418757  Add Phase 1 P0 hardening: tenant isolation, live-call state, job queue
| * |   874e637  Merge pull request #1 from Arifuzzaman-Swapnil/swapnil/v1.2
| |\ \            <- origin/main (Phase 0 only; parents: c6625ba + b5f5c14)
| | * | b5f5c14  Add lead deletion API with audit log
| | * | dd3f00e  Add real-carrier voice previews and Telnyx voice catalog
| | * | 88cfb09  Add post-call recap SMS with AI summary
| | * | d4c8629  Add business-timezone scheduling and dual-zone spoken times
| | * | 02647db  fix: add missing CallLog.direction field to frontend types
| | * | 64730b5  Add direction-aware agent and live-call stale-sweep protection
| | * | 7ee96f4  Add call recording/playback (Twilio + Telnyx)
* | | | 4c8d2c5  fix: remove the Speech-to-Speech (Realtime) option from Settings
| |_|/            (our pre-merge commit on the fork line)
|/| |
* | | ac73cd0  feat: committed N=5 eval baseline + returning-caller judge-context fix
. . |             <- feat/voice-agent-phase1b-complete (fork tip, local + new_origin)
. . |             (... 27 fork commits, listed below ...)
* | | 455638d  fix: telephony configuration, missing imports, calling window, LiveCalls page
|/  /
* | 3545168  Add built-in scheduler, Google Calendar sync, and no-answer lifecycle
|/              <- origin/swapnil/v-1.0 = THE DIVERGENCE POINT (2026-07-09)
|               (= git merge-base 81327dc ac73cd0; also ancestor of 7ee96f4..b5f5c14)
* c6625ba  first commit (2026-07-08, repository root)
```

Off-graph: `origin/swapnil/v-1.1` = `a8131c5` (2026-07-13) is **not** an
ancestor of `874e637`/`81327dc`/`fc72893` — a superseded staging line whose
content re-landed as `7ee96f4`..`b5f5c14`.

## The two divergent lines (complete)

Divergence point: `3545168` (2026-07-09). `git rev-list --count` confirms 16
commits on swapnil's side, 27 on the fork's side.

### swapnil line, `3545168..81327dc` (16 commits, oldest first)

```text
7ee96f4 Add call recording/playback (Twilio + Telnyx)
64730b5 Add direction-aware agent and live-call stale-sweep protection
02647db fix: add missing CallLog.direction field to frontend types
d4c8629 Add business-timezone scheduling and dual-zone spoken times
88cfb09 Add post-call recap SMS with AI summary and meeting time
dd3f00e Add real-carrier voice previews and Telnyx voice catalog
b5f5c14 Add lead deletion API with audit log and dashboard delete buttons
874e637 Merge pull request #1 from Arifuzzaman-Swapnil/swapnil/v1.2   <- origin/main
0418757 Add Phase 1 P0 hardening: tenant isolation, live-call state, job queue
6665304 Add Phase 2 scheduling and conversation accuracy (P1.1-P1.5)
0de414e Add Phase 3 structured tool contract and operational call tools (P1.8-P1.9)
fa3556a Add Phase 4 recording hardening, lead lifecycle, disposition messaging (P1.10-P1.12)
dc1dfa2 Add Phase 5 observability, call-quality evaluation, privacy, CI (P2)
ae34001 Add Phase 6 Telnyx SMS delivery, coded nudge cap, search-router stub   <- published swapnil/v1.2 ref
e9c9551 Add Phase 7 verified feature matrix and close the demo #5 test gap
81327dc Add manual QA test guide for Phases 0-6 (Bengali, per-case steps/data/expected)   <- v1.2 line head
```

### fbnayem fork line, `3545168..ac73cd0` (27 commits, oldest first)

```text
455638d fix: telephony configuration, missing imports, calling window, and LiveCalls page
5207975 feat: resolve voice relay routing, model upgrades, and prompt tuning
126c39b feat: implement dual-mode openai realtime speech-to-speech API
16f34da docs: add AI architectural and implementation artifacts
db08272 feat: add VAD silence duration customization and graceful tool failure handling
5ab6134 feat: add call recordings and infinite memory context summarizer
20051e6 feat: finish+fix live-agent transfer and add deep post-call lead extraction
1edd12d feat: reliable grounded text-mode voice agent (Telnyx ConversationRelay)
a698d5e feat: thinking-filler, screenshot/text knowledge, lead bin + edit + audit
9c22372 docs: add CHANGELOG documenting the lead-bin / knowledge-upload / voice-filler update
fce621e feat: scheduling accuracy — timezone unification, out-of-zone confirmation, constraint memory
3454046 feat: finish scheduling loop — both-timezone confirmations + resolve_datetime
92c3aac feat: live sales-response framework (grounded, non-pushy, feel-special)
1964a29 feat: offline agent-quality eval harness (manage.py eval_agent)
9dd4bca fix: address the eval harness's first findings (name, DNC, booking)
f82b460 feat: DNC safety net — honor do-not-call at the code level (compliance)
2b3a097 feat: real-call AI scoring fires off-thread + surfaced in the UI
7a7c09a feat: calendar reconciliation sweep (durability for failed Google pushes)
9199e97 feat: question routing — one ordered decision tree for every question
43ef1c5 feat: turn-taking / silence watchdog in the relay (no more dead air)
f662bdd feat: prompt versioning + A/B management (admin UI + API)
5736791 fix: scheduling respects the owner's synced Google Calendar (no double-booking)
8ea031d feat: A/B outcome reporting on real calls (per prompt version)
4cefea9 feat: low-score / hallucination alerting on real calls
70e894a feat: harness v2 — persisted eval runs + run-on-production-model
de00392 feat: eliminate name-on-reaction with a deterministic scrubber
ac73cd0 feat: committed N=5 eval baseline + returning-caller judge-context fix   <- fork tip
```

### Our integration line, `ac73cd0..cdd134b` (first-parent, oldest first)

**(a) Baseline integration, `ac73cd0..fc72893` (4 commits):**

```text
4c8d2c5 fix: remove the Speech-to-Speech (Realtime) option from Settings
23bd30d Merge remote-tracking branch 'origin/merge/phase1b' into integrate/phase1b-merge
7440035 port: scheduling respects synced Google Calendar (no double-booking)
fc72893 port: wire the offline eval harness against swapnil's agent   <- Phase 1 START baseline
```

**(b) Phase 1 stabilization, `fc72893..0c7fece` (8 workstream commits; 1F was
already in `511ce49`, not re-done):**

```text
13701e3 docs(1A): authoritative-branch ADR + branch topology + merge-reconciliation status
d6c2cec docs(1B): parked-module inventory (empirically import-probed)
cbe3df3 chore(1C): import-boundary cleanup + reconciliation/route docs
5277497 feat(1D): read-only audit_tenant_integrity command + migration graph doc
ba7497e refactor(1E): rename test_views.py->sandbox_views.py (discovery landmine) + regression tests
39de9fa fix(1G): fn_appointment_booking idempotency + fail-closed tenant resolution
eceae17 docs(1H): architecture-truth docs + repair stale claims
0c7fece chore(1I): Makefile + complete .env.example + requirements note   <- Phase 1 CERTIFIED baseline
```

**(c) Phase 1J certification + post-certification restoration, `0c7fece..cdd134b`
(1 report + 20 restoration commits — Waves 1-4 + recording rewrite):**

```text
ae09d91 docs: Phase 1 stabilization completion report (1J) — PASS_WITH_DOCUMENTED_DEFERRED_RISKS
de74b91 feat: restore in-app Logs system + per-tenant Telnyx config
10bcaa0 feat: restore voice-agent safety/quality capabilities
3c52080 feat: restore CRM UX features (Wave 2)
b82edec feat: restore dropped data models (Wave 3 foundation)
c999504 feat: route prompt/template/team/onboarding APIs + wire A/B prompt selection (Wave 3)
5fd057b feat: restore Prompts (agent prompt governance) UI (Wave 3)
a9c6205 feat: restore business config + branding (Wave 3)
2b7e658 feat: restore outbound webhooks + Stripe billing (Wave 3)
381ae60 feat: restore KB pasted-text source (Wave 3)
187cde4 fix: Telnyx call recording resolves creds per-tenant
0d46974 feat: redesigned call recording view in Lead detail
4ceb033 feat: speaker-labeled transcript + player controls (call review UX)
1983bd0 feat: cross-lead call recordings browser (Logs -> Calls)
2c14e5c feat: AI call-quality (QA) badge on each call
5c8da8c feat: restore silence/turn-taking watchdog in the relay (Wave 1 final)
e026109 feat: Wave 4 — CallAnalysis reconciliation + live A/B outcomes
3dba387 feat: waveform recording player (wavesurfer.js)
77c63e6 feat: click-to-seek transcript (timestamped turns)
324ad79 test: fix stale _twiml unpackings for the 3-tuple signature
cdd134b fix: capture Telnyx call recordings via the native Recordings API   <- AUTHORITATIVE TIP
```

## Branch reference table (live-verified 2026-07-19)

| Ref | Short SHA | Full SHA | Note |
|---|---|---|---|
| `integrate/phase1b-merge` (local) | `cdd134b` | `cdd134bad48f3edcb874ced451e3e6f7f49c54b3` | **Authoritative** (ADR-001); tracks `new_origin` |
| `new_origin/integrate/phase1b-merge` | `cdd134b` | same | up to date with local |
| `origin/main` | `874e637` | `874e63778ab88d5fb166f6573940221c1d78cce7` | Phase 0 only; promotion target after re-baseline |
| `origin/merge/phase1b` | `511ce49` | `511ce4920b143b38ff4c55d61257124fe8dc7eb4` | swapnil's reconciliation branch tip; fully merged via `23bd30d` |
| `origin/swapnil/v1.2` (published ref) | `ae34001` | `ae3400146fad2c8e6e63e4323623d37c1948118c` | see caveat below |
| swapnil/v1.2 line head (first parent of `f9e95bd`) | `81327dc` | `81327dcfb94c7b2a5e512d2dabbbae4c6a78ba17` | the v1.2 state the reconciliation actually merged |
| `feat/voice-agent-phase1b-complete` (local + `new_origin`) | `ac73cd0` | `ac73cd0223951240d780d57274e39a12bfcdf16b` | fork tip; recovery source for removed/parked files |
| `origin/swapnil/v-1.0` | `3545168` | `3545168a174f8f5d56b86f8691d72bc0c7397b53` | divergence point |
| `origin/swapnil/v-1.1` | `a8131c5` | `a8131c57298d0f2b1280de69af5d3afa1522feb4` | superseded; not in mainline ancestry |
| repository root | `c6625ba` | `c6625bafb5515243fdf2436f49942358d50fc408` | "first commit" |
| Anchor: fork-reconciliation merge | `f9e95bd` | `f9e95bdfb9e10fc66ac2f96968be75bc7b6b67e0` | parents `81327dc` + `ac73cd0` |
| Anchor: security bugfix | `fe015b3` | `fe015b32c0afb8c62f3736bba8e4758a00636094` | fn_* auth, TeXML safety, `_int_param` |
| Anchor: our integrate merge | `23bd30d` | `23bd30dee55cc102b176f92119b890cbf3e59dc8` | parents `4c8d2c5` + `511ce49` |
| Anchor: google-busy port | `7440035` | `7440035ef05db2235fde7b10ffe261c2d6d4ef39` | |
| Anchor: Phase 1 start baseline | `fc72893` | `fc728935f200a65776ed6543adb872b44d7474c0` | eval-harness port; where Phase 1 workstreams began |
| Anchor: Phase 1 certified baseline | `0c7fece` | `0c7fecee6711756104eb3812e7a0bad0ef5170fa` | End SHA of the completion report (1I tip) |
| Anchor: Phase 1J completion report | `ae09d91` | `ae09d915b3f2548edb817362991f30dd55715f51` | `PASS_WITH_DOCUMENTED_DEFERRED_RISKS`; certifies `0c7fece` |

**Caveat — `swapnil/v1.2` has two "tips":** the published branch ref on GitHub
(and the local remote-tracking ref) is `ae34001`; the reconciliation merge's
first parent is `81327dc`, two commits ahead (`e9c9551`, `81327dc`). Those two
commits reached `origin` only as ancestors of `merge/phase1b` — the
`swapnil/v1.2` branch ref itself was never advanced. When this repo's docs say
"`swapnil/v1.2` = `81327dc`", they mean the v1.2 **line head** that `f9e95bd`
merged, not the published branch ref.

## Ancestry facts (each checked with `git merge-base --is-ancestor`)

- `c6625ba` -> `3545168` -> both lines. `3545168` = `git merge-base 81327dc ac73cd0`.
- `874e637` (main) **is** an ancestor of `81327dc` (v1.2 line) and therefore of the tip `cdd134b`.
- `874e637` is **not** an ancestor of `ac73cd0` — the fork branched at `3545168`, before main's PR #1.
- `ae34001` is an ancestor of `81327dc`; `a8131c5` (v-1.1) is an ancestor of neither `874e637` nor the mainline.
- `fc72893` (Phase 1 start), `0c7fece` (Phase 1 certified), and `ae09d91` (1J report) are all ancestors of the tip `cdd134b`, in that order (linear first-parent).
- Everything reachable from `origin/merge/phase1b` (`511ce49`) and from the fork tip (`ac73cd0`) is contained in `cdd134b`.

## Other local/`new_origin` branches

All remaining `feat/*` and `fix/*` branches (`feat/ab-outcome-reporting`,
`feat/agent-quality-eval-harness`, `feat/calendar-reconcile`,
`feat/dnc-safety-net`, `feat/eval-baseline`, `feat/harness-v2-persist`,
`feat/lead-bin-audit-and-knowledge-upload`, `feat/live-sales-response-framework`,
`feat/live-transfer-deep-lead-extraction`, `feat/name-tic-scrubber`,
`feat/openai-realtime-api`, `feat/prompt-tune-eval-findings`,
`feat/prompt-versioning-ui`, `feat/quality-alerting`, `feat/question-routing`,
`feat/real-call-scoring`, `feat/scheduling-accuracy-timezone`,
`feat/scheduling-both-zone-and-relative-dates`, `feat/scheduling-google-busy`,
`feat/turn-taking-silence`, `feat/voice-fixes-and-docs`,
`feat/voice-text-mode-grounding-reliability`, `fix/remove-speech-to-speech-option`,
`fix/telephony-and-live-calls`, `docs/ai-artifacts`, plus a local
`swapnil/v-1.0`) are historical fork-side feature branches whose work is
contained in (or superseded by) `ac73cd0`'s history. Per ADR-001 they are
read-only. `origin/feat/openai-realtime-api` also exists on swapnil's remote.

## State snapshot at `cdd134b`

- Working tree clean; no untracked `.coverage` / `db.sqlite3` / `.env`
  (`.gitignore` covers them; `backend/.env.example` exists).
- Migration leaves: `crm/0019_calllog_transcript_turns`,
  `tenants/0009_knowledgesource_content_tenant_is_agency_and_more` (sole leaves
  per app; verified against the working tree — nothing depends on either). The
  restoration waves added `crm/0017`–`0019` (AgentPrompt/MessageTemplate/EvalRun/
  EvalResult, CallAnalysis AI fields + CallLog.prompt FK, CallLog.transcript_turns)
  and `tenants/0007`–`0009` (SystemLog, telnyx_account_sid, KnowledgeSource.content
  + agency fields).
- Tests: green on the CI gate (68% coverage floor). At the `0c7fece` certification
  baseline the completion report recorded 244/245 passing — the single non-pass is
  the Python-3.14/Django template `Context.__copy__` environment issue, not a code
  defect; it passes on 3.12/3.13. The restoration waves added further tests — see
  the CI run for the exact count at `cdd134b`.
- Speech-to-Speech (Realtime) option absent from Settings (removed in `4c8d2c5`,
  and swapnil's merged Settings never contained it); `voice/realtime.py` remains
  parked/unrouted (Phase 3).
