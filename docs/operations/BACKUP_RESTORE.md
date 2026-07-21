# Runbook: Backup & Restore (with Calling-Safety Gates)

## Purpose
How backups are taken for the AI-calling CRM, how to verify they are fresh, and the exact
procedure to restore a backup into a CLEAN staging environment without dialing real leads.

**RPO/RTO:** RPO = backup cadence, 1 hour by default (minutes if managed-Postgres PITR is used).
RTO ≈ 1–2 hours for a full restore drill following this runbook.

## Preconditions
- SSH access to the VPS (or a fresh restore host with Docker + Compose installed).
- Access to the org password manager entries: `.env` escrow, `FIELD_ENCRYPTION_KEY`,
  `BACKUP_GPG_RECIPIENT` private key, rclone config for `BACKUP_REMOTE`.
- The git repo (deployment manifests: `docker-compose.yml`, `docker-compose.prod.yml`,
  `scripts/`) — everything else is data, this is code.
- Never restore over production. Restores go into a fresh host or a new compose project name.

## What Is Backed Up
1. **Postgres** — `scripts/backup_db.sh` on an hourly cron: `pg_dump` custom format, piped into
   `gpg` (recipient `BACKUP_GPG_RECIPIENT`), shipped offsite with `rclone` to `BACKUP_REMOTE`.
   Local retention `BACKUP_RETENTION_DAYS` (default 14). Managed-Postgres PITR must ALSO be
   enabled at the provider — it is the low-RPO layer; dumps are the portable/offsite layer.
2. **Media** (recordings, KB files) — compose `media_volume`, or S3 when
   `RECORDINGS_S3_BUCKET` is set. Backed up via rclone/tar on the same offsite remote.
3. **Secrets escrow** — production `.env`, `FIELD_ENCRYPTION_KEY`, and
   `FIELD_ENCRYPTION_KEYS_PREVIOUS` live in the org password manager. Losing ALL Fernet keys
   makes tenant carrier/Google creds unrecoverable (re-enter from provider portals).
4. **Manifests** — compose files, scripts, workflows are in git; the deployed image is
   `ghcr.io/<owner>/ai-calling:<sha>` from `release.yml`.

## Detection (backup freshness)
- `scripts/backup_db.sh` writes `$BACKUP_DIR/last_success` on success. Alert fires if it is
  older than 2× cadence (2h). Check by hand:
  ```
  stat -c %y "$BACKUP_DIR/last_success"
  rclone lsl "$BACKUP_REMOTE" | tail -5
  ```
- If stale: check cron logs, disk space, gpg key presence, rclone auth. Fix and re-run
  `scripts/backup_db.sh` manually before closing the alert.

## Procedure: Restore into CLEAN staging

> ⚠ **CALLING-SAFETY GATES (ADR-002).** The restored DB contains real leads with
> `next_retry_at` in the past. If Celery Beat (or the relay's dev scheduler) starts with real
> carrier creds, the retry sweep WILL auto-dial real people. Gates 1–2 are mandatory and come
> before any data touches the host.

1. **Fresh host / fresh compose project.** New VPS or, at minimum, a new compose project name
   (`COMPOSE_PROJECT_NAME=restore-drill`). Clone the repo at the SHA you intend to run:
   ```
   git clone <repo> && cd ai-calling && git checkout <sha>
   ```
2. **Blank ALL carrier creds and keep schedulers dead.** In the staging `.env`:
   - Set every `TWILIO_*`, `TELNYX_*`, `RETELL_*` variable to empty.
   - Ensure `SCHEDULER_ENABLED` is unset or `false` (dev-only relay scheduler).
   - Do NOT start `celery_beat` or `celery_worker`. Bring up only db/redis/api:
   ```
   docker compose --profile staging-db up -d db redis
   docker compose up -d django_api fastapi_relay nginx
   ```
   Confirm: `docker compose ps` shows no `celery_beat` / `celery_worker` containers.
3. **Restore the dump.** Fetch the latest encrypted dump and pipe it in (staging `db` shown;
   for a managed target use its `DATABASE_URL`):
   ```
   rclone copy "$BACKUP_REMOTE/<latest>.dump.gpg" .
   gpg -d <latest>.dump.gpg | docker compose exec -T db \
     pg_restore -U postgres -d app --clean --if-exists --no-owner
   ```
4. **Set the ORIGINAL encryption key.** In `.env`, set `FIELD_ENCRYPTION_KEY` to the key that
   was primary when the backup was taken, or put that key into
   `FIELD_ENCRYPTION_KEYS_PREVIOUS` (comma list) alongside a new primary. Restart `django_api`
   after changing it.
5. **Migrate.** Migrations are additive (Phase 2 policy), so newer code on the dumped schema is
   safe:
   ```
   docker compose exec django_api python manage.py migrate
   ```
6. **Integrity checks (all must pass):**
   ```
   docker compose exec django_api python manage.py check_tenant_integrity
   docker compose exec django_api python manage.py rotate_encrypted_fields --dry-run
   ```
   - `rotate_encrypted_fields --dry-run` must report zero BROKEN values (proves the Fernet key
     is right; `enc:v2:` tokens decrypt).
   - Log into Django admin; spot-check a tenant, its leads, and the AuditLog.
   - Compare record counts vs. source for key tables (Lead, CallLog, UsageRecord):
     `SELECT count(*) FROM ...` on both sides.
   - Spot-check a few `recording_sha256` values against the restored media_volume/S3 objects.
   - `curl -fsS localhost:8000/api/health/ready` returns 200; `/api/meta` shows the expected
     git_sha/environment.
7. **Only now decide about workers.** If the drill requires Celery, first re-verify Gate 2
   (creds still blank), then start `celery_worker` only — with test/sandbox carrier creds if
   call paths must be exercised. `celery_beat` stays off unless the drill explicitly needs the
   sweep, and never with production carrier creds. Check `/api/health/workers` after start.

## Verification
- Steps 6 checks pass; `/api/health/ready` = 200; admin usable; no BROKEN encrypted fields.
- `docker compose ps` still shows no beat container (unless explicitly enabled in step 7).
- Zero outbound call attempts in CallLog newer than the restore timestamp.

## Rollback / Escape hatch
- The drill environment is disposable: `docker compose down -v` and delete the host/project.
- If a scheduler was started by mistake: immediately
  `docker compose stop celery_beat celery_worker`, then flip
  `POST /api/admin/flags {"key":"emergency_stop","enabled":true}` on the staging API, and audit
  CallLog for any dialed numbers (treat any real dial as a P0 — mass wrong calls).
- If the dump is corrupt or the key is wrong (BROKEN values everywhere), take the previous
  hourly dump from `BACKUP_REMOTE`, or fall back to provider PITR to a point-in-time.

## Escalation
- Backup freshness alert unresolved > 4h, or restore drill fails integrity checks: page the
  on-call platform engineer (P1 — backups are the last line).
- Any real lead dialed during a restore: P0 — page immediately, `emergency_stop` on the
  offending environment, follow the incident runbook, preserve AuditLog and correlation IDs.
- Suspected loss of all Fernet keys: P1; carrier/Google creds must be re-entered from provider
  portals per tenant — start tenant comms early.
