# Progress Report of 26 July, 2026

**Snapshot taken:** 2026-07-26 03:34:35 (+06)
**Branch:** `fix/phase1b-merge-audit-fixes` · **Base commit:** `2a19de3`
**Roadmap:** `AI_Calling_Platform_Combined_Development_Roadmap.md` (25 July 2026, Phases 3–9)
**Baseline audit:** `docs/ROADMAP_GAP_ANALYSIS.md` — 61 tasks scored at `2a19de3` as **0 done / 46 partial / 15 missing**

> ⚠ **This is a point-in-time snapshot of a live working tree.** Files were still being written
> while this report was compiled — the tree grew from 106 files to 129 during the reporting session,
> with P3-02 (feature flags), P3-05 (dead-letter queue) and P3-09 (scan gating) all landing inside
> the window. Counts below are exact as of 03:34:35 and will drift upward.
>
> ⚠ **Nothing here is committed.** CI has not run against this tree. The test *files* described
> below exist and were read; this report does **not** claim the suites pass, because they were not
> executed.

---

number of uncommitted files: **129**  (53 modified · 1 deleted · 75 new)

number of uncommitted new files: **75**

number of uncommitted files insertions: **20,028**  (4,356 in tracked files + 15,672 in new files)

number of uncommitted files deletions: **403**

---

### Breakdown of that volume

| Area | Files | Insertions |
|---|---|---|
| New backend code (`intelligence/`, health, dead letters, tests, migrations) | 41 | 7,700 |
| New frontend code (5 ops pages, lead memory, components, test harness) | 28 | 4,773 |
| Modified tracked files (excluding lockfile) | 52 | 3,168 |
| New CI/scripts (`audit_gate.py`, `security-exceptions.yml`) | 2 | 431 |
| `frontend/package-lock.json` (generated) | 1 | 1,188 |
| Documents (roadmap, gap analysis, this report) | 3 | 2,768 |
| Deleted: `backend/tenants/campaign_views.py` (moved into the intelligence app) | 1 | — |

**Product code written: ~16,000 lines.** The remainder is the generated lockfile plus the
roadmap/audit/report documents.

**Test volume added:** 310 backend test cases in newly added test files, plus 11 frontend test
files / 83 cases.

---

## All New Changes

### 1. According to point P3-01 — Complete Shared Idempotency Adoption

**We built / updated these files:**

- *new* `backend/api/tests/test_idempotency_adoption.py` (331)
- *new* `frontend/src/pages/ops/Idempotency.tsx` (249)
- *updated* `backend/crm/services/google_calendar.py`, `crm/services/idempotency.py`,
  `crm/services/reconciliation.py`, `crm/services/scheduler.py`, `crm/tasks.py`,
  `backend/tenants/usage.py`, `tenants/admin_views.py`, `tenants/urls.py`, `config/celery.py`

**What user can see (new changes):**

A staff-only page at **`/ops/idempotency`** ("Idempotency ledger"). It opens with a *Protected
operations* strip of six clickable tiles — Outbound dial, Provider webhook, Booking, Recording
store, Calendar event, Usage metering — each showing a live row count; clicking one filters the
table. If any of the six has never been exercised, an amber **"N never exercised"** warning appears.
Below: key search, operation and status filters, and a table (Operation / Key / Status / Result /
Error / Tenant / Created). Rows expand in place to show the response code, lease expiry, prune date
and the stored result payload in a copyable JSON block. **Retryable failure is visually distinct
from final failure.**

**What types of backend changes here:**

The two operations the audit flagged as never migrated are now on the shared ledger. Calendar
creation was consolidated from three separate create paths (task, reconciliation backfill,
scheduler) into a single `ensure_event()` owning the row lock, the deterministic key and the ledger
record. Usage metering claims a ledger key on keyed writes. The ledger docstring carries the
canonical six-operation list, and `prune_expired` moved from daily to hourly because `usage:record`
is now its highest-cardinality writer. Two staff endpoints added: `GET /api/admin/idempotency` and
`GET /api/admin/idempotency/{pk}` — the list **withholds** the stored payload (a booking's meet link
must not ride along in a list); only detail returns it.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `google_calendar.ensure_event(appointment, *, account)` | The single entry point for Calendar creation — collapses three duplicate create paths so exactly one place can produce an event. |
| `_calendar_req_hash(appointment)` | Deterministic payload hash, so the same key with different content is a detected conflict, not a second event. |
| `_failure_is_clean(exc)` | Separates "never reached Google" from "we don't know". Clean → retryable; ambiguous → left `PROCESSING`, so a retry cannot duplicate. |
| `_insert_meet_event(account, appointment)` | The raw Google insert, isolated so the idempotency wrapper is testable without the API. |
| `_locked_appointment(pk)` | Keeps `select_for_update` as a secondary safeguard beneath the ledger, as the roadmap requires. |
| `crm.tasks.beat_heartbeat_task()` | Writes a liveness timestamp every 60s — Beat has no inspect API, so this is the only way a probe can see it. |
| `idempotency_list` / `idempotency_detail` / `_ledger_row(r, *, include_payload)` | Staff ledger surface; payload inclusion is an explicit flag so omitting it from lists is deliberate, not an oversight. |

**Tests:** `test_idempotency_adoption.py` — 5 classes. `CalendarEnsureEventTests` (7 cases),
`CalendarKillSwitchTests` (3, proving `calendar_writes` holds on all three former paths),
`UsageLedgerTests` (5), `LedgerViewerApiTests` (6), and
`SixProtectedOperationsTests.test_all_six_operation_types_reach_the_ledger` — the roadmap's
acceptance criterion expressed literally.

---

### 2. According to point P3-02 — Feature Flags and Emergency Controls Dashboard

**We built / updated these files:**

- *new* `frontend/src/pages/ops/FeatureFlags.tsx` + `FeatureFlags.test.tsx`
- *new* `backend/api/tests/test_feature_flag_admin.py` (14 cases)
- *new* `backend/tenants/migrations/0014_featureflag_updated_by.py`
- *updated* `backend/tenants/flags.py`, `tenants/admin_views.py`, `tenants/models.py`, `tenants/urls.py`

**What user can see (new changes):**

A staff-only **`/ops/flags`** page ("Feature flags & emergency controls"). When emergency stop is
engaged the whole page is topped by a **red banner** — *"Emergency stop is engaged."* — and the
Emergency stop card itself switches to danger tone. The primary action is a red
**"Engage emergency stop"** button, which becomes an outline **"Clear"** once active. Below, flags
are grouped with on/off badges, per-scope override rows (global / environment / tenant / user /
percentage rollout), and each row shows **who changed it and when**. Every high-impact change goes
through the shared `ConfirmDialog` with a required written reason recorded in the audit log.

**What types of backend changes here:**

The audit's two gaps are closed. **User-scope flags** can now be created — the resolver already
ranked `user > tenant > global`, but the API had no way to make one; it now accepts `user_email`
and 404s on an unknown user. **`rollout_percent`** is validated as a whole number 0–100 rather than
trusted. `FeatureFlag` gained an `updated_by` FK, so the actor is joined to the flag itself instead
of living only in a separate AuditLog row — which is what makes "who changed this" renderable.
A `delete_flag` path was added to remove an override rather than only flipping it.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `admin_views.feature_flags(request)` | Audited upsert accepting `{key, enabled, tenant_slug?, environment?, user_email?, rollout_percent?, note?}` — one endpoint covering all five scopes. |
| `admin_views.feature_flag_delete(request, pk)` | Removes an override entirely, so a tenant can be returned to inheriting the global value instead of being pinned to it. |
| `admin_views._flag_row(f)` | Row serialiser that resolves and labels the scope (`user`/`tenant`/`global`) so the UI does not have to infer it from null checks. |
| `flags.delete_flag(row, *, request)` | The audited delete, keeping AuditLog coverage symmetric with `set_flag`. |

---

### 3. According to point P3-03 — Platform-Wide Number Suppression Dashboard

**We built / updated these files:**

- *new* `frontend/src/pages/ops/Suppressions.tsx` (417) + `Suppressions.test.tsx`
- *new* `backend/api/tests/test_suppression.py` (223), `test_phone_hash.py` (109), `factories.py` (82)
- *new* `backend/crm/migrations/0025_backfill_lead_phone_hash.py`,
  `0027_suppressednumber_created_by_suppressednumber_source.py`
- *updated* `backend/crm/models.py`, `crm/utils/consent.py`, `tenants/admin_views.py`, `tenants/urls.py`

**What user can see (new changes):**

A staff-only **`/ops/suppression`** page, subtitled *"Numbers that must never be contacted again, on
any channel. Only a hash is stored — the number itself is never kept."*

- **Check a number** — returns either a red "Suppressed — this number is blocked" with the matching
  scopes, or "Not suppressed anywhere — this number can be contacted."
- **Suppress a number** — the submit button changes itself: leave the tenant blank and it turns
  **red** reading *"Suppress platform-wide"*; fill it in and it becomes *"Suppress for tenant"*.
- **Stat strip** — Total, Platform-wide (red), Tenant-scoped, Added last 7 days.
- **Table** — hash prefix only (never a full digest), scope badge, tenant, reason, source, added-by, date.
- **Two typed confirmations.** Removal requires typing that row's exact 12-character hash prefix
  **and** a written reason. Creating a platform-wide suppression requires typing `GLOBAL`.

**What types of backend changes here:**

`SuppressedNumber` gained `created_by` and a `source` choice field (operator / lead purge /
complaint / import / API). Three staff endpoints: `GET /api/admin/suppressions`,
`POST /api/admin/suppressions/check`, `DELETE /api/admin/suppressions/{pk}`. The check endpoint is
**POST-for-read on purpose** so a raw phone number never lands in an access log, CDN log or browser
history. Migration `0025` backfills `Lead.phone_hash`.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `suppressions_list(request)` | Paged, filterable listing — the audit found no list/search endpoint existed at all. |
| `suppressions_check(request)` | Answers "is this number blocked?" without putting the number in a URL. |
| `suppression_delete(request, pk)` | Confirmed, audited removal requiring the hash prefix as a typed token. |
| `_suppression_row(s)` | Emits only the hash prefix — structurally prevents a full digest reaching the client. |

---

### 4. According to point P3-04 — System Health Dashboard

**We built / updated these files:**

- *new* `backend/api/health_probes.py` (15 KB), `api/health_views.py`,
  `api/tests/test_health_overview.py` (24 cases)
- *new* `frontend/src/pages/ops/Health.tsx` + `Health.test.tsx`
- *updated* `backend/api/urls.py`, `config/settings.py` (the `shared` cache alias),
  `config/celery.py` (beat heartbeat)

**What user can see (new changes):**

A staff-only **`/ops/health`** page. Every dependency renders with the roadmap's **four-state
model** — Healthy / Degraded / Unavailable / Unknown — via the shared `StatePill`, which is
explicitly tested to **never** render "Unknown" in a success colour (an unknown dependency must not
read as a healthy one). A release-identity panel shows Environment, Service, **API build SHA**,
**Relay build SHA**, and Built-at; when API and relay SHAs differ the page flags the mismatch, which
is how a half-finished deploy becomes visible.

**What types of backend changes here:**

Ten independent probes, each timed, each returning only a safe detail string. `health_overview`
**always returns 200** even when overall state is `unavailable` — a 503 would collapse the page that
exists to explain the outage. Beat has no inspect API, so `probe_celery_beat` reads the timestamp
left in the `shared` cache by `beat_heartbeat_task`; this is why `settings.py` gained a second cache
alias (the default is `LocMemCache`, which is per-process and structurally cannot carry a
cross-process heartbeat).

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `probe_django_api` · `probe_postgres` · `probe_redis` · `probe_celery_worker` · `probe_celery_beat` · `probe_relay` · `probe_object_storage` · `probe_telephony(provider)` · `probe_openai` · `probe_google_calendar` | One probe per dependency the roadmap enumerates — all ten present. |
| `run_all()` | Runs every probe and returns the full result set in one round trip. |
| `rollup(results)` | Collapses ten component states into one overall verdict for the page header. |
| `_required_components()` | Distinguishes "not configured" from "down" — an unconfigured provider must report Unknown, not Unavailable. |
| `_timed(fn)` | Latency measurement, so a slow-but-alive dependency reads as Degraded rather than Healthy. |
| `_safe_detail(exc)` | Emits the exception class name only, enforcing "never expose stack traces or secrets". |
| `_tenant_provider_counts(field)` | Reports which telephony providers are actually in use, so the page probes what matters to this deployment. |

---

### 5. According to point P3-05 — Dead-Letter Queue Dashboard

**We built / updated these files:**

- *new* `backend/api/dead_letter_views.py`, `backend/crm/services/dead_letters.py`
- *new* `backend/api/tests/test_dead_letters.py` (23 cases)
- *new* `backend/crm/migrations/0028_deadletter_error_category_deadletter_replay_count_and_more.py`
- *new* `frontend/src/pages/ops/DeadLetters.tsx` + `DeadLetters.test.tsx`
- *updated* `backend/api/urls.py`, `backend/crm/management/commands/replay_dead_letters.py`

**What user can see (new changes):**

A staff-only **`/ops/dead-letters`** page. Subtitle states the safety property plainly:
*"Background tasks that exhausted their retries. Replay is duplicate-safe — downstream…"*. Status
tabs (Pending / Replayed / Discarded), filters by task, tenant, date and **error category** (shown
as tone-coloured badges with the raw error code on hover). Per-row **Replay**, **Discard** and
**Review** actions; bulk replay and bulk discard sit behind the shared `ConfirmDialog` with typed
confirmation. Review opens a note field whose contents are recorded.

**What types of backend changes here:**

Six new staff-only REST endpoints, replacing the Django-admin-plus-management-command surface:

| Method + path | Purpose |
|---|---|
| `GET /api/admin/dead-letters` | Filtered listing |
| `GET /api/admin/dead-letters/{pk}` | Detail |
| `POST /api/admin/dead-letters/{pk}/replay` | Re-dispatch the failed task |
| `POST /api/admin/dead-letters/{pk}/discard` | Drop it, with a note |
| `POST /api/admin/dead-letters/{pk}/review` | Record human review |
| `POST /api/admin/dead-letters/bulk` | Bulk replay/discard behind typed confirmation |

`DeadLetter` gained `error_category` (indexed), `replay_count`, `replay_task_id`, `replayed_by` and
`review_note`. The audit's specific finding — that replay and discard wrote **no AuditLog entries at
all** despite a docstring claiming "authorized, logged" — is closed: every action goes through
`_audit()` in the service layer, so the management command and the API produce identical audit
trails.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `dead_letters.replay(dl, ...)` | The audited re-dispatch. Lives in a service, not a view, so the CLI and the API cannot drift apart in what they log. |
| `dead_letters.discard(dl, ..., note)` | Audited discard with a required reason. |
| `dead_letters.review(dl, ..., note)` | Records that a human looked at it without changing its state — the "reviewing" verb the roadmap names. |
| `dead_letters.bulk(action, dead_letters, ...)` | One transaction over many rows, returning per-row outcomes so a partial failure is visible rather than silent. |
| `dead_letters.resolve_task(task_name)` | Maps a stored task name back to a live Celery task, refusing unknown names so a tampered row cannot dispatch arbitrary code. |
| `dead_letters._audit(action, dl, ...)` | The single audit writer every action funnels through. |
| `Outcome` | Typed per-row result, so bulk operations report what actually happened to each item. |
| `dead_letter_views._redacted(value)` | Strips secrets from stored task payloads before they reach the browser. |
| `dead_letter_views._row(dl, *, include_payload)` | Row serialiser; payload withheld from lists by default. |
| `_filtered(params, ...)` / `_bound(params, name, end_of_day)` | Shared filter and date-range parsing, so a malformed date is ignored rather than a 500. |

---

### 6. According to point P3-09 — Make Security Scans Release-Blocking *(built, not yet armed)*

**We built / updated these files:**

- *new* `scripts/audit_gate.py`, `.github/security-exceptions.yml`
- *new* `backend/api/tests/test_audit_gate.py` (24 cases)
- *new* `backend/.dockerignore`
- *updated* `.github/workflows/release.yml`, `.github/workflows/ci.yml`, `backend/Dockerfile`,
  `backend/requirements.txt`, `backend/config/validation.py`, `docker-compose.yml`

**What user can see (new changes):** Nothing in the product UI — this is build and release policy.

**What types of backend changes here:**

A real policy engine replaces the three `|| true` suppressions. `audit_gate.py` parses pip-audit,
npm-audit and trivy output into a common `Finding` shape and applies an **expiring exception**
policy: an exception may run at most `max_exception_days` (90) from `approved_on`; once `expires`
passes the finding blocks again; and an entry expired beyond the grace window **fails the build on
its own**, so the waiver list gets cleaned up instead of quietly accumulating. **Critical findings
are not waivable** through the normal path — they require `critical_overrides` with two approvers
and a ≤14-day expiry. Scan reports are now uploaded as workflow artifacts with 90-day retention.

Alongside: the container **no longer runs as root** (`appuser`, uid 10001, with a new
`.dockerignore` — the audit flagged `COPY . /app/` with no ignore file), CI now triggers on
`fix/**` and `integrate/**` (it previously never ran against this branch, so any gate added here
would have gated nothing), and unsigned Twilio webhooks are a **boot-time production failure**
because accepting them lets anyone reachable on the host forge SMS-status and recording callbacks.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `parse_pip_audit` / `parse_npm_audit` / `parse_trivy` | Normalise three different scanner output formats into one `Finding` shape so a single policy applies to all of them. |
| `apply_policy(findings, doc)` | The actual gate: decides block vs pass given findings and active exceptions. |
| `validate_exceptions(doc)` | Lints the exception file itself, so an expired or malformed entry is caught **even when no current finding matches it**. |
| `_match(finding, entry)` | Decides whether an exception genuinely covers a finding — prevents a broad waiver silencing more than it was approved for. |
| `_date(value)` | Strict date parsing, so a malformed `expires` fails loudly instead of being read as "never expires". |
| `_summary(verdict, report_only)` / `_write_step_summary(text)` | Render the verdict into the GitHub step summary so a failure is readable without digging through logs. |

**Why this is still ❌:** the gate runs with `--report-only` and carries an explicit
`TODO(P3-09 step 2)` to drop the flag once the first baseline is triaged. Until then **no finding
can fail a release**, which is the specific thing the task asks for. The machinery is complete; the
switch is off.

---

### 7. According to points P4-01 to P4-06 — Lead Facts, Memory Timeline, First/Latest Interaction, Conflict Resolution, Retrieval

The largest single piece of work: an entire new Django app, `backend/intelligence/`.

**We built / updated these files:**

- *new* `backend/intelligence/models.py` (525), `services/facts.py` (544), `services/retrieval.py` (334),
  `services/snapshots.py` (235), `services/extraction.py` (362), `tasks.py` (75), `signals.py`,
  `views.py` (341), `serializers.py` (125), `urls.py`, `apps.py`, `migrations/0001_initial.py` (180)
- *new tests* `test_facts.py` (372), `test_snapshots.py` (294), `test_retrieval.py` (238),
  `test_extraction.py` (306), `test_voice_tools.py` (321), `test_api.py` (387), `test_signals.py` (11 cases)
- *new* `frontend/src/components/LeadMemory.tsx` (560) + `LeadMemory.test.tsx` (15 cases)
- *new* `backend/crm/migrations/0026_campaign_lead_campaign_and_more.py`
- *updated* `backend/crm/models.py` (new `Campaign`, `Lead.campaign`), `config/settings.py`,
  `api/urls.py`, `frontend/src/pages/LeadDetail.tsx`
- *deleted* `backend/tenants/campaign_views.py` (moved into the intelligence app)

**What user can see (new changes):**

Two new panels on every **lead detail** page.

**"What we know"** replaces bare qualification strings with evidence-backed rows. Each fact shows
the caller's *own words* (not the normalised value), a **three-state confirmation badge** — green
**Confirmed** / blue **AI inferred** / neutral **Unconfirmed** — a confidence meter, and an
expandable **Evidence** disclosure revealing the verbatim quote, linked to the call it was said on.
The design rule is explicit in the code: *an unconfirmed value must never look like a confirmed one.*
"Mark confirmed" is **not offered at all** on AI-inferred facts. The four no-value states are
separated on screen as *"asked — they didn't know"*, *"not asked yet"*, *"declined to say"*,
*"not applicable"*. Superseded values are shown **struck through, not hidden** — "we used to think X"
is often the most useful thing on the page. Below: a *"Where things stand"* block (last outcome,
current objection, promised follow-up, contact preference, next best action, "They asked, we never
answered:") and a *"Why they first got in touch"* block. Correcting a value states plainly:
*"The current value is kept in this lead's history — nothing is deleted."*

**"Timeline"** is the append-only history: Recorded / Confirmed / Corrected / Disputed / Objection /
Commitment events, each with a tone-coloured badge, actor, call reference, and for corrections an
**old → new diff with the old value struck through** plus the evidence quote. Filterable by type.

**What types of backend changes here:**

Five new models, every query fail-closed tenant-scoped (`require_tenant` + `.for_tenant()` — a user
with no tenant gets 403, never a cross-tenant queryset):

| Model | Purpose |
|---|---|
| `LeadFact` | The evidence-backed fact — `fact_key`, raw + normalised value, `category`, `knowledge_state`, `source_type`, `source_call`, `evidence_text`, `evidence_turn_id`, `confidence`, `explicitly_confirmed`, `status`, `superseded_by`, `first_seen_at`, `last_confirmed_at`. |
| `LeadMemoryEvent` | Append-only timeline — 19 event types from `fact_added` to `dnc_marked`. |
| `LeadFirstInteraction` | Immutable original-context snapshot with `sealed_at`; mutation after sealing raises `ImmutableRecordError`. |
| `LeadLatestInteraction` | Operational "where things stand" snapshot — outcome, confirmed requirements, current objection, sentiment, promised follow-up, unresolved questions, contact preference, next best action + reason + confidence, relationship stage. |
| `MemoryReviewItem` | Where low-confidence and conflicting extractions land instead of being written as fact. |

Plus a tenant-scoped `Campaign` model with case-insensitive per-tenant uniqueness, and
`Lead.campaign` as `SET_NULL` so retiring a campaign never deletes the leads it brought in.

**Nine new REST endpoints** under `/api/`:

| Method + path | Permission | Purpose |
|---|---|---|
| `GET /leads/{pk}/facts` | authenticated | Facts + both snapshots + open-review count; `?history=1` includes superseded rows |
| `PATCH /leads/{pk}/facts/{fact_id}` | **tenant admin** | Confirm / correct / retract one fact |
| `GET /leads/{pk}/memory` | authenticated | Timeline, filterable by `?call=`, `?event_type=`, `?since=`, `?until=` |
| `GET /review-queue` | authenticated | Facts awaiting adjudication |
| `POST /review-queue/{pk}/resolve` | **tenant admin** | Accept or reject a proposed change |
| `GET/POST /settings/campaigns` · `GET/PATCH/DELETE /settings/campaigns/{pk}` | **tenant admin** | Campaign CRUD, audited |

Writes **never** go through a serializer's `.save()` — they route through
`intelligence.services.facts`, so a dashboard edit produces exactly the same timeline event and
audit entry as a mid-call tool. A `ModelSerializer` able to write `LeadFact` would be a second write
path with none of those guarantees.

**All functions added here for:**

*`services/facts.py` — the single write path for every fact:*

| Function | Why it exists |
|---|---|
| `record_fact(...)` | The one entry point for creating a fact. Enforces evidence, confidence and the confirmed/inferred distinction so an AI assumption can never be stored as confirmed. |
| `confirm_fact(...)` | Promotes a fact to explicitly confirmed when the caller says it aloud, stamping `last_confirmed_at`. |
| `correct_fact(...)` | Applies an explicit caller correction — writes the new value, supersedes the old and keeps it. |
| `retract_fact(...)` | Withdraws a fact with a reason, without deleting the record. |
| `open_review(...)` | Diverts low-confidence/conflicting values into `MemoryReviewItem` — makes "never save an assumption as fact" structural rather than advisory. |
| `resolve_review(...)` | Accept/reject with optional override; accepting is the only path from "the model thinks" to "we know". |
| `_confidence_wins(...)` | Decides whether an incoming value may outrank what is on file. Explicit confirmation beats confidence — which is what gives caller corrections priority. |
| `_supersede(existing, **kw)` | Links old to new via `superseded_by` instead of overwriting — the supersede chain the audit found missing. |
| `_insert(...)` | Low-level row create, private so every write goes through the validated public functions. |
| `_event(**kw)` / `_event_type_for(...)` | Emit the matching timeline event for every mutation, so the timeline cannot silently miss a change. |
| `_audit(...)` | AuditLog entry with old **and** new values — the gap flagged on `update_lead_details`. |
| `_review_task(item)` | Creates a human `Task` for a queued conflict, so it lands in someone's work list, not just a queue. |
| `normalise(fact_key, value)` | Canonicalises per fact type so `700k` and `700000` compare equal without losing the raw wording. |
| `active_facts` / `fact_map` / `history_for` | Read helpers for the prompt builder, the API, and the "previous values" view. |
| `_sync_lead_column(...)` | Mirrors confirmed facts back to legacy `Lead` columns so existing screens and exports keep working during the transition. |

*`services/snapshots.py`:*

| Function | Why it exists |
|---|---|
| `capture_first_interaction(lead, ...)` | Freezes the original enquiry context at intake, before any later write can destroy it. |
| `seal_first_interaction(lead, ...)` | Marks it immutable once first contact concludes — after this, mutation raises. |
| `refresh_latest(lead, *, call, channel, tenant)` | Recomputes the "where things stand" snapshot after every call, message or appointment change. |
| `_confirmed_requirements` · `_current_objection` · `_contact_preference` · `_promised_followup` · `_unresolved_questions` · `_next_appointment` · `_latest_call` · `_budget_text` | One derivation each, kept separate so changing how "current objection" is derived cannot disturb the rest. |

*`services/retrieval.py`:*

| Function | Why it exists |
|---|---|
| `memory_for_call(lead, *, objective, tenant)` | Returns a ranked `MemoryBundle` for the current objective rather than dumping the whole history into the prompt. |
| `memory_block(lead, ...)` | Renders that bundle as prompt-ready text. |
| `_commitments` · `_confirmed_facts` · `_appointment` · `_latest` · `_first` · `_objections` | The six priority classes the roadmap names, retrieved independently so their ranking is explicit. |
| `_last_call_fallback(lead)` | Preserves the old "last call summary" behaviour for leads with no structured facts yet. |
| `_cite_call(call_id)` | Attaches a source citation to every item — the audit found history lines carried only a date string. |
| `MemoryItem` / `MemoryBundle` | Typed carriers, so a retrieved item cannot reach the prompt without its citation and confirmation state. |

*`signals.py` — closes the roadmap's "update automatically after every call, message or appointment change":*

| Function | Why it exists |
|---|---|
| `capture_first_interaction_on_create` | Snapshots original context the moment a Lead is created, so nothing can overwrite it first. |
| `refresh_on_appointment_change` | Refreshes the latest-interaction snapshot on appointment save **and delete**. |
| `refresh_on_message` | Same on inbound/outbound messages — the path the audit specifically noted was never wired. |

*`views.py`:* `lead_facts`, `lead_fact_detail`, `lead_memory`, `review_queue`, `review_resolve`,
`CampaignListCreate`, `CampaignDetail`, plus `_lead_or_404` (tenant-first lookup, so a forged lead id
from another tenant is a 404, not a leak) and `_page` (bounded pagination, capped at 200).

**Tests:** 7 backend files (~2,000 lines). `test_api.py` alone has 43 cases including *a dashboard
correction outranks a confirmed value* and *every mutation is audited with old and new*, plus a
`TenantIsolationTests` class with 8 cross-tenant refusal cases.

---

### 8. According to point P4-07 — Lead Information Update Tools

**We built / updated these files:**

- *updated* `backend/voice/tools.py` (+703 lines — the largest single file change)
- *new* `backend/intelligence/tests/test_voice_tools.py` (321)

**What user can see (new changes):** Nothing directly — this is what the AI can do mid-call. The
*result* is what appears in the lead memory panel and timeline above.

**What types of backend changes here:**

Nine new LLM-callable tools, each requiring an `evidence` argument and carrying an explicit
`confirmed` flag. With the two that already existed (`mark_dnc`, `create_human_followup`), this
covers all eleven tools the roadmap names. A `tools_for(profile)` helper lets the tool list vary by
call profile.

**All functions added here for:**

| Tool (LLM-facing) | Handler | Why it exists |
|---|---|---|
| `update_lead_identity` | `_update_lead_identity` | Records a name/email/phone change *with* the quote justifying it, instead of silently overwriting the column. |
| `record_lead_fact` | `_record_lead_fact` | General-purpose fact writer — category, key, value, evidence, confirmation. |
| `confirm_lead_fact` | `_confirm_lead_fact` | Marks an existing fact confirmed when the caller says it back. |
| `correct_lead_fact` | `_correct_lead_fact` | Applies an explicit caller correction, superseding rather than replacing. |
| `record_preference` | `_record_preference` | Captures how the lead wants to be dealt with (channel, timing, style). |
| `record_objection` | `_record_objection` | Captures an objection and its detail so the next call can prepare for it. |
| `record_commitment` | `_record_commitment` | Records who promised what and by when — lead-side and business-side both. |
| `record_followup_request` | `_record_followup_request` | Captures an explicit "call me about X" so it is not lost in the transcript. |
| `set_next_best_action` | `_set_next_best_action` | Lets the agent record the recommended next step with a reason. |

Supporting helpers: `_record(...)` (the shared write path all nine funnel through, so evidence and
tenant scoping cannot be bypassed by one tool), `_fact_lead(session)` / `_session_call_log(session)`,
`_no_lead(code)` (uniform structured error), `_slugify(text)` (stable fact keys from spoken phrases),
and `tools_for(profile)`.

---

### 9. According to point P4-08 — Post-Call Structured Extraction

**We built / updated these files:**

- *new* `backend/intelligence/services/extraction.py` (362), `tasks.py` (75), `tests/test_extraction.py` (306)
- *new* `frontend/src/pages/ReviewQueue.tsx` (458) + `ReviewQueue.test.tsx` (12 cases)
- *updated* `backend/voice/postcall.py`

**What user can see (new changes):**

A **`/review-queue`** page ("Memory review") in the main sidebar — tenant-scoped, not staff-only. Its
subtitle states the contract: *"Nothing here has been saved to a lead yet. Accepting is what writes
it."*

Each row is a **two-column adjudication card**: left is **Proposed** — value, evidence quote,
confidence percentage; right is **Currently on file** — existing value, its own quote, and whether
the caller confirmed it, or *"Nothing on file — this would be new."* A row with only the proposal
would be unanswerable, so both sides always appear. Items are tagged **Conflicts**, **Low
confidence**, **Never read back**, or **Identity change**, each with hover text explaining the kind.
Actions: **Accept**, **Reject**, **Edit & accept** — the modal warns that saving marks it *confirmed*
"because you are vouching for it", and that any superseded value is kept.

**What types of backend changes here:**

A Celery extraction task runs after every real call, dispatched on transaction commit and
**deliberately not chained** to the existing quality-scoring task — a flaky extraction must not cost
the call its QA score, and vice versa. Low-confidence or conflicting items route to
`MemoryReviewItem` rather than being written as facts.

**All functions added here for:**

| Function | Why it exists |
|---|---|
| `extract_for_call(call_log)` | Orchestrates extraction for one completed call and returns the structured result. |
| `_call_llm(call_log)` | The model call, isolated so extraction logic is testable without it. |
| `_coerce` / `_coerce_item` / `_as_list` / `_clamp` | Defensive normalisation — a malformed or out-of-range confidence must never reach a fact row. |
| `_apply(call_log, lead, result)` | Routes each extracted item to a fact write or the review queue based on confidence and conflict. |
| `_apply_identity(...)` | Identity changes (name/email/phone) are **never** applied automatically — always to review. |
| `_apply_item(...)` | Per-item write path for non-identity categories. |
| `_apply_next_action(lead, nba)` | Stores the recommended next action with reason and confidence. |
| `_slug(value)` | Stable fact keys from free-text labels. |
| `extract_call_intelligence_task(call_log_id)` | Async retrying entry point (3 retries, backoff + jitter). |
| `refresh_latest_interaction_task(lead_id, ...)` | Keeps the latest-interaction snapshot current after calls, messages and appointment changes. |
| `capture_first_interaction_task(lead_id)` | Captures original context asynchronously at intake. |

---

### 10. Cross-cutting — frontend test infrastructure and shared components

**We built / updated these files:**

- *new* `frontend/src/test/setup.ts`, `test/render.tsx`, `auth/RequireStaff.tsx` + test
- *new* `frontend/src/components/Card.tsx`, `ConfirmDialog.tsx`, `Field.tsx`, `JsonBlock.tsx`,
  `Pager.tsx`, `StatePill.tsx` (+ tests for ConfirmDialog, Pager, StatePill)
- *new* `frontend/src/lib/errors.ts`, `lib/format.test.ts`
- *updated* `frontend/vite.config.ts`, `package.json`, `src/App.tsx`, `components/Sidebar.tsx`,
  `components/TopBar.tsx`, `api/client.ts`, `auth/AuthContext.tsx`, `pages/Admin.tsx`

**What user can see (new changes):**

The **sidebar is now sectioned** into three groups — an unlabelled top group (Dashboard, Leads,
Calls, **Memory review**, Bin), **Operations** (Logs, **Feature flags**, **Health**, **Idempotency
ledger**, **Suppression list**, **Dead letters**), and **Account** (Settings, Platform admin).
Staff-only items are hidden declaratively rather than appended by a special case. Page titles were
corrected — the Bin was previously mislabelled "Lead detail" because it matched the `/leads/` prefix.

A shared `ConfirmDialog` now backs every destructive action across all five ops pages: it supports a
**typed confirmation token** (case- and whitespace-sensitive, with the inline error *"That doesn't
match — check for typos or extra spaces."*) and a **required written reason** recorded in the audit
log. `StatePill` provides the four health states — and explicitly **never renders "Unknown" in a
success colour** — plus seven recording-lifecycle states and five ledger states.

**What types of backend changes here:** None — this section is frontend only.

**Why this matters:** the baseline audit recorded that the frontend had **no test runner installed
and zero test files**, and warned every operator page would ship verified by nothing but `tsc`. That
is closed: vitest + jsdom + Testing Library are installed, `npm run test` runs in CI *before* the
build, and there are **11 test files / 83 cases**.

---

## Quick Overview — Phase 3 and Phase 4

**Scoring rule:** ✅ = the model, API, UI and tests the task requires all exist in this tree and were
verified by reading the code. ❌ = anything less, including substantial partial work.

### Phase 3 — Operational Dashboard and Remaining Phase 2 Work

| ID | Task | Status | Note |
|---|---|:---:|---|
| P3-01 | Complete Shared Idempotency Adoption | ✅ | All six operations on the shared ledger; `ensure_event` + keyed usage writes; `/ops/idempotency` UI; acceptance criterion has a literal test. |
| P3-02 | Feature Flags and Emergency Controls Dashboard | ✅ | User-scope + validated rollout added, `updated_by` on the flag, `/ops/flags` page with red emergency banner and reason-gated confirmations; 14 backend + 8 frontend tests. |
| P3-03 | Platform-Wide Number Suppression Dashboard | ✅ | List/check/delete endpoints, `created_by` + `source`, full UI with two typed confirmations, backend + frontend tests. |
| P3-04 | System Health Dashboard | ✅ | All 10 required probes, four-state model, release identity with API-vs-relay SHA mismatch detection, `/ops/health` page; 24 backend + 6 frontend tests. |
| P3-05 | Dead-Letter Queue Dashboard | ✅ | Six staff REST endpoints, service-layer audit on every replay/discard/review, `error_category` + replay tracking, `/ops/dead-letters` UI with typed bulk confirmation; 23 backend + 5 frontend tests. |
| P3-06 | System, Activity and Call Logs Interface | ❌ | Untouched. No correlation-ID tracing, no call lifecycle timeline, no log CSV export. |
| P3-07 | Recording Lifecycle Visibility | ❌ | `RecordingStatePill` renders all seven states, but no retry endpoint, no audited manual delete, expiry/provider still absent from API rows. |
| P3-08 | Real Object Storage Deployment | ❌ | `django-storages`/`boto3` still not in `requirements.txt`; the S3 path has still never been exercised in a deployed environment. |
| P3-09 | Make Security Scans Release-Blocking | ❌ | Gate script, expiring-exception policy and artifact upload are all built — but it runs `--report-only` with an explicit TODO, so **no finding can fail a release yet**. |
| P3-10 | Complete Live Staging Certification | ❌ | Untouched. All 28 checklist rows unticked, evidence cells empty, sign-off blank. |

**Phase 3: 0 → 5 complete.** (P3-01, P3-02, P3-03, P3-04, P3-05 — the entire operator dashboard.)

### Phase 4 — Lead Intelligence, Memory and Custom AI Questions

| ID | Task | Status | Note |
|---|---|:---:|---|
| P4-01 | Lead Fact Model | ✅ | `LeadFact` with evidence, confidence, four knowledge states, supersede chain; `record_fact` gates on confirmation. |
| P4-02 | Lead Memory Event Timeline | ✅ | `LeadMemoryEvent`, 19 event types, append-only, filterable by call/type/date, timeline UI with old→new diffs. |
| P4-03 | Immutable First-Interaction Memory | ✅ | `LeadFirstInteraction` with `sealed_at` + `ImmutableRecordError`; captured by signal at Lead creation. |
| P4-04 | Latest-Interaction Memory | ✅ | All nine roadmap fields; refreshed by signal on call, **message and appointment** change. |
| P4-05 | Memory Conflict Resolution | ✅ | Corrections outrank confirmed values, old values superseded not deleted, conflicts open a `MemoryReviewItem` **and** a human `Task`; review UI shipped. |
| P4-06 | Lead Memory Retrieval Service | ✅ | `memory_for_call` ranks the six priority classes, returns citations via `_cite_call`, tenant + lead scoped. |
| P4-07 | Lead Information Update Tools | ✅ | All 11 tools present (9 new + 2 existing); evidence required; audited with old and new values. |
| P4-08 | Post-Call Structured Extraction | ✅ | Async idempotent task, per-item confidence/evidence/conflict status, low-confidence routed to a working review queue. |
| P4-09 | Custom AI Question Builder | ❌ | **No `AIQuestion` model exists.** Campaigns (the assignment dimension) were built; the question entity was not. |
| P4-10 | Conditional Question Logic | ❌ | Not started — depends on P4-09. |
| P4-11 | Question Set and Call Template Management | ❌ | Not started — depends on P4-09. |
| P4-12 | AI Question Execution During Calls | ❌ | Still prompt-level only; no question-set engine, no per-question state. |
| P4-13 | Real-Time Answer Collection | ❌ | No `CallQuestionAnswer` model, no `record_question_answer` tool. |
| P4-14 | Answer Validation and Confirmation | ❌ | Fact-level evidence/confirmation exists, but no type-driven answer validation and no failed-attempt log. |
| P4-15 | Question Answers in the Lead Dashboard | ❌ | The **facts** panel shipped (evidence, confidence, history, manual edit); the **answers** view the task names cannot exist until P4-13 does. |
| P4-16 | Question Answers in Each Call Record | ❌ | No per-call plan-vs-actual answer display. |
| P4-17 | Automatic Call Notes | ❌ | Extraction now produces structured relationship data, but the note is still a prose blob with no confirmed/unconfirmed separation. |
| P4-18 | Attach Collected Answers to Appointments | ❌ | Appointments still carry only a one-line `notes` field. |
| P4-19 | Appointment Preparation Brief | ❌ | Not started. |
| P4-20 | Required Question Completion Rules | ❌ | Not started — depends on P4-09/P4-13. |
| P4-21 | Question Analytics Dashboard | ❌ | Not started — no answer data to aggregate. |

**Phase 4: 0 → 8 complete.** The entire **lead intelligence and memory foundation** (P4-01 to P4-08,
Sprint 2 in the roadmap's own sequence) is done. The **custom AI questions** half (P4-09 to P4-21,
Sprint 3) has not been started — which is the correct order, since the roadmap's own guidance is to
accept the memory foundation before building questions on top of it.

### Summary against the baseline

| | Baseline at `2a19de3` | This tree |
|---|---|---|
| Phase 3 complete | 0 / 10 | **5 / 10** |
| Phase 4 complete | 0 / 21 | **8 / 21** |
| Roadmap tasks complete (P3+P4) | 0 / 31 | **13 / 31** |
| Frontend test files | 0 | **11 files / 83 cases** |
| New backend test cases | — | **310** (in newly added test files alone) |

---

## Known limitations

1. **Nothing is committed and CI has not run.** The 310 backend cases and 83 frontend cases exist as
   files; they were **not executed** for this report. Every ✅ means "the code and its tests exist and
   were read", not "the suite is green".
2. **The snapshot is stale by design.** The tree grew from 106 to 129 files during this reporting
   session; P3-02, P3-05 and P3-09 all went from absent to built inside the window. Anything landing
   after 03:34:35 is not reflected here.
3. **P3-09 is the closest ❌ in the report.** The gate script, expiring-exception policy, validation
   and report artifacts are all genuinely built and tested — but it runs `--report-only`. Flipping
   that flag is a one-line change, and it is deliberately left for its own commit so `git log`
   records exactly when the gate went live.
4. **P4-15 is a judgement call worth re-reading.** The lead-dashboard *facts* panel is genuinely
   built and is what most people will point at when asked "is P4-15 done?" — but the task as written
   is about **question answers**, which cannot exist until P4-13 does. Scored ❌ on that reading.
5. **Phase 4's second half is untouched.** Thirteen of 21 tasks remain: the question builder,
   execution and analytics chain.
