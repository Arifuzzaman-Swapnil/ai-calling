"""
Shared idempotency service (Phase 2, Workstream 2E) — the ONE standard way to make a
duplicate-sensitive operation execute at most once and let duplicates replay the original
result deterministically.

Contract (per the Phase 2 spec):
  - First request atomically creates a PROCESSING record (unique on operation+key).
  - A matching completed duplicate replays the stored result (SUCCEEDED or FAILED_FINAL).
  - Same key with a DIFFERENT request_hash → conflict (never silently reuses the old result).
  - An in-progress duplicate (unexpired PROCESSING lease) does not execute again.
  - FAILED_RETRYABLE / expired-lease / past-expires_at records permit controlled re-entry
    (the lease is re-acquired atomically, so exactly one re-enterer wins).
  - Unknown external outcome: callers mark FAILED_RETRYABLE only when the side effect is
    known-not-executed; otherwise leave PROCESSING (reconcile-first — 2F sweeps repair it).

Keys carry ids only — never raw PII. Tenant is folded into the key (nullable tenant FK makes
a composite unique unsafe on Postgres) and stored denormalized on the record for scoping.

THE PROTECTED OPERATION TYPES (P3-01 acceptance criterion — keep this list accurate;
`api/tests/test_idempotency_adoption.py` asserts the set matches exactly):

  | operation         | key format                              | call site                       |
  |-------------------|-----------------------------------------|---------------------------------|
  | call:start        | t{tid}:l{lead}:a{attempt}               | crm/services/retell.py          |
  | webhook:retell    | {call_id}:call_analyzed                 | api/views.py                    |
  | fn:book           | t{tid}:l{lead}:{event_type}:{start_iso} | api/views.py                    |
  | recording:store   | cl{call_log_pk}                         | voice/recording.py              |
  | calendar:create   | t{tid}:a{appt_pk}                       | crm/services/google_calendar.py |
  | usage:record      | t{tid}:{kind}:{external_ref}            | tenants/usage.py                |
  | extract:call      | cl{call_log_pk}                         | intelligence/tasks.py           |

`extract:call` joined in Phase 4 (P4-08): post-call extraction spends an LLM completion and
writes facts, so a Celery retry without a ledger claim double-bills and can supersede a fact
with a re-worded version of itself.

WHICH OPERATIONS PASS A req_hash, AND WHY THE REST DELIBERATELY DO NOT. `acquire` only
raises a conflict when BOTH sides carry a hash, so an omitted one silently disables the
"same key, different payload" clause — worth stating rather than leaving a reader to guess
whether it was considered:

  - calendar:create, usage:record, call:start — YES. Each has a stable identity payload
    (appointment identity, metered quantity, dial parameters) that must not drift under a
    key, and drift there is a real bug rather than provider noise.
  - webhook:retell — NO. The payload is a provider body that legitimately changes between
    the first delivery and a redelivery (enriched analysis, new timestamps). Hashing it
    would turn every redelivery into a conflict and defeat the replay-the-original-200
    behaviour this operation exists to provide.
  - fn:book — NO. Tenant + lead + event type + start time IS the booking; two requests on
    that key cannot be different bookings. A hash over the transcribed name/email would
    conflict on ASR jitter and tell a caller their own confirmed booking failed.
  - recording:store — NO. The only payload is a signed carrier URL that is re-minted on
    every retry, so a hash over it would conflict on the exact retry it must permit.

`fail_open` decides behavior when the ledger itself is unreachable: True (default) proceeds —
right for webhook processing whose downstream guards are idempotent anyway; False denies —
right for money-spending actions (dialing) per the fail-closed rule (§3.4).
"""
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

DEFAULT_LEASE_SECONDS = 120
DEFAULT_TTL_DAYS = 7


def request_hash(payload) -> str:
    """Stable sha256 of a request payload (dict/str) for same-key-different-payload conflict."""
    if payload is None:
        return ""
    if not isinstance(payload, (str, bytes)):
        import json

        payload = json.dumps(payload, sort_keys=True, default=str)
    if isinstance(payload, str):
        payload = payload.encode()
    return hashlib.sha256(payload).hexdigest()


@dataclass
class Acquisition:
    proceed: bool = False        # caller should execute the operation now
    replay: bool = False         # completed duplicate — use .response/.response_code
    in_progress: bool = False    # unexpired PROCESSING duplicate — do NOT execute
    conflict: bool = False       # same key, different request_hash
    failed_final: bool = False   # duplicate of a FAILED_FINAL — do not re-execute
    record: object = None
    response: dict = field(default_factory=dict)
    response_code: int | None = None
    error_code: str = ""


def acquire(operation: str, key: str, *, tenant=None, req_hash: str = "",
            lease_seconds: int = DEFAULT_LEASE_SECONDS, ttl_days: int = DEFAULT_TTL_DAYS,
            fail_open: bool = True) -> Acquisition:
    """Claim (operation, key). Exactly one concurrent caller gets proceed=True."""
    from crm.models import IdempotencyRecord, IdempotencyStatus

    now = timezone.now()
    try:
        with transaction.atomic():
            rec = IdempotencyRecord.objects.create(
                tenant=tenant, operation=operation, idempotency_key=key,
                request_hash=req_hash, status=IdempotencyStatus.PROCESSING,
                locked_until=now + timedelta(seconds=lease_seconds),
                expires_at=now + timedelta(days=ttl_days),
            )
        return Acquisition(proceed=True, record=rec)
    except IntegrityError:
        pass  # someone holds/held this key — branch on its state below
    except Exception:
        logger.exception("idempotency.acquire failed for %s:%s", operation, key)
        return Acquisition(proceed=fail_open, error_code="" if fail_open else "IDEMPOTENCY_UNAVAILABLE")

    try:
        rec = IdempotencyRecord.objects.get(operation=operation, idempotency_key=key)
    except Exception:
        logger.exception("idempotency.acquire re-read failed for %s:%s", operation, key)
        return Acquisition(proceed=fail_open, error_code="" if fail_open else "IDEMPOTENCY_UNAVAILABLE")

    if req_hash and rec.request_hash and rec.request_hash != req_hash:
        return Acquisition(conflict=True, record=rec, error_code="IDEMPOTENCY_KEY_REUSED")

    if rec.status == IdempotencyStatus.SUCCEEDED:
        return Acquisition(replay=True, record=rec, response=rec.response_payload or {},
                           response_code=rec.response_code)
    if rec.status == IdempotencyStatus.FAILED_FINAL:
        return Acquisition(failed_final=True, replay=True, record=rec,
                           response=rec.response_payload or {},
                           response_code=rec.response_code, error_code=rec.error_code)

    # PROCESSING (maybe crashed), FAILED_RETRYABLE, or EXPIRED → controlled re-entry: only the
    # caller whose UPDATE wins re-acquires the lease; everyone else sees in_progress.
    reentry_ok = (
        rec.status in (IdempotencyStatus.FAILED_RETRYABLE, IdempotencyStatus.EXPIRED)
        or (rec.status == IdempotencyStatus.PROCESSING
            and (rec.locked_until is None or rec.locked_until < now))
        or rec.expires_at < now
    )
    if not reentry_ok:
        return Acquisition(in_progress=True, record=rec)

    claimed = IdempotencyRecord.objects.filter(pk=rec.pk, updated_at=rec.updated_at).update(
        status=IdempotencyStatus.PROCESSING, request_hash=req_hash or rec.request_hash,
        locked_until=now + timedelta(seconds=lease_seconds),
        expires_at=now + timedelta(days=ttl_days), updated_at=now,
    )
    if not claimed:
        return Acquisition(in_progress=True, record=rec)
    rec.refresh_from_db()
    return Acquisition(proceed=True, record=rec)


def mark_succeeded(record, *, response_code: int = 200, payload: dict | None = None,
                   result_type: str = "", result_id="") -> None:
    """Persist the original result so duplicates replay it. Best-effort, never raises."""
    from crm.models import IdempotencyStatus

    if record is None:
        return
    try:
        record.status = IdempotencyStatus.SUCCEEDED
        record.response_code = response_code
        record.response_payload = payload or {}
        record.result_type = result_type
        record.result_id = str(result_id or "")
        record.locked_until = None
        record.save(update_fields=["status", "response_code", "response_payload",
                                   "result_type", "result_id", "locked_until", "updated_at"])
    except Exception:
        logger.exception("idempotency.mark_succeeded failed for %s", record)


def mark_failed(record, *, error_code: str = "", retryable: bool = True,
                response_code: int | None = None, payload: dict | None = None) -> None:
    """Record a failure. retryable=True permits controlled re-entry; False replays the error.
    Only call with retryable=True when the external side effect is KNOWN not to have executed
    — an ambiguous outcome should stay PROCESSING for the reconciliation sweep (2F)."""
    from crm.models import IdempotencyStatus

    if record is None:
        return
    try:
        record.status = (IdempotencyStatus.FAILED_RETRYABLE if retryable
                         else IdempotencyStatus.FAILED_FINAL)
        record.error_code = error_code
        record.response_code = response_code
        record.response_payload = payload or {}
        record.locked_until = None
        record.save(update_fields=["status", "error_code", "response_code",
                                   "response_payload", "locked_until", "updated_at"])
    except Exception:
        logger.exception("idempotency.mark_failed failed for %s", record)


def prune_expired(batch: int = 5000) -> int:
    """Delete completed/abandoned records past expires_at. Beat-scheduled (config/celery.py)."""
    from crm.models import IdempotencyRecord

    now = timezone.now()
    ids = list(IdempotencyRecord.objects.filter(expires_at__lt=now)
               .values_list("id", flat=True)[:batch])
    if not ids:
        return 0
    deleted, _ = IdempotencyRecord.objects.filter(id__in=ids).delete()
    logger.info("idempotency.prune_expired removed %d record(s)", deleted)
    return deleted
