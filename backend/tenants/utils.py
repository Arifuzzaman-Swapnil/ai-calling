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
    """Return the request user's tenant or raise 403. Caches on the request.

    Suspension is ENFORCED here (Phase 2, 2G / finding #5): the audited admin suspend
    switch (tenants/admin_views.tenant_suspend) previously set Tenant.status but nothing on
    the authenticated dashboard/call path checked it — a suspended tenant could still dial,
    message, and book. Matches the public-path behavior (tenant_by_slug already excludes
    suspended tenants)."""
    cached = getattr(request, "_tenant", None)
    if cached is not None:
        return cached
    tenant = tenant_for_user(request.user)
    if tenant is None:
        raise PermissionDenied("No tenant for this account.")
    if tenant.status == Tenant.Status.SUSPENDED:
        raise PermissionDenied("This account is suspended. Contact support.")
    request._tenant = tenant
    # Tenant/service context (Phase 2, 2H + 2K/finding #8): tag the log contextvar so SystemLog
    # rows get tenant attribution (read by tenants.log_handler.DBLogHandler), and build the
    # TenantContext for services. Defensive — a logctx hiccup must never break require_tenant
    # (it's on every authenticated request).
    try:
        from tenants import logctx

        logctx.set_current_tenant_id(tenant.id)
        request._tenant_context = logctx.build_context(tenant=tenant, user=request.user)
    except Exception:
        pass
    return tenant


def tenant_by_slug(slug: str) -> Tenant | None:
    return Tenant.objects.filter(slug=slug, status__in=["trial", "active"]).first()
