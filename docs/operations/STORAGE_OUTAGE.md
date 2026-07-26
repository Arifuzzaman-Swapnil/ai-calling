# Runbook: Protected-File Storage Outage (Recordings / KB Media)

## Purpose
Recover from failure of protected-file storage in either mode:
- **(a) Local `media_volume`** (default): disk full or mount loss. Recordings fail to store
  (`recording_status=failed`), KB uploads return 500. Calls themselves are unaffected — recording
  is best-effort by design.
- **(b) S3 mode** (`RECORDINGS_S3_BUCKET` set): bucket outage or credential failure.

## Preconditions
- SSH access to the VPS and permission to run `docker compose`.
- Staff API token (for `/api/admin/flags` and `/api/health/dependencies`).
- Access to Sentry and the provider console (S3 / cloud storage) if in S3 mode.
- Know which mode you are in: `docker compose -f docker-compose.yml -f docker-compose.prod.yml exec django_api env | grep RECORDINGS_S3_BUCKET` — empty/unset means local `media_volume`.

## Detection
1. Sentry errors: "Recording download failed", storage write exceptions, KB upload 500s.
2. Reconciliation beat task (every 15m) reports non-zero `missing_objects` counts in logs.
3. `CallLog` rows with `recording_status=failed` accumulating (visible in Django admin).
4. `GET /api/health/overview` (staff-only) shows `object_storage` as `unavailable`, with the
   backend, bucket and retention window in `meta`. The System health page renders the same
   thing at `/ops/health`.
   `/api/health/ready` deliberately stays **200**: recording is best-effort by design, so a
   bucket blip must not pull the API out of the load balancer and cut live calls.
   (Before Phase 3 this section pointed at `/api/health/dependencies`, which has never had a
   storage probe — that endpoint is left alone precisely because it must not perform the
   write this check does.)
5. Local mode: `df -h` shows the media mount at 100%, or the mount is gone entirely.

## Procedure

### Step 0 — Stop serving bad audio (only if corrupt files are being served)
If users report corrupt/truncated playback, disable downloads while you repair:
```
POST /api/admin/flags  {"key": "recording_downloads", "enabled": false, "note": "storage outage <date>"}
```
Propagates in ≤5s and is audited. New recordings can be ingested separately; leave
`recording_ingestion` ON unless writes are actively corrupting data.

### Step A — Local media_volume: disk full / mount loss
1. Check disk: `df -h` and `docker system df` on the VPS.
2. Free space fast (safe order):
   - `docker image prune -af --filter "until=168h"` (old SHA-tagged images).
   - Remove expired local backups beyond `BACKUP_RETENTION_DAYS` under `$BACKUP_DIR` only if
     offsite copies exist (`rclone ls $BACKUP_REMOTE` to confirm).
   - Do NOT delete files inside `media_volume` by hand — retention is handled by the
     `purge_expired_recordings` beat task (24h).
3. If the mount is lost (volume not attached), fix the mount at the host level, then restart the
   affected services:
   `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d django_api fastapi_relay celery_worker`
   (Never hardcode container names — service names only; real names are project-prefixed.)
4. If disk must be expanded, expand at the VPS provider, then `resize2fs`/provider procedure, then
   restart services as above.

### Step B — S3 mode: bucket or credential outage
1. Confirm from the provider console whether it is a bucket outage (provider-side) or credential
   rotation/expiry (our side).
2. Credentials: update the S3 env vars in the prod env file, then redeploy the same TAG:
   `REGISTRY=ghcr.io/<owner>/ai-calling TAG=<current sha> docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`
3. Provider-side outage: nothing to fix locally; keep `recording_downloads` off if serving fails,
   and wait it out. Failed stores land in the DeadLetter table for replay (Step C).

### Step C — Recover recordings that failed during the outage
1. **Time-critical:** carrier recording URLs expire after ~72h. Recordings already marked
   `recording_status=failed` are NOT auto-refetched.
2. List failed storage tasks captured in the dead-letter table:
   `docker compose ... exec django_api python manage.py replay_dead_letters --list`
   Replay by id (`--id N`) or by task name (`--task fetch_telnyx_recording_task`).
3. For recent calls not in the dead-letter table, re-pull directly while carrier URLs are live by
   enqueueing `fetch_telnyx_recording_task` with the `call_sid` (Django shell:
   `python manage.py shell` → `fetch_telnyx_recording_task.delay(call_sid=...)`).
4. Recordings older than ~72h whose carrier URL has expired are unrecoverable — document them in
   the incident record; the reconcile task will not resurrect them.
5. Check for silently-lost objects. **Use `--dry-run` during an active outage:**
   ```
   python manage.py verify_stored_objects --dry-run --sample 200
   ```
   The sweep FLAGS missing objects (`recording_status=failed`, `recording_error=object_missing`)
   — it does not repair them, and running it without `--dry-run` mid-outage permanently
   records a transient failure as data loss. Storage-unreachable rows are reported separately
   and never flagged, so re-run once the backend is healthy.
6. Retry individual failed ingestions from the dashboard: open `/calls/<id>` and use
   **Retry ingestion** (audited). Twilio retries replay the persisted
   `recording_source_url`; Telnyx re-derives a fresh URL from its Recordings API.

## Verification
1. Reconcile task (or next 15m run) reports `missing_objects: 0` and no stuck pending recordings.
2. New test: place a staging call or upload a KB file — object stored, no 500.
3. Download a recent recording through the app (auth-proxy path — nginx `/media/` is
   internal-only; recordings are served via the Django auth proxy, never fetched from nginx
   directly). Audio plays and `recording_sha256` verifies.
4. `GET /api/health/overview` shows `object_storage: healthy` **and the expected bucket** —
   confirm staging is not pointed at the production bucket. Sentry error rate back to baseline.
5. If you disabled it, re-enable downloads:
   `POST /api/admin/flags {"key": "recording_downloads", "enabled": true, "note": "storage restored"}`

## Signed-URL specific failures
Only relevant when `RECORDINGS_S3_SIGNED_URLS=True` (see `OBJECT_STORAGE.md` §4).

| Symptom | Cause |
|---|---|
| `SignatureDoesNotMatch` | Host clock skew — check `timedatectl`. |
| Player shows an opaque network error, curl works | Missing/incorrect bucket CORS for the dashboard origin. |
| `AccessDenied` on a freshly issued URL | TTL too short for a slow client, or the token lost `s3:GetObject`. |

Note: turning `recording_downloads` off stops **new** URLs being minted but does **not**
revoke URLs already issued. The TTL (`RECORDINGS_S3_SIGNATURE_TTL`, default 300s) is the
blast radius.

## Rollback / Escape hatch
- If a redeploy (e.g. S3 env change) made things worse: `scripts/rollback.sh <previous-sha>` —
  rolls ALL services back together (partial rollbacks forbidden; Django + relay share the TwiML
  contract).
- If storage keeps flapping, leave `recording_downloads` off and, if ingestion is corrupting
  data, flip `recording_ingestion` off too. Calls continue normally — recording is best-effort.
- Never bring services up in a restore/drill environment without first blanking carrier creds
  (`TWILIO_*`/`TELNYX_*`/`RETELL_*`) and keeping `celery_beat` stopped — the retry sweep dials
  real leads.

## Escalation
- This is **P2** (degraded integration) while calls flow normally. Escalate to **P1** if KB
  uploads blocking a tenant's go-live or if storage failure starts affecting call handling.
- If corrupt audio was served to tenants, or recordings subject to compliance retention were
  lost, notify the compliance owner and record affected CallLog ids in the incident.
- Include correlation ids (`X-Request-ID`, flows API→Celery→Sentry→DeadLetter) in the incident
  ticket. Page the on-call lead if recovery via Step C cannot complete inside the ~72h carrier
  URL window.
