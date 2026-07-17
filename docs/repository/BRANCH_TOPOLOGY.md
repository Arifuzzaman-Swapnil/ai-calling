# Branch topology

- **As of:** 2026-07-18, `integrate/phase1b-merge` @ `fc72893` (clean working tree)
- **Verified with:** `git log --oneline --graph`, `git rev-parse`, `git merge-base
  --is-ancestor`, `git ls-remote origin|new_origin` (live remote tips queried
  2026-07-18)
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
* fc72893  port: wire the offline eval harness against swapnil's agent
|             <- integrate/phase1b-merge (local, AUTHORITATIVE)
|             <- new_origin/integrate/phase1b-merge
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

### Our integration line, `ac73cd0..fc72893` (4 commits, oldest first)

```text
4c8d2c5 fix: remove the Speech-to-Speech (Realtime) option from Settings
23bd30d Merge remote-tracking branch 'origin/merge/phase1b' into integrate/phase1b-merge
7440035 port: scheduling respects synced Google Calendar (no double-booking)
fc72893 port: wire the offline eval harness against swapnil's agent   <- AUTHORITATIVE TIP
```

## Branch reference table (live-verified 2026-07-18)

| Ref | Short SHA | Full SHA | Note |
|---|---|---|---|
| `integrate/phase1b-merge` (local) | `fc72893` | `fc728935f200a65776ed6543adb872b44d7474c0` | **Authoritative** (ADR-001); tracks `new_origin` |
| `new_origin/integrate/phase1b-merge` | `fc72893` | same | up to date with local |
| `origin/main` | `874e637` | `874e63778ab88d5fb166f6573940221c1d78cce7` | Phase 0 only; promotion target after 1J |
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

**Caveat — `swapnil/v1.2` has two "tips":** the published branch ref on GitHub
(and the local remote-tracking ref) is `ae34001`; the reconciliation merge's
first parent is `81327dc`, two commits ahead (`e9c9551`, `81327dc`). Those two
commits reached `origin` only as ancestors of `merge/phase1b` — the
`swapnil/v1.2` branch ref itself was never advanced. When this repo's docs say
"`swapnil/v1.2` = `81327dc`", they mean the v1.2 **line head** that `f9e95bd`
merged, not the published branch ref.

## Ancestry facts (each checked with `git merge-base --is-ancestor`)

- `c6625ba` -> `3545168` -> both lines. `3545168` = `git merge-base 81327dc ac73cd0`.
- `874e637` (main) **is** an ancestor of `81327dc` (v1.2 line) and therefore of `fc72893`.
- `874e637` is **not** an ancestor of `ac73cd0` — the fork branched at `3545168`, before main's PR #1.
- `ae34001` is an ancestor of `81327dc`; `a8131c5` (v-1.1) is an ancestor of neither `874e637` nor the mainline.
- Everything reachable from `origin/merge/phase1b` (`511ce49`) and from the fork tip (`ac73cd0`) is contained in `fc72893`.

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

## State snapshot at `fc72893`

- Working tree clean; no untracked `.coverage` / `db.sqlite3` / `.env`
  (`.gitignore` covers them; `backend/.env.example` exists).
- Migration leaves: `crm/0016_calllog_prompt_version_calllog_trace_callanalysis`,
  `tenants/0006_tenantconfig_recording_disclosure` (sole leaves per app).
- Tests: 199/200 — the 1 error is a Python-3.14/Django template
  `Context.__copy__` environment issue, not a code defect.
- Speech-to-Speech (Realtime) option absent from Settings (verified by grep;
  removed in `4c8d2c5`, and swapnil's merged Settings never contained it).
