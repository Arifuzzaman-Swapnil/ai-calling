"""Duplicate-lead guard using phone hash (spec §3 "prevent duplicate calls")."""
import contextlib
import hashlib
from datetime import timedelta

from django.utils import timezone


def phone_hash(e164_phone: str) -> str:
    return hashlib.sha256((e164_phone or "").encode()).hexdigest()


@contextlib.contextmanager
def advisory_phone_lock(tenant, e164_phone: str):
    """Serialize concurrent same-(tenant, phone) lead intakes so the dedupe read-then-create
    can't race (Phase 2, 2B). Postgres-only via a transaction advisory lock — a no-op on SQLite
    dev. MUST be used inside a transaction.atomic() block so the lock releases at commit and the
    second intake sees the first's committed row. The 24h rolling-window dedupe is unchanged.
    """
    from crm.utils.pg_locks import advisory_xact_lock

    advisory_xact_lock("intake", getattr(tenant, "id", None) or 0, phone_hash(e164_phone))
    yield


def find_recent_duplicate(e164_phone: str, within_hours: int = 24, tenant=None):
    """
    Return the most recent Lead with the same phone created within `within_hours`,
    or None. Scoped to `tenant` when given (multi-tenant dedupe, Part P).
    """
    from crm.models import Lead  # local import to avoid app-loading cycle

    if not e164_phone:
        return None
    cutoff = timezone.now() - timedelta(hours=within_hours)
    qs = Lead.objects.filter(phone_hash=phone_hash(e164_phone), created_at__gte=cutoff)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    return qs.order_by("-created_at").first()
