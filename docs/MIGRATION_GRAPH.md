# Migration Graph & Reconciliation — `crm` / `tenants`

**Branch:** `integrate/phase1b-merge` (authoritative — see `docs/adr/ADR-001-authoritative-branch.md`)
**Verified:** 2026-07-18 against tip `fc72893` with
`backend/venv/Scripts/python.exe manage.py makemigrations --check --dry-run` → *No changes detected* (exit 0).

Only two apps own migrations: **`crm`** and **`tenants`**. `api` and `voice` define no
models and have no `migrations/` directory.

---

## 1. Current graph (single lineage, two leaves)

**Leaves: `crm/0016` and `tenants/0006`.** Each app is one linear chain — there are no
branch points, no merge migrations, and `makemigrations --check` is clean.

### `crm` chain (0001 → 0016)

| Migration | What it does |
|---|---|
| `0001_initial` | Core CRM: `Lead`, `Consent`, `CallLog`, `Appointment`, `Message` |
| `0002_alter_appointment_event_type` | Consultation-type choices |
| `0003_sheetsource_appointment_reschedule_token` | `SheetSource`; public reschedule token |
| `0004_knowledgechunk` | `KnowledgeChunk` (RAG store) |
| `0005_sitesetting_appointment_tenant_calllog_tenant_and_more` | `SiteSetting`; **adds nullable `tenant` FK to Lead, Consent, CallLog, Appointment, Message, SheetSource, KnowledgeChunk** |
| `0006_googleaccount_googlecalendarevent_task_timeoff_and_more` | `GoogleAccount`, `GoogleCalendarEvent`, `Task`, `TimeOff` (born with nullable `tenant` + `user` FKs) |
| `0007_backfill_null_tenant` | **Data migration**: assigns `tenant=NULL` rows to the sole tenant, else to a suspended `legacy` tenant (Lead, CallLog, Appointment, Message, Consent, SheetSource) |
| `0008_appointment_is_test_calllog_provider_calllog_script_and_more` | Sandbox-booking flag, provider, script snapshot |
| `0009_appointment_google_event_id_appointment_meet_link_and_more` | Google Calendar push + Meet links |
| `0010_calllog_recording_file_and_more` | Recording download/storage fields |
| `0011_calllog_direction` | Inbound/outbound direction |
| `0012_alter_message_kind` | Message kind choices |
| `0013_slothold` | `SlotHold` (confirmation gate before booking) |
| `0014_calllog_recording_sha256_lead_archived_at_and_more` | Recording checksum; **Lead archive fields (`is_archived`/`archived_at`)**; `SuppressedNumber` |
| `0015_alter_message_kind` | Message kind choices (again) |
| `0016_calllog_prompt_version_calllog_trace_callanalysis` | **LEAF** — `CallLog.prompt_version`, `CallLog.trace`, `CallAnalysis` (rules/score/flags/llm) |

### `tenants` chain (0001 → 0006)

| Migration | What it does |
|---|---|
| `0001_initial` | `Tenant`, `TenantMembership`, `TenantConfig`, `KnowledgeSource`, `TenantPhoneNumber`, `PlatformSetting` (swappable dep on `AUTH_USER_MODEL`) |
| `0002_auditlog_subscription_usagerecord` | `AuditLog`, `Subscription`, `UsageRecord` — **depends on `crm/0005`** |
| `0003_tenantconfig_google_client_id_and_more` | Per-tenant Google OAuth client fields |
| `0004_voicesample_tenantconfig_telnyx_tts_voice_and_more` | `TenantConfig.telnyx_tts_voice` (default `Telnyx.NaturalHD.astra`) + `VoiceSample` cache |
| `0005_tenantconfig_buffer_minutes_and_more` | Scheduling overrides: `buffer_minutes`, `event_durations`, `holidays`, `max_booking_window_days`, `min_lead_days`, `slot_step_minutes`, `workdays` |
| `0006_tenantconfig_recording_disclosure` | **LEAF** — per-tenant recording-disclosure line |

---

## 2. Cross-app dependencies (`crm` ↔ `tenants`)

The two chains interleave — neither app can be migrated fully before the other:

| Migration | Depends on | Why |
|---|---|---|
| `crm/0005` | `tenants/0001` | First `tenant` FKs point at `tenants.Tenant` |
| `tenants/0002` | `crm/0005` | Ordering pin added by makemigrations when the billing/audit models landed after the tenant FKs |
| `crm/0006` | `tenants/0002` | New calendar models reference `tenants.Tenant` post-0002 state |
| `crm/0007` | `tenants/0002` | Backfill data migration reads `tenants.Tenant` (creates the `legacy` tenant) |
| `crm/0013` | `tenants/0005` | `SlotHold.tenant` FK against post-scheduling-fields state |
| `crm/0014` | `tenants/0005` | `SuppressedNumber.tenant` FK |
| `crm/0016` | `tenants/0005` | `CallAnalysis.tenant` FK |

Effective apply order on a fresh database (see `manage.py migrate --plan`):
`tenants/0001` → `crm/0001..0005` → `tenants/0002` → `crm/0006..0007` → … → `tenants/0005` → `crm/0013..0016` → `tenants/0006` (Django resolves the exact interleaving; there is no cycle at the node level).

---

## 3. Fork migrations removed at reconciliation

The reconciliation merge `f9e95bd` (parents: swapnil trunk `81327dc` + fbnayem fork tip
`ac73cd0`) adopted **swapnil's migration chain wholesale** — `git diff 81327dc f9e95bd --
backend/*/migrations` is empty — and dropped all 15 fork-only migration files. Features
were re-ported at the *code* level instead (eval harness, google-busy), never by keeping
fork schema files.

### Removed from `crm` (3 files)

| Fork migration | Contained | Why removed / where it went |
|---|---|---|
| `0010_alter_calllog_provider_agentprompt_calllog_prompt_and_more` | `AgentPrompt` model, `CallLog.prompt` FK, the fork's `CallAnalysis` (`ai_score`, `hallucination_detected`, `objection_handling_score`, `improvement_suggestions`) | `AgentPrompt` is **deferred to Phase 2 (Agent Governance)** — the merged `models.py` does not define it, and the wired eval harness deliberately runs without it. The fork `CallAnalysis` **collides by name and table (`crm_callanalysis`) with swapnil's incompatible `CallAnalysis`** in kept `crm/0016` (rules/score/flags/llm). Field-level diff lives in `docs/repository/CALL_ANALYSIS_RECONCILIATION.md`. |
| `0011_lead_deleted_at_lead_deleted_by_lead_is_deleted` | Fork soft-delete triple on `Lead` | Superseded by swapnil's archive design: `Lead.is_archived`/`archived_at` (kept `crm/0014`) + the `SuppressedNumber` purge path |
| `0012_evalrun_evalresult` | `EvalRun`/`EvalResult` persistence for the eval harness | Deferred to Phase 2 with `AgentPrompt`; the ported harness (`voice/eval/*`, `manage.py eval_agent`) degrades gracefully without these models |

### Removed from `tenants` (12 files)

| Fork migration | Why removed / where it went |
|---|---|
| `0004_tenantconfig_telnyx_fields` | Per-tenant `telnyx_api_key`/`telnyx_from_number`/`telnyx_texml_app_id`/**`telnyx_tts_voice`**. Collides with kept `tenants/0004` (see §4). Telnyx credentials are env-level in the merged code (`settings.TELNYX`: `TELNYX_API_KEY`, `TELNYX_FROM_NUMBER`, `TELNYX_TEXML_APP_ID`, `TELNYX_ACCOUNT_SID`, …); only `telnyx_tts_voice` survives per-tenant, via the kept `0004`. |
| `0005_subscription_monthly_email_and_more` | Built on fork `Subscription` state; the kept billing model is swapnil's `Subscription` (`tenants/0002`) with `PLAN_LIMITS` |
| `0006_tenantconfig_voice_mode` | Speech-to-speech mode toggle — the option was removed from Settings on this branch (`4c8d2c5`); field absent from merged models |
| `0007_tenantconfig_vad_silence_ms` | Turn-taking/VAD tuning — the fbnayem turn-taking work is a *later-phase* port; field absent from merged models |
| `0008_tenantconfig_telnyx_account_sid` | Per-tenant Telnyx SID → env `TELNYX_ACCOUNT_SID` |
| `0009_systemlog` | Fork `SystemLog`; kept equivalent is `AuditLog` (`tenants/0002`) |
| `0010_platformsetting_gemini_api_key_and_more` / `0011_remove_platformsetting_gemini_api_key_and_more` | Add-then-remove Gemini-key experiment (net no-op pair); merged `PlatformSetting` has no such field |
| `0012_alter_tenantconfig_agent_name` | Alter on fork field state |
| `0013_tenantconfig_business_facts` | Fork "business facts" KB field; merged KB path is `KnowledgeSource` + `crm.KnowledgeChunk` RAG |
| `0014_knowledgesource_content_alter_knowledgesource_kind` | Adds a `content` field the merged `KnowledgeSource` does not have |
| `0015_enable_ai_scoring_default_on` | Data migration flipping a fork-only scoring flag |

---

## 4. The duplicate `telnyx_tts_voice` column risk (resolved)

Both sides independently added the **same column** to `tenants_tenantconfig`, in
same-numbered but differently-named migrations that both descend from `tenants/0003`:

- **Fork** `tenants/0004_tenantconfig_telnyx_fields` (generated 2026-07-09):
  `AddField(tenantconfig, telnyx_tts_voice, CharField(blank=True, max_length=80))`
  (plus the three per-tenant credential fields).
- **Kept** `tenants/0004_voicesample_tenantconfig_telnyx_tts_voice_and_more`
  (generated 2026-07-13):
  `AddField(tenantconfig, telnyx_tts_voice, CharField(blank=True, default='Telnyx.NaturalHD.astra', max_length=80))`
  (plus `VoiceSample`).

Had both files been kept, Django would see two graph nodes with **no textual conflict for
git to flag** — and any linearization (including a `--merge` node) would execute **both
`AddField` operations**, so the second one fails with `DuplicateColumn` (Postgres
`42701`) on every fresh migrate. The two definitions also disagree on the default, so
even "fake-applying" one is not clean. **Resolution:** the fork file was deleted at the
reconciliation merge; exactly one migration in the tree now adds `telnyx_tts_voice`, and
the merged `TenantConfig.telnyx_tts_voice` matches the kept migration (default
`Telnyx.NaturalHD.astra`).

The same collision pattern existed in `crm`: fork `crm/0010` and swapnil's `crm/0016`
**both `CreateModel("CallAnalysis")`** — same table name `crm_callanalysis`, incompatible
schemas — which would fail with "table already exists" (or leave whichever schema ran
first, silently wrong for the other code path).

---

## 5. Why `makemigrations --merge` was insufficient

`--merge` is designed for *disjoint* changes that merely diverged in graph order: it
writes an **empty merge migration** whose `dependencies` are the conflicting leaves. It
performs **no operation-level reconciliation**. With both chains present
(`crm`: fork-`0012` vs swapnil-`0016`; `tenants`: fork-`0015` vs swapnil-`0006`),
`migrate` would first refuse with *"Conflicting migrations detected; multiple leaf
nodes"* and suggest `--merge` — but accepting that suggestion would have produced:

1. **Duplicate DDL** — both `tenants/0004`s add `telnyx_tts_voice`; fork `crm/0010` and
   swapnil `crm/0016` both create `crm_callanalysis` (§4). The merge node happily orders
   them; the database then rejects the second operation. Every fresh environment and CI
   run breaks.
2. **Migration state ≠ `models.py`** — the fork migrations materialize `AgentPrompt`,
   `EvalRun`, `EvalResult`, `SystemLog`, and fork-only `TenantConfig` fields that the
   merged `models.py` deliberately does not define. The very next `makemigrations` would
   emit destructive `RemoveField`/`DeleteModel` drift, and
   `makemigrations --check` (our CI gate) would fail permanently.
3. **Irreconcilable same-name models** — two different `CallAnalysis` definitions cannot
   coexist in one app regardless of graph order; that is a *design* conflict `--merge`
   has no vocabulary for. It required a human decision (swapnil's rules/score/flags
   design kept; fork design recorded in `CALL_ANALYSIS_RECONCILIATION.md` for Phase 2).
4. **Same-number files** (two `0004/0005/0006` in `tenants`, two `0010/0011/0012` in
   `crm`) would persist forever in the tree, breaking the numbering convention and every
   "migrate to `0005`"-style operator instruction.

Hence the actual resolution: **pick one lineage** (swapnil's, because it was the mature
trunk with the larger applied installed base), delete the fork chain, and re-port fork
features as code on top of the kept schema.

### Operational consequence

- Databases on the **kept lineage** (swapnil trunk / this branch) upgrade in place:
  `manage.py migrate` applies `crm 0001→0016`, `tenants 0001→0006` cleanly.
- Databases that ever applied the **fork chain** (dev SQLite files) are **not upgradable
  in place** — their `django_migrations` rows name files that no longer exist and their
  schema contains fork-only columns/tables. Recreate them (`migrate` into a fresh DB).

---

## 6. Nullable tenant-FK state (current, deliberate)

Every tenant FK on the 14 business models is **nullable** (`null=True, blank=True`,
`on_delete=CASCADE`, indexed) — via `crm.models._tenant_fk()` or the equivalent explicit
FK on `Lead`:

| Added by | Models |
|---|---|
| `crm/0005` (AddField to live tables) | `Lead`, `Consent`, `CallLog`, `Appointment`, `Message`, `SheetSource`, `KnowledgeChunk` |
| `crm/0006` (born with FK) | `Task`, `TimeOff`, `GoogleAccount`, `GoogleCalendarEvent` |
| `crm/0013` | `SlotHold` |
| `crm/0014` | `SuppressedNumber` |
| `crm/0016` | `CallAnalysis` |

Why it stays nullable **for now**:

- The FKs were added to already-populated tables (`crm/0005`); nullable was the safe
  rollout, with `crm/0007` backfilling pre-tenant rows (single tenant → that tenant;
  otherwise a suspended `legacy` tenant so real tenants never see them).
- Application code always sets `tenant` and always filters by it (tenant isolation is
  enforced at the query layer — see `api/tests/test_isolation.py`).
- Tightening to `NOT NULL` is a schema change with production-data risk and is
  **deferred to a production-foundation phase** (per the Phase 1 plan, 1D explicitly
  does *not* make tenant FKs non-null).

Guard in the meantime: **`manage.py audit_tenant_integrity`** (Phase 1D, read-only)
reports NULL-tenant rows and cross-tenant FK inconsistencies (child tenant ≠ parent
tenant across `Consent/CallLog/Appointment/SlotHold/Message → Lead`,
`CallAnalysis → CallLog`, `SlotHold/Message → Appointment`, plus user↔tenant membership
mismatches on the calendar models). `--json` for machines, `--strict` for CI. It makes
no writes. Note: `SiteSetting` is a global singleton with no tenant FK (per-tenant
settings live on `TenantConfig`) and is out of audit scope; the nullable `user` FKs on
calendar models are likewise intentional.

---

## 7. Re-verify at any time

```bash
cd backend
venv/Scripts/python.exe manage.py showmigrations crm tenants   # one linear chain each
venv/Scripts/python.exe manage.py makemigrations --check --dry-run   # exit 0 = no drift
venv/Scripts/python.exe manage.py migrate --plan               # interleaved apply order
venv/Scripts/python.exe manage.py audit_tenant_integrity --strict    # data-level integrity
```

Reference SHAs: `main=874e637` (Phase 0) · `swapnil/v1.2=81327dc` · fork tip
`ac73cd0` (`feat/voice-agent-phase1b-complete`) · reconciliation merge `f9e95bd` ·
`origin/merge/phase1b=fe015b3` · branch tip at time of writing `fc72893`.
