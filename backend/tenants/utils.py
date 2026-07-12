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
        
    impersonate_id = None
    if hasattr(request, "auth") and request.auth and hasattr(request.auth, "payload"):
        impersonate_id = request.auth.payload.get("impersonate_tenant_id")
        
    if impersonate_id:
        tenant = Tenant.objects.filter(id=impersonate_id).first()
        # Ensure the actual user is an agency admin over this tenant
        my_tenant = tenant_for_user(request.user)
        if not tenant or not my_tenant or tenant.parent_agency_id != my_tenant.id:
            raise PermissionDenied("Unauthorized impersonation.")
    else:
        tenant = tenant_for_user(request.user)
        
    if tenant is None:
        raise PermissionDenied("No tenant for this account.")
    request._tenant = tenant
    # Tag subsequent logs in this request with the tenant (see tenants.logctx / log_handler).
    from tenants.logctx import set_current_tenant_id

    set_current_tenant_id(tenant.id)
    return tenant


def tenant_by_slug(slug: str) -> Tenant | None:
    return Tenant.objects.filter(slug=slug, status__in=["trial", "active"]).first()
