"""
Usage metering + quota checks (Part P4). All writes are best-effort — metering must
never break a call/message flow, so failures are swallowed and logged.
"""
import logging

from django.db.models import Sum
from django.utils import timezone

logger = logging.getLogger(__name__)


def record(tenant, kind: str, quantity: float = 1, call_log=None, external_ref: str = "") -> None:
    """Write a UsageRecord. Best-effort; never raises.

    When `external_ref` is given the write is idempotent, and since Phase 3 (P3-01) it also
    goes through the shared idempotency ledger under the `usage:record` operation, so billing
    events appear in the same audit trail as calls, bookings, recordings and calendar writes.
    The `uniq_usage_external_ref` constraint is retained as the secondary safeguard and
    remains the last word on the race — which is why `fail_open=True` is correct here.

    Ref-less callers (llm_tokens/embedding_tokens accumulate per turn) keep the additive
    insert and are deliberately NOT ledgered: every turn is a distinct legitimate event with
    no natural key, so a ledger row per turn would be pure noise.
    """
    if tenant is None:
        return
    try:
        from tenants.models import UsageRecord

        if not external_ref:
            UsageRecord.objects.create(tenant=tenant, kind=kind, quantity=quantity,
                                       call_log=call_log)
            return

        from crm.services import idempotency

        acq = idempotency.acquire(
            "usage:record", f"t{tenant.id}:{kind}:{external_ref}", tenant=tenant,
            req_hash=idempotency.request_hash(
                {"tenant": tenant.id, "kind": kind, "quantity": quantity, "ref": external_ref}),
            lease_seconds=30, ttl_days=3, fail_open=True,
        )
        if acq.conflict:
            # This is where the ledger earns its keep. Today, re-metering the same
            # external_ref with a DIFFERENT quantity silently keeps the first value with no
            # signal at all. Now it is an ERROR, which DBLogHandler persists to SystemLog and
            # the logs page surfaces. Still must not raise — metering is best-effort.
            logger.error(
                "usage:record conflict for %s (kind=%s): quantity %s differs from the "
                "originally metered value; not double-counting", external_ref, kind, quantity)
            return
        if acq.replay or acq.in_progress:
            return

        try:
            row, created = UsageRecord.objects.get_or_create(
                tenant=tenant, kind=kind, external_ref=external_ref,
                defaults={"quantity": quantity, "call_log": call_log},
            )
        except Exception:
            # The claim is ours and nothing was metered. Release it as retryable so the next
            # attempt re-enters immediately instead of waiting out the lease and then the
            # hourly abandon sweep — otherwise every duplicate in that window sees
            # in_progress and silently meters nothing. Retryable is right here: unlike an
            # external side effect this write's outcome is not ambiguous, and get_or_create
            # against uniq_usage_external_ref makes the re-run duplicate-proof either way.
            idempotency.mark_failed(acq.record, error_code="USAGE_WRITE_FAILED", retryable=True)
            raise
        idempotency.mark_succeeded(
            acq.record, payload={"usage_record_id": row.id, "quantity": quantity,
                                 "created": created},
            result_type="usage_record", result_id=row.id)
    except Exception:
        logger.exception("usage.record failed (%s, %s)", kind, quantity)


def _period_start(tenant):
    """Start of the current billing period (subscription period, else this month)."""
    sub = getattr(tenant, "subscription", None)
    if sub and sub.current_period_start:
        return sub.current_period_start
    now = timezone.now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_total(tenant, kind: str) -> float:
    """Total of a usage kind for the tenant in the current period."""
    from tenants.models import UsageRecord

    agg = (
        UsageRecord.objects.filter(tenant=tenant, kind=kind, created_at__gte=_period_start(tenant))
        .aggregate(s=Sum("quantity"))
    )
    return agg["s"] or 0


def summary(tenant) -> dict:
    """Per-period totals for the admin dashboard."""
    from tenants.models import UsageRecord

    return {
        "calls": int(month_total(tenant, UsageRecord.Kind.CALL)),
        "call_minutes": round(month_total(tenant, UsageRecord.Kind.CALL_MINUTES), 1),
        "sms": int(month_total(tenant, UsageRecord.Kind.SMS)),
        "email": int(month_total(tenant, UsageRecord.Kind.EMAIL)),
        "llm_tokens": int(month_total(tenant, UsageRecord.Kind.LLM_TOKENS)),
        "embedding_tokens": int(month_total(tenant, UsageRecord.Kind.EMBEDDING_TOKENS)),
    }


def within_call_quota(tenant) -> tuple[bool, str]:
    """Gate an outbound call against the tenant's monthly call-minute limit."""
    sub = getattr(tenant, "subscription", None)
    if not sub:
        return True, "ok"
    if sub.status in ("past_due", "canceled"):
        return False, f"subscription {sub.status}"
    limit = sub.monthly_call_minutes
    if limit is None:  # unlimited
        return True, "ok"
    from tenants.models import UsageRecord

    used = month_total(tenant, UsageRecord.Kind.CALL_MINUTES)
    if used >= limit:
        return False, f"monthly call quota reached ({int(used)}/{limit} min)"
    return True, "ok"


def within_sms_quota(tenant) -> tuple[bool, str]:
    """Gate an outbound SMS against the tenant's monthly SMS limit."""
    sub = getattr(tenant, "subscription", None)
    if not sub:
        return True, "ok"
    if sub.status in ("past_due", "canceled"):
        return False, f"subscription {sub.status}"
    limit = sub.monthly_sms
    if limit is None:  # unlimited
        return True, "ok"
    from tenants.models import UsageRecord

    used = month_total(tenant, UsageRecord.Kind.SMS)
    if used >= limit:
        return False, f"monthly SMS quota reached ({int(used)}/{limit})"
    return True, "ok"
