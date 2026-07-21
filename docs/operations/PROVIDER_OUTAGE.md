# Runbook: Provider Outage (Twilio / Telnyx / Retell / OpenAI / Google)

## Purpose
Contain and recover from an outage or severe degradation of an upstream provider:
telephony carriers (Twilio, Telnyx), voice agent (Retell), LLM (OpenAI), or Google
Calendar. Goal: stop failed dials and noise fast with the narrowest kill switch,
then recover cleanly by replaying dead letters and letting reconciliation backfill.

## Preconditions
- Staff account with access to `POST /api/admin/flags` (kill switches are server-enforced and audited).
- SSH to the VPS; ability to run `docker compose ps` and `docker compose exec` (never hardcode container names — they are compose-project-prefixed).
- Know the current deployed SHA: compare `GET /api/meta` and `GET /voice/meta` (both report `git_sha`).
- Compliance gates (DNC/consent) are never bypassed by flags — do not attempt.

## Detection
You are in this scenario when you see one or more of:
1. Spike of CallLogs with "call could not be placed (ref …)".
2. Message rows stuck with `status=failed` (messaging outage).
3. Sentry burst of `TEMPORARY_EXTERNAL_FAILURE` (category `retryable`) — correlation ids link API → Celery → DeadLetter rows.
4. `GET /api/health/dependencies` (staff-only) shows the provider degraded while `GET /api/health/ready` is still 200 (DB/Redis fine).
5. Provider status pages confirm: status.twilio.com, status.telnyx.com, status.retellai.com, status.openai.com, status.cloud.google.com.
6. DeadLetter table filling with provider-call tasks (`manage.py replay_dead_letters --list`).

Classify: P2 (degraded provider / integration backlog). Escalate to P1 only if ALL outbound calling paths are down.

## Procedure

### Step 0 — Stop the harm (all provider types)
1. Flip the narrowest provider kill switch (propagation ≤5s via flag cache; lands in AuditLog):
   ```bash
   curl -s -X POST https://<host>/api/admin/flags \
     -H "Authorization: Bearer <staff-token>" -H "Content-Type: application/json" \
     -d '{"key": "provider:twilio", "enabled": false, "note": "INC-<id>: Twilio outage, failing fast"}'
   ```
   Keys: `provider:twilio`, `provider:telnyx`, `provider:retell`. With the flag off, calls fail fast and clean instead of hanging mid-dial.
2. If harm is broad or ambiguous, use `emergency_stop` first, then narrow down once scoped.

### Step 1 — Per-provider response

**Twilio or Telnyx (carrier) down:**
1. Flag `provider:<name>` off (Step 0).
2. Optionally cut over to the alternate carrier by changing `VOICE_PROVIDER` — this is an env change requiring a redeploy:
   ```bash
   # edit prod env, then:
   REGISTRY=ghcr.io/<owner>/ai-calling TAG=<current-sha> \
     docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
   ```
   Tradeoff: cutover restarts services (brief blip on live calls through the relay), and the alternate carrier's numbers/caller-ID and TwiML/TeXML paths must already be provisioned for the tenant. If the outage ETA is < ~1h, usually better to fail fast and wait.

**Messaging outage (either carrier's SMS):**
1. Flip `messaging` off to stop the failed-send noise:
   ```bash
   curl -s -X POST https://<host>/api/admin/flags -H "Authorization: Bearer <staff-token>" \
     -H "Content-Type: application/json" \
     -d '{"key": "messaging", "enabled": false, "note": "INC-<id>: carrier SMS outage"}'
   ```
2. The 10-minute SMS/email dedup window prevents duplicate sends on recovery.

**Retell down:** flip `provider:retell` off. New calls fail fast; check DeadLetter for webhook-driven tasks after recovery.

**OpenAI down/slow:** no flag flip required for the LLM itself — live calls degrade gracefully (the agent apologizes; `OPENAI_TIMEOUT=30s` bounds hangs). If degradation is bad enough that calls are worthless, flip `outbound_calls` off to stop dialing until recovery. Watch relay logs:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f fastapi_relay
```

**Google Calendar down:**
1. Flip `calendar_writes` off. Bookings proceed; the reconciliation beat task (every 15m) backfills missing calendar events later — create-only, so no duplicate events and no duplicate confirmation messaging.

### Step 2 — During the outage
1. Watch backlog: `docker compose ... exec django_api python manage.py replay_dead_letters --list`
2. Confirm workers healthy: `GET /api/health/workers` (celery ping).
3. Do NOT flip `auto_retries` on/off to "help" — the retry sweep dials real leads; leave scheduler policy alone.

## Recovery
1. Confirm provider recovery on its status page AND with one manual probe (e.g. a curl to the provider API with tenant creds via a staff shell).
2. Re-enable the flag(s):
   ```bash
   curl -s -X POST https://<host>/api/admin/flags -H "Authorization: Bearer <staff-token>" \
     -H "Content-Type: application/json" \
     -d '{"key": "provider:twilio", "enabled": true, "note": "INC-<id>: provider recovered"}'
   ```
3. Replay captured failures (idempotency ledger prevents double-dials/double-sends):
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml exec django_api \
     python manage.py replay_dead_letters --list
   # then selectively:
   #   ... replay_dead_letters --id <N>
   #   ... replay_dead_letters --task <task_name>
   # discard entries that must not run (e.g. stale time-sensitive sends):
   #   ... replay_dead_letters --discard --id <N>
   ```
4. Run or wait for reconciliation (beat task runs every 15m) — it repairs stale holds, stuck pending recordings, stuck queued messages, and does the calendar backfill.
5. If you cut over `VOICE_PROVIDER`, decide whether to cut back (same env-change + `up -d` procedure) during a quiet window.

## Verification
1. Place ONE test call to an internal test number; confirm CallLog completes and no new "call could not be placed" entries.
2. `GET /api/health/dependencies` shows the provider green; Sentry `TEMPORARY_EXTERNAL_FAILURE` rate back to baseline.
3. `replay_dead_letters --list` is empty (or only intentionally discarded items).
4. If calendar was affected: spot-check one booking created during the outage now has its calendar event, and the lead received no duplicate confirmation.
5. AuditLog shows every flag flip with your note and incident id.

## Rollback / Escape hatch
- If re-enabling causes an immediate failure spike, flip the provider flag back off — flags propagate in ≤5s and are safe to toggle repeatedly.
- If a single number is misbehaving post-recovery: `POST /api/admin/suppress-number {"phone": "...", "tenant_slug": "..."}` (kills calls+SMS for that number only).
- If one tenant's integration is the problem: `POST /api/admin/tenants/<id>/suspend`.
- If the incident coincided with a deploy and code is suspect: `scripts/rollback.sh <previous-sha>` — ALL services together, never partial (Django + relay share the TwiML contract).

## Escalation
- P2 by default. Escalate to P1 if all outbound calling is down > 30 min or the DB/relay is also failing.
- Escalate to P0 immediately if the outage caused wrong-number dials, DNC violations, or data exposure — flip `emergency_stop` first, then page.
- File the provider ticket with correlation ids (X-Request-ID) from failing requests; they trace API → Celery → Sentry → DeadLetter.
- Post-incident: record the timeline from AuditLog flag flips, and note whether a `VOICE_PROVIDER` cutover threshold should change in docs/adr/.
