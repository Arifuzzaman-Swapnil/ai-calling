# Runbook: Incident Response

## Purpose
Triage and contain production incidents in the AI-calling CRM, starting with the narrowest
server-enforced kill switch that stops the harm, then mitigate, verify, and document.
This is the entry-point runbook for all P0-P3 incidents.

## Preconditions
- Staff account with access to `/api/admin/flags` and the Django admin.
- SSH access to the VPS (Docker Compose host). Use `docker compose ps` for container names —
  they are project-prefixed (e.g. `ai-calling-django_api-1`); never hardcode.
- Sentry access (SENTRY_DSN projects: backend, relay, celery, frontend).
- Known-good previous git SHA in case rollback is needed (`scripts/rollback.sh <sha>`).

## Detection — severity decision table
| Level | You are here if... | First move |
|-------|--------------------|------------|
| P0 | Data leak, mass wrong calls, DNC/consent violation | Page immediately; `emergency_stop` ON |
| P1 | Outbound calls broken tenant-wide, or DB unavailable (`/api/health/ready` 503) | Narrow kill switch + restore service |
| P2 | Degraded provider (Twilio/Telnyx/Retell errors), integration backlog, DeadLetters piling up | `provider:<name>` flag or wait/replay |
| P3 | Non-critical bug, cosmetic, single-lead anomaly | Ticket, business hours |

Signals: Sentry alerts, 503 on `/api/health/ready`, `/api/health/workers` missing workers,
tenant complaints, spike in DeadLetter rows (Django admin), audit anomalies.

## Procedure

### 1. Identify blast radius (2 minutes, do not skip)
1. `curl -s https://<host>/api/health/ready` and `/voice/health` — infra vs. logic problem.
2. `curl -s https://<host>/api/meta` and `/voice/meta` — confirm both report the same `git_sha`
   as the deployed TAG (a mismatch means a partial deploy: go straight to rollback).
3. Determine scope: one phone number? one tenant? one provider? everything?

### 2. Flip the NARROWEST kill switch that stops the harm
All flags are server-enforced, propagate in ≤5s, and land in the AuditLog.
- One number misbehaving (calls + SMS):
  `POST /api/admin/suppress-number {"phone": "+1555...", "tenant_slug": "acme"}`
- One tenant: `POST /api/admin/tenants/<id>/suspend`
- One provider: `POST /api/admin/flags {"key": "provider:twilio", "enabled": false, "note": "INC-..."}`
- One capability: keys `outbound_calls`, `messaging`, `calendar_writes`, `auto_retries`,
  `auto_reminders`, `recording_ingestion`, `recording_downloads`, `kb_ingestion`,
  `function_endpoints`, `sample_twiml` (all accept `tenant_slug`, `environment`, `rollout_percent`).
- P0 mass harm: `POST /api/admin/flags {"key": "emergency_stop", "enabled": true, "note": "INC-..."}`
Compliance gates (DNC/consent) are never bypassed by flags — flags only turn things OFF.

### 3. P0 play: mass wrong calls / DNC violation
1. `emergency_stop` ON (above). Everything halts within 5s.
2. While stopped, disable the sources of redial:
   `POST /api/admin/flags {"key": "auto_retries", "enabled": false, "note": "INC-..."}`
   `POST /api/admin/flags {"key": "outbound_calls", "enabled": false, "note": "INC-..."}`
3. Only then lift emergency_stop: `{"key": "emergency_stop", "enabled": false}`.
4. Check data: in Django admin, review Consent rows and SuppressedNumber rows for the affected
   leads; suppress any number that was wrongly dialed via `/api/admin/suppress-number`.
5. Verify safety with a suppressed test number: attempt a call to it via the API — it must be
   blocked with a structured error (note the `correlation_id`).
6. Re-enable `outbound_calls`, then `auto_retries`, one tenant at a time if possible
   (`tenant_slug` / `rollout_percent`), watching Sentry between steps.

### 4. Capture evidence (parallel to mitigation)
1. Grab `X-Request-ID` from an affected response; it is the correlation id flowing
   API → Celery → logs → Sentry → DeadLetter.
2. Search `/api/logs/system` and Sentry for that correlation id; note event links in the ticket.
3. `docker compose -f docker-compose.yml -f docker-compose.prod.yml logs --since 30m django_api fastapi_relay celery_worker` — save output.

### 5. Mitigate root cause
- Bad deploy: `scripts/rollback.sh <previous-sha>` — rolls back ALL services (partial rollbacks
  forbidden; Django + relay share the TwiML contract). Migrations are additive in Phase 2 so
  old code runs on the newer schema. Irreversible migration involved → forward-fix instead.
- Infra: `/api/health/ready` 503 means DB or Redis down — check the managed Postgres/Redis
  provider status; `/api/health/dependencies` (staff-only) shows which one.
- Workers dead: `/api/health/workers` empty → `docker compose ... restart celery_worker celery_beat`.
- Stuck state: `python manage.py repair_stuck_holds --execute` inside the django_api container;
  the 15-minute reconciliation beat task also auto-repairs holds, recordings, queued messages,
  idempotency leases.

## Verification
1. `/api/health/ready` 200; `/api/health/workers` shows workers; `/voice/health` 200.
2. `/api/meta` and `/voice/meta` `git_sha` match the intended TAG.
3. Flag state correct: only intended flags enabled/disabled (check via `/api/admin/flags` and
   the AuditLog entries for each flip).
4. Sentry error rate back to baseline for 15 minutes; no new DeadLetter rows for the failure.
5. For call incidents: one supervised test call succeeds; suppressed test number still blocked.

## Rollback / Escape hatch
- Mitigation made it worse: re-enable `emergency_stop`, then `scripts/rollback.sh <previous-sha>`.
- Cannot reach the flags API: stop dialing at the source —
  `docker compose ... stop celery_beat celery_worker fastapi_relay` (Beat owns the retry sweep
  per ADR-002; stopping it stops automated dialing).
- Duplicate-work fear on replay: the IdempotencyRecord ledger, UsageRecord.external_ref
  uniqueness, and SlotHold gates make `replay_dead_letters` safe to run.

## Post-incident (within 24h)
1. AuditLog: review every flag flip during the incident; confirm all temporary flips reverted.
2. Replay lost work: `python manage.py replay_dead_letters --list`, then `--id N` /
   `--task NAME` (or `--discard` for junk).
3. Run `python manage.py check_tenant_integrity`; confirm the reconciliation task is green.
4. Write-up: timeline with correlation ids, blast radius, root cause, action items.

## Escalation contacts (FILL IN — keep current)
| Role | Name | Contact | When |
|------|------|---------|------|
| Operations owner | ____________ | ____________ | All P0/P1; P2 during business hours |
| Engineering owner | ____________ | ____________ | Code/rollback decisions, forward-fixes |
| Compliance owner | ____________ | ____________ | Any DNC/consent/data-leak incident (P0), before external comms |

P0: page Operations + Compliance immediately, Engineering within 15 minutes.
P1: page Operations; Engineering if not mitigated in 30 minutes.
