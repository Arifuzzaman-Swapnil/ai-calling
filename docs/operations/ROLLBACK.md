# Runbook: Application Rollback

## Purpose
Roll the production stack back to a previous known-good image SHA after a bad deploy, or decide
that a feature-flag flip is the safer, faster lever. Covers finding the last good SHA, executing
`scripts/rollback.sh`, migration handling, and verification.

## Preconditions
- SSH access to the production VPS with rights to run `docker compose`.
- GHCR pull access to `ghcr.io/<owner>/ai-calling` (images are SHA-tagged by release.yml).
- Staff API token for `/api/admin/flags` (kill switches) if flag rollback is chosen instead.
- Production runs the overlay: `docker compose -f docker-compose.yml -f docker-compose.prod.yml`
  with env `REGISTRY=ghcr.io/<owner>/ai-calling` and `TAG=<git sha>`.
- Never hardcode container names — they are compose-project-prefixed. Use `docker compose ps`.

## Detection — are you in a rollback scenario?
You likely need a rollback if, shortly after a deploy:
- `/api/health/ready` returns 503, or `/api/meta` shows the new `git_sha` alongside error spikes
  in Sentry with new `correlation_id` patterns.
- Smoke checks fail: `/api/meta` `git_sha` != `/voice/meta` `git_sha` != deployed TAG.
- Calls fail mid-flow (Django↔relay TwiML contract mismatch), or Celery DeadLetter rows spike
  (`manage.py replay_dead_letters --list`).

First ask: **is the harm caused by a feature, or by the build?** If a single behavior is bad
(e.g. retries dialing wrongly, one provider misbehaving), prefer a kill switch — see below.

## Prefer a kill switch when possible (zero-deploy lever, propagates ≤5s, audited)
Flip the **narrowest** flag that stops the harm via `POST /api/admin/flags`
`{"key": "<key>", "enabled": false, "note": "INC-<n>"}`:
- `emergency_stop` (everything), `outbound_calls`, `messaging`, `calendar_writes`,
  `recording_ingestion`, `recording_downloads`, `kb_ingestion`,
  `provider:twilio|telnyx|retell`, `sample_twiml`, `function_endpoints`,
  `auto_retries`, `auto_reminders`.
- Per-number: `POST /api/admin/suppress-number {"phone": "...", "tenant_slug": "..."}`.
- Per-tenant: `POST /api/admin/tenants/<id>/suspend`.
Choose a rollback instead when the regression is structural: startup failures, broken
Django↔relay contract, auth/serialization bugs, or anything a flag does not gate.
Compliance gates (DNC/consent) are never bypassed by flags — do not try.

## Procedure

### 1. Identify the previous good SHA
1. On the VPS, capture what is currently running:
   `curl -s https://<prod-host>/api/meta` and `.../voice/meta` → note current `git_sha`.
2. Find the prior good SHA (any of):
   - `git log --oneline -n 10 origin/main` — the commit before the bad one.
   - The last successful `deploy.yml` run for production in GitHub Actions (its TAG).
   - GHCR tag list for `ghcr.io/<owner>/ai-calling` (SHA tags pushed by release.yml).
3. Confirm the image exists: `docker pull ghcr.io/<owner>/ai-calling/<image>:<previous-sha>`
   (or trust rollback.sh to pull; a missing tag will fail fast).

### 2. Execute the rollback — ALL services together
```
cd /opt/ai-calling            # deploy root on the VPS
scripts/rollback.sh <previous-sha>
```
This redeploys django_api, fastapi_relay, celery_worker, celery_beat (and nginx if image-based)
at the previous SHA. **Partial rollbacks are forbidden**: Django and the relay share the TwiML
contract and all Python services ship from ONE backend image — mixing SHAs desynchronizes call
flow and worker task signatures.
4. Watch it come up: `docker compose -f docker-compose.yml -f docker-compose.prod.yml ps`
   and `docker compose ... logs -f --tail=100 django_api fastapi_relay`.

### 3. Migration handling
- **Do NOT reverse-migrate production. Ever.**
- Phase 2 policy: migrations are additive, so old code runs safely on the newer schema —
  rolling back the app image alone is sufficient.
- If the bad release included an irreversible/destructive migration: rollback is not an option
  for that change — **forward-fix**. Cut a fix commit on `main`, let CI (tests + 68% coverage +
  migration-safety job) and release.yml produce a new SHA, deploy that via deploy.yml
  (staging → smoke → manual approval → prod). Use kill switches to contain harm meanwhile.

## Verification
1. SHA equality (the deploy smoke contract):
   `curl -s https://<prod-host>/api/meta | jq .git_sha` ==
   `curl -s https://<prod-host>/voice/meta | jq .git_sha` == `<previous-sha>`.
2. `curl -s -o /dev/null -w '%{http_code}' https://<prod-host>/api/health/ready` → `200`
   (DB SELECT 1 + Redis ping). Also check `/api/health` and `/voice/health`.
3. Workers: `GET /api/health/workers` (staff) shows celery responding; celery_beat container up.
4. On **staging**, run one happy-path booking end-to-end (test lead → call → slot hold →
   confirmation) and confirm no new DeadLetter rows: `manage.py replay_dead_letters --list`.
5. Re-enable any kill switches you flipped during containment (each flip is in the AuditLog).
6. Watch Sentry for 15 minutes; the reconciliation beat task (15m) will auto-repair stale
   holds/stuck messages left over from the bad window.

## Rollback / Escape hatch
- Rollback itself failed to start (image missing, crash loop): re-run `scripts/rollback.sh`
  with the SHA one deploy earlier; the same all-services rule applies.
- Nothing healthy to roll to: `POST /api/admin/flags {"key":"emergency_stop","enabled":true}`
  (if the API is up) to stop all calling/messaging, then forward-fix on a new SHA.
- API completely down and calls still being placed: stop the dialing services directly —
  `docker compose ... stop celery_beat celery_worker fastapi_relay` — then diagnose.
- Failed tasks from the bad window: `manage.py replay_dead_letters --list` then `--id N` /
  `--task NAME` to replay, or `--discard`. `manage.py repair_stuck_holds --execute` for
  stale SlotHolds; `manage.py check_tenant_integrity` if data drift is suspected.

## Escalation
- P1 (calls or DB unavailable) if rollback does not restore service within 15 minutes —
  page the secondary on-call and the deploy owner of the bad SHA.
- P0 immediately (page, flip `emergency_stop`) if the regression caused wrong calls to real
  leads, a DNC/consent violation, or cross-tenant data exposure.
- Include in the page: bad SHA, rolled-back SHA, flags flipped, `X-Request-ID` /
  `correlation_id` samples, and links to the Sentry issues and AuditLog entries.
- File the incident record and schedule the post-mortem; irreversible-migration forward-fixes
  must reference ADR-002 scheduler constraints if celery_beat behavior was involved.
