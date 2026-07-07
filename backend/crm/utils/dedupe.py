"""Duplicate-lead guard using phone hash (spec §3 "prevent duplicate calls")."""
import hashlib
from datetime import timedelta

from django.utils import timezone


def phone_hash(e164_phone: str) -> str:
    return hashlib.sha256((e164_phone or "").encode()).hexdigest()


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
