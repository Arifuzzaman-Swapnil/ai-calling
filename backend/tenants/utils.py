"""Tenant resolution helpers (Part P)."""
from rest_framework.exceptions import PermissionDenied

from tenants.models import Tenant


def tenant_for_user(user) -> Tenant | None:
    """The tenant a user belongs to (owner first, else first membership)."""
    if not user or not user.is_authenticated:
        return None
    owned = getattr(user, "owned_tenant", None)
    if owned:
        return owned
    m = user.memberships.select_related("tenant").first()
    return m.tenant if m else None


def require_tenant(request) -> Tenant:
    """Return the request user's tenant or raise 403. Caches on the request."""
    cached = getattr(request, "_tenant", None)
    if cached is not None:
        return cached
    tenant = tenant_for_user(request.user)
    if tenant is None:
        raise PermissionDenied("No tenant for this account.")
    request._tenant = tenant
    # Tag this request's log records with the tenant (read by tenants.log_handler.DBLogHandler).
    try:
        from tenants.logctx import set_current_tenant_id

        set_current_tenant_id(tenant.id)
    except Exception:
        pass
    return tenant


def tenant_by_slug(slug: str) -> Tenant | None:
    return Tenant.objects.filter(slug=slug, status__in=["trial", "active"]).first()
