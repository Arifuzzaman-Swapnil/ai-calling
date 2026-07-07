"""
Append-only audit logging (Part P4). Best-effort — auditing must never break the
action it records, so all failures are swallowed.
"""
import logging

logger = logging.getLogger(__name__)


def _client_ip(request):
    if request is None:
        return None
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def log(action, *, request=None, tenant=None, actor=None, target_type="", target_id="", **metadata):
    """Write an AuditLog row. Resolves actor/ip from `request` when given. Never raises."""
    try:
        from tenants.models import AuditLog

        if actor is None and request is not None:
            u = getattr(request, "user", None)
            actor = u if (u and u.is_authenticated) else None
        AuditLog.objects.create(
            action=action,
            tenant=tenant,
            actor=actor,
            target_type=target_type,
            target_id=str(target_id) if target_id else "",
            ip=_client_ip(request),
            metadata=metadata or {},
        )
    except Exception:
        logger.exception("audit.log failed (%s)", action)
