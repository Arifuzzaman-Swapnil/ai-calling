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

    When `external_ref` is given, the write is idempotent: a retried save_call / re-dial with
    the same (tenant, kind, external_ref) is a no-op instead of double-counting (Phase 2, 2B /
    finding #4). get_or_create is race-safe against the uniq_usage_external_ref constraint.
    Ref-less callers (llm_tokens/embedding_tokens accumulate per turn) keep the additive insert.
    """
    if tenant is None:
        return
    try:
        from tenants.models import UsageRecord

        if external_ref:
            UsageRecord.objects.get_or_create(
                tenant=tenant, kind=kind, external_ref=external_ref,
                defaults={"quantity": quantity, "call_log": call_log},
            )
        else:
            UsageRecord.objects.create(tenant=tenant, kind=kind, quantity=quantity, call_log=call_log)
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
