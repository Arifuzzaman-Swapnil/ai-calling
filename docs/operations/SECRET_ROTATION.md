# Runbook: Secret Rotation

## Purpose
Rotate the three secret classes in the AI-calling CRM without downtime or data loss:
1. `FIELD_ENCRYPTION_KEY` (Fernet key for `EncryptedTextField` — tenant carrier/Google creds)
2. Carrier/provider credentials (Twilio / Telnyx / Retell auth tokens)
3. `DJANGO_SECRET_KEY` and `RETELL_FUNCTION_TOKEN`

Also covers the compromised-credential fast path.

## Preconditions
- SSH access to the production VPS; write access to the prod env file used by
  `docker compose -f docker-compose.yml -f docker-compose.prod.yml`.
- Staff API token (for `/api/admin/flags`) and Django admin access.
- A fresh DB backup exists: check `$BACKUP_DIR/last_success` is < 2h old before key rotation.
- Know the current `TAG` (SHA) in service: `curl -s https://<host>/api/meta` → `git_sha`.
- Never lose ALL Fernet keys — encrypted tenant creds become unrecoverable (only fix: re-enter
  from provider portals).

## Detection
- Scheduled rotation (quarterly / offboarding), or
- Compromise signal: unexpected AuditLog entries, Sentry auth anomalies, provider portal alerts,
  Twilio webhook signature failures after a token change, or leaked secret in CI/logs.

---

## Procedure 1 — Rotate FIELD_ENCRYPTION_KEY
1. Generate a new key:
   ```
   docker compose exec django_api python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
2. Edit the prod env file:
   - `FIELD_ENCRYPTION_KEY=<NEW key>`
   - `FIELD_ENCRYPTION_KEYS_PREVIOUS=<OLD key>[,<any older keys>]`
   - Leave `ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=True` for now.
3. Rolling restart all Python services (they share one image/env):
   ```
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d django_api fastapi_relay celery_worker celery_beat
   ```
   Old rows still decrypt via the previous-keys list; new writes use the new key.
4. Preview the re-encryption:
   ```
   docker compose exec django_api python manage.py rotate_encrypted_fields --dry-run
   ```
   Note the pending count and any BROKEN values.
5. Execute (idempotent; BROKEN values are reported, never overwritten):
   ```
   docker compose exec django_api python manage.py rotate_encrypted_fields --execute --confirm=rotate
   ```
6. Re-run `--dry-run` — it must report **0 pending**. If BROKEN rows remain, see Rollback below.
7. Finalize: remove the old key from `FIELD_ENCRYPTION_KEYS_PREVIOUS`, set
   `ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=False`, and repeat the restart in step 3.

### Verification (Procedure 1)
- `rotate_encrypted_fields --dry-run` → 0 pending, 0 broken.
- `curl -fs https://<host>/api/health/ready` → 200.
- In Django admin, open a tenant's carrier settings — values render (decrypt) normally.
- Place one internal test call end-to-end (creds decrypt at dial time).

---

## Procedure 2 — Rotate provider credentials (Twilio/Telnyx/Retell)
Twilio webhook signatures are HMAC'd with the auth token — sequence matters.
1. (Optional, low-traffic window) Pre-announce: flip `provider:<name>` off via
   `POST /api/admin/flags {"key":"provider:twilio","enabled":false,"note":"token rotation"}`
   to pause new outbound dials on that provider (propagates ≤5s).
2. Rotate the token in the provider portal (Twilio Console / Telnyx Mission Control / Retell).
   Twilio offers a secondary token — promote it to avoid a gap.
3. Update the credential where it lives:
   - Platform-level: edit prod env (`TWILIO_*` / `TELNYX_*` / `RETELL_*`) and restart as in
     Procedure 1 step 3.
   - Per-tenant: update via the tenant Settings UI (stored encrypted; no restart needed).
4. Re-enable: `POST /api/admin/flags {"key":"provider:twilio","enabled":true}`.

### Verification (Procedure 2)
- Place one test call on the rotated provider; confirm the CallLog completes.
- Confirm inbound webhooks are ACCEPTED with the new signature (no 403s in django_api logs;
  Twilio signature validation uses the auth token — old-token requests will fail, expected).
- `GET /api/health/dependencies` (staff) shows the provider healthy.

---

## Procedure 3 — DJANGO_SECRET_KEY and RETELL_FUNCTION_TOKEN
Impact: rotating `DJANGO_SECRET_KEY` invalidates all sessions and signed tokens (password-reset
links, signed cookies, JWTs derived from it) — every user re-authenticates. Do it in a low-usage
window and tell support first.
1. Generate: `docker compose exec django_api python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`
2. Update `DJANGO_SECRET_KEY` in the prod env file.
3. For `RETELL_FUNCTION_TOKEN`: generate a new random token, update the env, AND update the
   token configured on the Retell side for function-call webhooks — both must change together or
   `fn_*` endpoints will 401 mid-call.
4. Restart all services (Procedure 1 step 3). Verify `/api/meta` and `/voice/meta` git_sha match.

### Verification (Procedure 3)
- Log in fresh via the SPA (old sessions correctly rejected).
- Run a test call that triggers a function call (e.g. booking) — relay→Django `fn_*` auth passes.
- `/api/health/workers` shows Celery responding.

---

## Compromised-credential fast path (P0/P1)
1. FIRST contain: `POST /api/admin/flags {"key":"provider:<name>","enabled":false}` — or
   `{"key":"emergency_stop","enabled":true}` if scope is unclear. ≤5s propagation.
2. Rotate at the provider portal immediately (kills the leaked token server-side).
3. Update env / tenant settings and restart (Procedures 2/3 as applicable).
4. Verify one test call + webhook signature acceptance.
5. Re-enable the flag; every flip is in the AuditLog.
6. Audit the exposure window: AuditLog entries, CallLog rows, provider portal usage logs between
   suspected leak time and rotation. DNC/consent gates are never flag-bypassed — but check for
   unexpected outbound volume; suppress any affected numbers via `/api/admin/suppress-number`.

## Rollback / Escape hatch
- Fernet rotation is additive: until step 7 of Procedure 1, reverting is just restoring the old
  env values and restarting. Never remove a key from `FIELD_ENCRYPTION_KEYS_PREVIOUS` until
  `--dry-run` shows 0 pending.
- BROKEN rows: means the row was encrypted with a key not currently in the env. Restore the
  correct old key into `FIELD_ENCRYPTION_KEYS_PREVIOUS`, restart, re-run
  `rotate_encrypted_fields --execute --confirm=rotate`. If the key is truly lost, re-enter the
  affected tenant creds from the provider portals.
- Provider rotation gone wrong (calls failing): flip `provider:<name>` off, restore the previous
  working token from the portal (or promote/demote Twilio secondary), verify, re-enable.
- Code-level issues surfaced during restarts: `scripts/rollback.sh <previous-sha>` — always all
  services together, never partial.

## Escalation
- Confirmed leak of carrier creds or Fernet keys with evidence of misuse = **P0**: flip
  `emergency_stop`, page the on-call lead, begin AuditLog forensics.
- Cannot decrypt tenant creds after all key-restore attempts = escalate to engineering lead;
  plan tenant-by-tenant re-entry of creds; notify affected tenants.
- Webhook signature failures persisting >15 min after rotation = P1 (inbound call handling
  degraded): engage provider support with correlation IDs (X-Request-ID) from rejected requests.
