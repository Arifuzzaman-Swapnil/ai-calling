"""
Append-only audit logging (Part P4). Best-effort — auditing must never break the
action it records, so all failures are swallowed.
"""
import logging

logger = logging.getLogger(__name__)


def _client_ip(request):
    """Trusted client IP (Phase 2, 2J). X-Forwarded-For is CLIENT-CONTROLLED except for the
    entries appended by our own proxies — taking the first (leftmost) hop let any caller
    forge the audit-log IP. With TRUSTED_PROXY_COUNT=N (nginx → 1), the N-th entry from the
    right is the address our innermost trusted proxy actually saw; with 0 proxies only
    REMOTE_ADDR is trusted."""
    if request is None:
        return None
    from django.conf import settings

    hops = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    if hops > 0:
        xff = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
        if len(xff) >= hops:
            return xff[-hops]
    return request.META.get("REMOTE_ADDR")


def log(action, *, request=None, tenant=None, actor=None, target_type="", target_id="", **metadata):
    """Write an AuditLog row. Resolves actor/ip from `request` when given. Never raises."""
    try:
        from tenants.models import AuditLog

        if actor is None and request is not None:
            u = getattr(request, "user", None)
            actor = u if (u and u.is_authenticated) else None

        # Phase 3, P3-06: stamp the ambient correlation id so an audit row can be joined to
        # the SystemLog lines and the CallLog of the same request/task. An explicit
        # correlation_id in metadata (e.g. a dead letter's) wins over the ambient one.
        from utils.correlation import get_correlation_id

        correlation_id = str(metadata.get("correlation_id") or get_correlation_id() or "")[:64]

        AuditLog.objects.create(
            action=action,
            tenant=tenant,
            actor=actor,
            target_type=target_type,
            target_id=str(target_id) if target_id else "",
            ip=_client_ip(request),
            correlation_id=correlation_id,
            metadata=metadata or {},
        )
    except Exception:
        logger.exception("audit.log failed (%s)", action)
