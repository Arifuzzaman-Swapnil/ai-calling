# Phase 3 Completion Report — Operational Dashboard & Remaining Phase 2 Work

**Branch:** `fix/phase1b-merge-audit-fixes`
**Developer:** Arifuzzaman Swapnil
**Roadmap:** `AI_Calling_Platform_Combined_Development_Roadmap.md`, Phase 3 (P3-01 … P3-10)
**Format:** Appendix D

---

## 1. Executive summary and phase verdict

**Verdict: `PASS_WITH_DOCUMENTED_DEFERRED_RISKS`.**

Nine of the ten Phase 3 tasks are code-complete with tests. The tenth (P3-10, live staging
certification) is **extended and ready to execute but not executed**, because it requires
infrastructure the developer does not control — a staging VPS with TLS, real carrier numbers
with billing, and an object-storage account. That was the agreed scope at the outset.

The starting point was `docs/ROADMAP_GAP_ANALYSIS.md`: *0 of 61 roadmap tasks implemented,
46 partial, 15 missing*, with Phase 3 graded **9 partial / 1 missing** and the headline
finding that "the React dashboard has no page for any operational control."

There are now six operator pages, and every P3 backend surface has a consumer.

| Task | Verdict | What landed |
|---|---|---|
| **P3-01** Shared idempotency | ✅ | `calendar:create` + `usage:record` on the ledger; all six operation types enumerated, asserted and visible at `/ops/idempotency` |
| **P3-02** Feature flags | ✅ | `/ops/flags`; all five scopes writable from the UI, independent `sms`/`email` kills under `messaging`, `updated_by`, DELETE-to-default, **server-enforced** reason |
| **P3-03** Suppression | ✅ | `/ops/suppression`; the platform-wide enforcement bug fixed; creator/source; confirmed removal |
| **P3-04** System health | ✅ | `/ops/health`; four-state probes over 11 components; beat heartbeat; release/SHA-skew card |
| **P3-05** Dead letters | ✅ | `/ops/dead-letters`; shared service (CLI + API), typed bulk confirmation, redacted payloads |
| **P3-06** Logs | ✅ | Three correlation columns, ~20 filters, call lifecycle timeline, redacted CSV export |
| **P3-07** Recordings | ✅ | 10 stable failure codes, all 7 states rendered, `/calls/:id`, audited retry + delete |
| **P3-08** Object storage | ✅ code-complete | R2-compatible settings, signed URLs, two management commands, provisioning runbook, per-environment `.env` overlays |
| **P3-09** Blocking scans | 🟡 **report-only** | `verify-release` closes the unscanned-tag bypass; gate + expiring-exception mechanism built and tested, but **scans not yet failing the build** — see §12 |
| **P3-10** Certification | 🟡 **plan ready** | 29 → **68 rows across 8 sections**; blocked on provisioning — see §12 |

### Three defects found and fixed that were not on the roadmap

1. **Platform-wide suppression blocked nobody.** `SuppressedNumber.is_suppressed` filtered
   `tenant=tenant`, and every enforcement site passes a tenant — so a `tenant=NULL` row (the
   entire point of a *platform-wide* list) matched nothing. **Proven**: 3 of 7 new regression
   tests fail against the pre-fix code.
2. **The `calendar_writes` kill switch was defeated within 15 minutes.** Only
   `crm/tasks.py` checked the flag; `reconciliation.backfill_calendar_events` and
   `scheduler._reconcile_calendar` did not. **Proven**: reverting the fix makes the assertion
   fail `1 != 0`. `scheduler._reconcile_calendar` also had no row lock at all.
3. **Audit defect V3 — mid-call leads self-granted `voice_consent`.** That is the exact gate
   `can_call()` reads and the retry sweep dials on, so a lead the agent invented mid-call was
   authorized for future outbound marketing. The test asserting the *wrong* behaviour
   (`assertTrue(lead.voice_consent)`, commented "live-on-a-call consent preserved") is
   replaced. V1 was found **already fixed** upstream — the gap analysis was written against
   an older commit.

---

## 2. Tasks completed and deferred

**Completed:** P3-01 … P3-08, plus audit defects V1 (verified already fixed) and V3.
**Deferred:** P3-09 enforcement flip and P3-10 execution. Both are blocked on things outside
the repository, itemised in §12.

### 2.1 Second-pass requirement audit — four gaps found after the first "complete"

The table in §1 was written against the task list. A second pass audited it against the
**individual requirement bullets**, grepping the code rather than trusting the summary. That
downgraded the honest count from "8 of 10 complete" to **5 fully done**, and found four real
gaps in tasks already marked ✅. All four are now closed; each row's grep is the acceptance
evidence, and each flipped from the "before" value to the "after" value.

| Gap | Requirement bullet that was not met | Evidence before | Closed by | Evidence after |
|---|---|---|---|---|
| **G1** | P3-02 *"manage global, environment, tenant, user and percentage-rollout flags"* — the backend accepted all five scopes; **the UI could only write global**. Both `write.mutate` calls sent `{key, enabled, note}`. Overrides were displayed read-only and could be removed but never created. | `grep -c 'tenant_slug\|user_email\|rollout_percent\|environment' FeatureFlags.tsx` → **0** | Scope editor modal: scope selector, conditional target input, rollout percent, mandatory reason, client validation mirroring the server | → **13**, plus 5 page tests asserting the POST body per scope |
| **G2** | P3-02 enumerates *"emergency stop, outbound calls, **SMS, email**, recordings"* as separate controls — both channels gated on the single `messaging` key, so neither could be stopped alone | `consent.py:92,121` both read `messaging` | `sms` and `email` keys added, each checked as `messaging AND <key>` | 4 call sites at `consent.py:96,98,128,130`; 7 tests, including one pinning that a legacy `messaging=false` row still stops both |
| **G3** | P3-08 *"separate development, staging and production storage settings"* — the settings worked but appeared in no example file, so an operator could not discover them | `grep -c RECORDINGS_S3_… .env.example` → **0** | Storage block in `.env.example` with the three R2 gotchas inline, plus `.env.staging.example` and `.env.production.example` | → **3**, and two new committed per-environment overlays |
| **G4** | P3-09 *"require all mandatory checks before production approval"* — `deploy.yml` accepted **any** tag via `workflow_dispatch` with no proof a release had ever built or scanned it, so the approval gate was bypassable | `grep -c verify-release deploy.yml` → **0** | `verify-release` head job querying the GitHub API for a successful `release.yml` run at that SHA | → **3**; chain parsed from the YAML as `verify-release → staging → production`, with `permissions: actions: read` |

Two further gaps were assessed and **deliberately not closed**: signed URLs stay off by
default (§12 — the streaming proxy is where the `recording_downloads` kill switch, tenant
scoping and per-request download auditing run; a presigned URL is an unrevocable bearer
token), and the P3-09 scan flip still needs one real CI baseline. One remains **blocked**:
the Postgres concurrency run, §9–10.

---

## 3. Files created

**Backend** — `api/health_probes.py`, `api/health_views.py`, `api/dead_letter_views.py`,
`api/recording_views.py`, `api/csv_utils.py`, `crm/services/dead_letters.py`,
`crm/management/commands/verify_stored_objects.py`,
`crm/management/commands/migrate_media.py`, `api/tests/factories.py`, and seven test modules
(`test_suppression`, `test_idempotency_adoption`, `test_health_overview`,
`test_feature_flag_admin`, `test_dead_letters`, `test_log_filters`,
`test_recording_lifecycle`, `test_storage_backend`, `test_audit_gate`).

**Frontend** — `pages/ops/{Health,FeatureFlags,DeadLetters,Suppressions,Idempotency}.tsx`,
`pages/CallDetail.tsx`, `components/{ConfirmDialog,Pager,Card,StatePill,JsonBlock,Field}.tsx`,
`auth/RequireStaff.tsx`, `lib/errors.ts`, `test/{setup.ts,render.tsx}`, plus their tests.

**CI / docs** — `scripts/audit_gate.py`, `.github/security-exceptions.yml`,
`docs/operations/OBJECT_STORAGE.md`.

## 4. Files modified

Chiefly `api/urls.py`, `api/views.py`, `api/log_views.py`, `api/errors.py`,
`crm/models.py`, `crm/tasks.py`, `crm/services/{google_calendar,reconciliation,scheduler,
telephony,telephony_telnyx}.py`, `crm/utils/consent.py`, `tenants/{models,flags,audit,
usage,admin_views,urls,log_handler}.py`, `voice/recording.py`,
`config/{settings,celery,validation}.py`; on the frontend `api/client.ts`, `App.tsx`,
`components/{Sidebar,TopBar,RecordingPlayer}.tsx`, `pages/{Logs,Admin}.tsx`,
`vite.config.ts`, `package.json`; and `.github/workflows/{ci,release}.yml`,
`docs/operations/{STORAGE_OUTAGE,STAGING_CERTIFICATION}.md`.

## 5. Database migrations

All additive — `ADD COLUMN` (nullable or defaulted) or `CREATE INDEX`. **No
`[migration-ack]` required**; the CI gate greps the Postgres plan, where these are plain
`ALTER TABLE` (the `DROP TABLE` seen locally is SQLite's table-rebuild strategy).

| Migration | Adds |
|---|---|
| `crm/0027` | `SuppressedNumber.created_by`, `.source` |
| `crm/0028` | `DeadLetter` review/replay/category fields + `(tenant, status, -created_at)` index |
| `crm/0029` | `CallLog.correlation_id` |
| `crm/0030` | `CallLog.recording_error`, `.recording_source_url` |
| `tenants/0014` | `FeatureFlag.updated_by` |
| `tenants/0015` | `AuditLog.correlation_id`, `SystemLog.error_category` |

**Rollback:** every column is nullable/defaulted and read defensively, so the previous image
runs unchanged against the new schema. Reverse with `migrate crm 0026` / `migrate tenants 0013`.

## 6. API endpoints

| Method | Path | Auth |
|---|---|---|
| GET | `/api/health/overview` | `IsAdminUser` |
| GET/POST | `/api/admin/flags` · DELETE `/api/admin/flags/<id>` | `IsAdminUser` |
| GET | `/api/admin/suppressions` · POST `…/check` · DELETE `…/<pk>` | `IsAdminUser` |
| GET | `/api/admin/idempotency` · `…/<pk>` | `IsAdminUser` |
| GET | `/api/admin/dead-letters` · `…/<pk>` · POST `…/{replay,discard,review}` · POST `…/bulk` | `IsAdminUser` |
| GET | `/api/logs/calls/<pk>/timeline` · `/api/logs/export` | `IsAuthenticated`, tenant-scoped |
| POST | `/api/calls/<pk>/recording/{retry,delete}` | retry: staff or tenant admin · delete: staff |

## 7. Frontend pages

`/ops/health`, `/ops/flags`, `/ops/dead-letters`, `/ops/suppression`, `/ops/idempotency`
(all staff-only behind `RequireStaff`), `/calls/:id` (tenant-scoped), and an extended
`/logs`. Navigation gained **Operations** and **Account** sections.

Everything follows the design system extracted from `index.css` and the existing pages: no
`dark:` variants, no raw hex, no default-Tailwind palette, `.btn-*`/`.input`/`.table-wrap`
component classes only, the mandatory loading → error → empty ladder, and the fixed badge
formula `bg-<token>/15 text-<token>` with a neutral fallback so an unknown server value never
renders unstyled.

**One deliberate, documented deviation:** the codebase confirms destructive actions with
`window.confirm()`, which cannot collect a typed confirmation string or a required reason —
both mandated by P3-02/03/05/07. `ConfirmDialog` is therefore built **on top of the existing
`Modal`**, inheriting Escape/backdrop-click and the footer contract.

## 8. Permissions, tenant scoping and audit

- Every new admin endpoint is `IsAdminUser`. Tenant-facing ones go through the existing
  `_scope()` / `require_tenant`.
- **Cross-tenant access returns 404, not 403** on the call timeline and recording endpoints —
  a 403 confirms the record exists.
- New filters are applied **after** `_scope()`, so they can only narrow. A test asserts a
  tenant user filtering by another tenant's `lead_id` gets zero rows.
- Audited: `flag.set`, `flag.delete`, `number.suppress/unsuppress/suppress_lookup`,
  `deadletter.{replay,discard,review,bulk_*}` (**including from the CLI**, which previously
  wrote none despite the admin claiming "authorized, logged"), `recording.{retry,delete,
  download,idempotency_reset}`, `platform.log_export`, `platform.cross_tenant_action`.
- Never leaves the server: raw phone numbers, full phone hashes (12-char prefix only),
  recording sha256 digests (presence only), `recording_source_url`, worker hostnames,
  storage credentials, exception text (class names only), or tracebacks in CSV exports.

## 9–10. Tests and results

**Backend:** ~210 new tests across 9 modules; the full suite is **1106 tests**.
**Frontend:** **157 tests across 17 files**, from zero — there was no test runner before this
phase.

```
cd backend  && python manage.py check && python manage.py makemigrations --check --dry-run
            && python manage.py test
cd frontend && npm run typecheck && npm run test && npm run build
```

Full backend suite: **1106 run, all green except the 9 pre-existing failures unrelated to this
phase** (`FAILED (failures=3, errors=6, skipped=8)`) —
`backend/.env` ships `FIELD_ENCRYPTION_KEY=` with an **empty value**, so `tenants/fields.py:43`
raises for `test_secret_rotation` (5), `test_input_validation` (3) and `test_templates` (1).
CI is unaffected (it runs with `DJANGO_DEBUG=True`, which falls back to the settings default).
Fix locally:
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

**Regression tests verified to fail against the pre-fix code** (not merely written):
the global-suppression fix (3/7 fail), and the `calendar_writes` reconciler bypass (`1 != 0`).

**Postgres-gated — the one Phase 3 acceptance criterion still unobserved.** The whole
`TrueConcurrencyTests` class is `@skipUnless(_POSTGRES)`, so **7 of the 11 tests in
`test_concurrency.py` skip** on the local SQLite database — tests 1, 5, 7, 8, 9, 10 and 11,
covering double-booking, duplicate provider webhooks, lead dedup, usage double-counting,
duplicate calendar events, replay-after-success and concurrent ledger writes. (An earlier
draft of this report said three; that undercounted. SQLite takes `select_for_update()` as a
no-op, so a row-lock test there would pass without proving anything, which is why the skip
is correct rather than something to work around.) The four that do run are the deterministic
ones — hold expiry, reschedule-into-own-slot, cancellation, and DNC-blocks-retry — and they
pass.

They execute on the first CI run, which C1 made possible by adding `fix/**` and
`integrate/**` to the CI triggers. Attempting them locally is blocked: Docker is not
installed, and the local PostgreSQL 18 service authenticates every connection with
`scram-sha-256` (`pg_hba.conf` has no `trust` line) with no credential on file — no
`pgpass.conf`, and `backend/.env` carries only a commented `user:pass` placeholder.
**Until one of those runs, P3-01's "automated concurrency and replay tests pass" is written
and plausible, not observed.**

## 11. Screenshots and operational evidence

Not captured — no staging environment. §12 lists what is blocked.

## 12. Known limitations and risks

1. **P3-09 is report-only.** The gate, the expiring-exception mechanism and 24 tests exist and
   `release.yml` runs them, but with `--report-only`. Flipping it needs a real baseline, which
   needs one CI run on this branch. Removing two `--report-only` flags is the whole change,
   deliberately left as its own commit so `git log` records when the gate went live.
   **`Django==5.0.6` is past its support series and will almost certainly be the first
   blocking finding.**
2. **P3-10 is unexecuted.** 68 rows, 0 ticked.
3. **The signed-URL path has never run against a real bucket.** Exercised only through
   mocks; the three R2 compatibility rules are asserted against the settings shape.
4. **`/ops/idempotency` has no page test** and has never been rendered — typechecked and
   built only. The other five pages have tests.
5. **DRF throttling is per-gunicorn-worker.** `CACHES["default"]` is LocMem, so `login` and
   `public_write` limits are effectively `N_workers ×` the configured value. Pre-existing,
   **deliberately not changed here** — swapping the throttle backend inside a health feature
   would be an unreviewable behaviour change. Needs its own ticket.
6. **Audit defects V2, V4, V5 remain open** (unscoped `messages/send`, flags failing open,
   sync task calls in request paths). Agreed as separate tickets.
7. **The working tree contains parallel Phase 4 work** — `backend/intelligence/`,
   `ReviewQueue.tsx`, `LeadMemory.tsx`, `Questions.tsx`, the Campaign model, and edits to
   `voice/{agent,tools,postcall}.py`. **Separate these before committing** or the two phases
   tangle irreversibly.

### Blocked pending client provisioning

Roughly **$25–50/month** recurring, under **$150** one-time for a full certification pass.

| # | Item | Blocks |
|---|---|---|
| 1–2 | Staging VPS; DNS + TLS (nginx has one `listen 80`, no cert mount) | all of P3-10 — carriers require https |
| 3–4 | GHCR write + VPS read token; **repo visibility answer** (drives the CodeQL/SARIF decision); Environments with reviewers and branch protection | release/deploy, the approval gate |
| 5 | Cloudflare R2: 2 buckets, 2 scoped tokens, lifecycle + CORS rules | P3-08 cutover; rows 0.8, 7.11–7.14 |
| 6–9 | Twilio number + ConversationRelay; Telnyx number + TeXML app; Retell key; OpenAI key with billing | every §6 row |
| 10–11 | Sentry DSN per environment; SMTP credentials | rows 5.1–5.2, 7.2/7.3/7.6 |
| 12 | Two tester-owned numbers + **written approval that these are the only numbers to be dialed** | §6, 7.7, 7.8 |
| 13–14 | Offsite backup remote; a named certification approver other than the developer | 4.1, 5.3; the sign-off |

## 13. Deployment and rollback

Deploy normally via `deploy.yml`. Migrations are additive and backward-compatible, so the
schema can be migrated before the new image is live.

**New environment variables, all optional with safe defaults:** `MEDIA_ROOT`,
`RECORDINGS_S3_{ACCESS_KEY_ID,SECRET_ACCESS_KEY,DEFAULT_ACL,ADDRESSING_STYLE,
SIGNATURE_VERSION,SIGNED_URLS,SIGNATURE_TTL}`, `HEALTH_LIVE_PROBES`,
`HEALTH_CACHE_SECONDS`. Behaviour is unchanged if none are set.

**Rollback:** `scripts/rollback.sh <previous-sha>`. The previous image runs against the new
schema unchanged. Storage rollback is `migrate_media --direction s3-to-local`.

## 14. Documentation updated

`docs/operations/OBJECT_STORAGE.md` (new), `STORAGE_OUTAGE.md` (corrected — it pointed at
`/api/health/dependencies` for a storage probe that never existed there, and told operators
to run a `verify_stored_objects` command that did not exist), `STAGING_CERTIFICATION.md`
(split into template + per-run records; 29 → 68 rows).

## 15. Commit SHA and branch

Branch `fix/phase1b-merge-audit-fixes`. **Uncommitted at the time of writing** — the work is
staged for review, and the Phase 4 files listed in §12.7 must be separated first.

## 16. Independent verification checklist

- [ ] `grep -c "def ensure_event" backend/crm/services/google_calendar.py` → 1; all three
      former call sites route through it.
- [ ] Revert `is_suppressed` to `.filter(tenant=tenant)` → 3 of 7 tests in
      `test_suppression.py` fail. Restore.
- [ ] Revert `backfill_calendar_events` to `create_meet_event` →
      `test_flag_off_blocks_the_reconciliation_backfill` fails `1 != 0`. Restore.
- [ ] `test_all_six_operation_types_reach_the_ledger` passes; `/ops/idempotency` shows all six.
- [ ] Health secret-leak test: every probe raises an exception embedding a fake secret;
      neither it nor `Traceback` appears in the response.
- [ ] Corrupt a scan file → `audit_gate.py` exits **1** even with `--report-only`.
- [ ] A tenant user filtering `/api/logs/calls?lead_id=<other tenant's>` gets 0 rows.
- [ ] A tenant user requesting another tenant's `/api/logs/calls/<pk>/timeline` gets **404**.
- [ ] CSV export contains no `traceback` column, for staff too.
- [ ] Recording delete keeps the transcript and audits only the sha256 **prefix**.
- [ ] Every new page rendered beside `Logs.tsx` at the same viewport: identical header shape,
      tab pills, filter spacing, table density and badge tints.
