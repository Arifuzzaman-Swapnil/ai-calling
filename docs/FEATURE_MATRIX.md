# Verified Feature Matrix

The proof-of-completion deliverable required by the July 13 stakeholder document (P0.1):
every reported item mapped to its commit, tests, and status. All commits live on branch
`swapnil/v1.2` (Phase 0 is merged to `main` via PR #1, merge commit `874e637`; Phases 1–7
are on the branch awaiting a PR).

> **Post-merge note (2026-07-18).** This matrix is the historical proof-of-completion
> record for the pre-merge `swapnil/v1.2` repository; the Phases 1–7 commits have since
> landed on the authoritative branch `integrate/phase1b-merge` via `merge/phase1b`
> (see `adr/ADR-001-authoritative-branch.md`). Three statements below are superseded by
> the fork reconciliation (`f9e95bd`): **(1)** the "separate repository" was the fbnayem
> fork, which has been merged in — Realtime code now *exists here* as the parked, unrouted
> `voice/realtime.py` (P1.6/P1.7 remain unbuilt on any routed path; adoption is Phase 3);
> **(2)** "`CallAnalysis`/`tasks_analysis.py` never existed" was true only of this repo
> pre-merge — the fork's design existed and is parked in-tree as reference (see
> `repository/CALL_ANALYSIS_RECONCILIATION.md`); **(3)** test counts are as of Phase 7 —
> the latest CI run is the source of truth now. Current subsystem status:
> `ARCHITECTURE_CURRENT.md`.

Statuses: **done** (built + automated tests) · **partial** (a scoped slice built, remainder
listed under Remaining work) · **N/A** (does not apply to this repository) ·
**live-verification** (code done; needs a real carrier/bucket/phone to prove).

## Audit corrections (established before any work started)

| Doc claim | Reality found in the repo |
|---|---|
| "July 13 work exists only locally — push it" | It was already committed AND pushed (`a8131c5` on `origin/swapnil/v-1.1`). The real gap: `main` was frozen at the first commit. Fixed by Phase 0's consolidation + PR #1. |
| P0.2: broken field names, missing `CallAnalysis`, tenant leaks in scheduling | None reproduced. Field names were already correct; `CallAnalysis`/`tasks_analysis.py` never existed *in this repository pre-merge* (built fresh in Phase 5; the fork's parked design now lives in-tree — see post-merge note); scheduling queries were already tenant-scoped. The two real P0.2 sub-claims (voice-path tenant scoping, Celery gaps) were folded into P0.3/P0.5. |
| "Dual voice engines (ConversationRelay + OpenAI Realtime)" as existing foundation | No Realtime code existed in this repository pre-merge. The multi-brain runtime (OpenAI + Gemini text brains) ships instead; the fork's `voice/realtime.py` was reviewed and removed (unrouted/unported). P1.6/P1.7 remain N/A. |

## P0 — merge and production blockers

| Item | Status | Commit | Key tests | Notes |
|---|---|---|---|---|
| P0.1 Repo sync + proof of completion | **done** | PR #1 (`874e637`); this file | fresh-DB migrate + full suite in CI | 8 reviewable commits, foundation → lead lifecycle; this matrix completes the deliverable |
| P0.2 Runtime defects / schema mismatches | **done** (see corrections) | — | `Scenario09…`, `CallEvaluatorTests` | Nothing to "restore"; the real fraction landed in P0.3/P0.5. Startup guard for missing migrations: covered by CI's `makemigrations --check` + fresh migrate, not a boot-time check |
| P0.3 Tenant authorization + tool security | **done** | `0418757` | `VoiceToolTenantIsolationTests`, `ToolValidationTests`, `BookingErrorCodeTests` | tenant-scoped `get_lead`/postcall/webhook; pydantic arg schemas; typed error codes; audit on booking/reschedule |
| P0.4 Live-call state / stale-sweep | **done** | `0418757` | `LiveCallHeartbeatTests`, `test_live_call_not_swept` | Heartbeat on every event; tiered exact-key/lead-id matching (deliberate deviation: pure `(provider, call_id)` keying would break Telnyx's dual-id quirk); webhook status is final authority |
| P0.5 Job-queue enforcement | **done** | `0418757` | `CeleryDispatchTests`, `CeleryProductionGuardTests`, `HealthWorkersTests` | prod boot guard; real `.delay()` dispatch; recording fetch on Celery; `/api/health/workers`; Beat schedule |

## P1 — scheduling, conversation, tools, deepening

| Item | Status | Commit | Key tests | Notes |
|---|---|---|---|---|
| P1.1 Business/caller/UTC datetime resolver | **done** | `6665304` | `DatetimeResolverTests`, `BusinessTimezoneTests` | source/confidence tracking; spoken zone names ("Eastern Time", never bare offsets); DST-stable (`test_spoken_zone_name_stable_across_dst`) |
| P1.2 Persistent scheduling preferences | **done** | `6665304` | `SchedulingPreferenceToolTests`, `Scenario02…` | exclude/restore weekdays, periods, time bounds, caller tz — threaded into every `get_slots` call |
| P1.3 Hold → read-back → finalize gate | **done** | `6665304` | `SlotHoldConfirmationGateTests`, `Scenario04…` | `SlotHold` model (crm/0013); expiry; one active hold per lead; conflict authority stays in `create_booking`'s transactional lock |
| P1.4 Per-tenant scheduling policy + safe reschedule | **done** | `6665304` | `TenantSchedulingPolicyTests`, `RaceSafeRescheduleTests` | workdays/notice/window/step/buffers/durations/holidays on TenantConfig (tenants/0005); reschedule now atomic + self-conflict-safe |
| P1.5 Ambiguous-date + repair | **done** | `6665304` | `Scenario03…`, `PromptBookingFlowTests`, `Scenario05…` | `validate_date_string` code gate; prompt repair section; bonus fix: prompt referenced 3 nonexistent Retell-era tool names — now regression-tested against `OPENAI_TOOLS` |
| P1.6 Realtime modernization | **N/A** | — | — | No Realtime code in the repo; superseded by the multi-brain (OpenAI + Gemini) text runtime. The fork's `voice/realtime.py` was reviewed and removed (unrouted/unported). |
| P1.7 Realtime interruption/lifecycle | **N/A** (text-mode barge-in IS covered) | `dc1dfa2`/Phase 7 | `ApplyInterruptTests`, `Scenario05…` | ConversationRelay text-mode interrupt repair tested; Realtime itself out of scope |
| P1.8 Structured, idempotent tool contract | **done** | `0de414e` | `StructuredToolContractTests` | `ToolResult` {status, code, user_message, data}; per-`tool_call_id` replay cache (proved by Consent-row counting); latency logged + traced |
| P1.9 Missing operational tools | **done** | `0de414e` | `OperationalToolTests`, `HandoffTwimlTests`, `Scenario12…` | all six tools; `pending_end` + `<Connect action>`/`/voice/action` Dial-or-Hangup plumbing; transfer never claimed without a configured number |
| P1.10 Recording hardening | **done** (S3 = live-verification) | `fa3556a` | `RecordingHardeningTests`, `Scenario08…` | dedup guard, size/MIME caps, sha256, daily retention task, HTTP Range playback; S3 config env-gated, unproven against a real bucket |
| P1.11 Archive / restore / purge + suppression | **done** | `fa3556a` | `TenantLeadDeleteTests`, `LeadPurgeSuppressionTests`, `Scenario10…` | Delete=archive; typed-confirmation purge writes `SuppressedNumber` first; re-imported purged number is born DNC |
| P1.12 Disposition-routed messaging | **done** | `fa3556a` + `ae34001` | `DispositionRoutingTests`, `SmsQuietHoursAndIdempotencyTests`, `SmsStatusWebhookTests`, `TelnyxSmsStatusWebhookTests` | real disposition derivation (fixed the DNC status-stomp bug); quiet hours; send dedup; Twilio + Telnyx delivery webhooks via one shared helper |

## P2 — intelligence, quality, scale

| Item | Status | Commit | Key tests | Notes |
|---|---|---|---|---|
| P2.1 Question router / verified answers | **partial** | `ae34001` | `SearchRouterStubTests` | KB-first routing + `lookup_current_info` behind a pluggable `web_search` seam that answers honestly when unconfigured; a real search provider is not chosen/wired |
| P2.2 Conversation planner / adaptive style | **partial** | `ae34001` | `NudgeCapTests` | the one codeable rule (one-nudge cap) is hard-enforced via `note_hesitation`; tone/pacing/framing remain prompt-level by design |
| P2.3 Human handoff + brief | **done** | `0de414e` | `Scenario12…`, `OperationalToolTests` | `create_human_followup` files the tenant-scoped Task brief; transfer-fail fallback never lies |
| P2.4 Observability / decision trace | **done** | `dc1dfa2` | `DecisionTraceTests` | per-call `CallLog.trace` (tool events, LLM latency/turns, interruptions, preference snapshot) + `prompt_version` hash |
| P2.5 Call-quality evaluator (`CallAnalysis`) | **done** (built fresh — nothing existed to "repair" in the pre-merge repo; see post-merge note) | `dc1dfa2` | `CallEvaluatorTests` | 7 deterministic rules, each failure names evidence; weighted score; optional LLM layer skipped cleanly without a key |
| P2.6 Regression / certification suite | **done** (automated half) | `dc1dfa2` + Phase 7 | `api/tests/test_regression_scenarios.py` | 10 of 12 doc demos automated; the real-phone certification pack needs live carriers |
| P2.7 CI/CD + release safety | **partial** | `dc1dfa2` | `.github/workflows/ci.yml` | checks/migrations/suite/frontend build gate every push+PR; feature flags, canary tenants, and deploy runbooks not built |
| P2.8 Privacy / retention / compliance | **done** (core) | `dc1dfa2` + `fa3556a` | `PrivacyEssentialsTests`, `Scenario09…`, `Scenario10…` | inbound-consent bug fixed; PII log redaction; per-tenant recording disclosure; recording retention; DNC survives purge/re-import; `rediss://` supported natively |

## The 12 required demonstrations

| # | Demo | Automated test | Status |
|---|---|---|---|
| 1 | Dhaka caller, dual-zone confirmation | `Scenario01DhakaCallerDualZoneTests` | done (live-call half = manual QA) |
| 2 | "Not Monday" exclude → restore | `Scenario02ExcludeThenRestoreMondayTests` | done |
| 3 | "Next Friday" exact-date, no guessing | `Scenario03NextFridayExactDateTests` | done |
| 4 | Two callers, one slot, one winner | `Scenario04TwoCallersOneSlotTests` | done |
| 5 | Mid-read-back interruption + correction | `Scenario05MidReadbackInterruptionTests`, `ApplyInterruptTests` | done (gap found + closed in Phase 7) |
| 6 | Realtime disconnect recovery | — | N/A pre-merge (Realtime now parked in-tree, unrouted — see post-merge note) |
| 7 | 10-minute call survives sweeps | `test_live_call_not_swept`, `LiveCallHeartbeatTests` | done (deploy-restart half = manual QA) |
| 8 | Duplicate webhooks, single side effects | `Scenario08DuplicateWebhooksTests` | done |
| 9 | Inbound caller born without marketing consent | `Scenario09InboundCallerNoMarketingConsentTests` | done (bug found + fixed in Phase 5) |
| 10 | DNC archive → purge → re-import, still blocked | `Scenario10DncPurgeReimportTests` | done |
| 11 | Current-info question vs KB question routing | `SearchRouterStubTests` | partial (honest-refusal path proven; live search needs a provider) |
| 12 | Transfer fails → callback offer + full brief | `Scenario12TransferFailFallbackTests` | done |

## Bugs found and fixed during the program (not in the doc)

1. Prompt instructed the model to call 3 tool names that don't exist (`book_appointment_cal`, `appointment_booking`, `check_availability_cal`) — every such call would have failed. Fixed + regression-tested (`6665304`).
2. A mid-call DNC request had its `status="dnc"` stomped back to a sales status by post-call scoring, and could still receive the recap SMS. Fixed (`fa3556a`).
3. Unknown inbound callers were auto-granted `voice_consent=True` — outbound-marketing consent from merely calling in. Fixed (`dc1dfa2`).
4. Rescheduling an appointment near its own time failed its own conflict check (self-conflict). Fixed (`6665304`).

## Remaining work (honest list)

- **Live-carrier verification** (needs real phones/portal config): Telnyx `<Connect action>` end/transfer handoff; the 10-call real-phone certification pack; Telnyx delivery-webhook portal setup; recording flow on a public deployment.
- **S3 recording storage**: env-gated config exists; unproven against a real bucket (`pip install django-storages[s3]` + `RECORDINGS_S3_BUCKET`).
- **Web-search provider** for `lookup_current_info`: the seam (`crm/services/web_search.py`) is built and tested; pick a provider (Bing/Serper/…) and implement `_search_impl`.
- **P2.7 second half**: feature flags, canary tenants, deploy/rollback runbooks.
- **Realtime speech-to-speech** (P1.6/P1.7): the fork's implementation is now parked in-tree (`voice/realtime.py`, unrouted — Phase 3); integration work if ever adopted.

**Suite as of Phase 7: 171 tests, all passing** *(historical count — the latest CI run is the source of truth)*. CI runs the full suite + migration checks + frontend build on every push and PR.
