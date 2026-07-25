"""
Per-request tenant context for log attribution.

DRF authenticates JWT inside the view (not in Django middleware), so request.user is
anonymous at middleware time — we can't resolve the tenant there. Instead:
- TenantLogContextMiddleware brackets each request, resetting the context to None so a
  worker thread never leaks the previous request's tenant.
- tenants.utils.require_tenant sets the current tenant id once it resolves it in the view.
The DB log handler reads get_current_tenant_id() to tag each SystemLog row.
"""
import contextvars
from dataclasses import dataclass, field

_current_tenant_id: contextvars.ContextVar = contextvars.ContextVar(
    "current_tenant_id", default=None
)


def set_current_tenant_id(tenant_id):
    _current_tenant_id.set(tenant_id)


def get_current_tenant_id():
    return _current_tenant_id.get()


@dataclass(frozen=True)
class TenantContext:
    """Per-request service context (Phase 2, 2H): who is acting, for which tenant, under
    which correlation id. Built by tenants.utils.require_tenant (authenticated dashboard
    paths) and available as request._tenant_context; log handlers and services read the
    pieces they need. `source` distinguishes api/webhook/task/relay origins."""

    tenant_id: int | None = None
    user_id: int | None = None
    membership_role: str = ""
    request_id: str = ""
    correlation_id: str = ""
    environment: str = ""
    source: str = "api"


def build_context(*, tenant=None, user=None, source: str = "api") -> TenantContext:
    from django.conf import settings

    from utils.correlation import get_correlation_id

    role = ""
    if user is not None and getattr(user, "is_authenticated", False):
        if getattr(user, "owned_tenant", None):
            role = "owner"
        else:
            m = user.memberships.first()
            role = m.role if m else ""
    cid = get_correlation_id()
    return TenantContext(
        tenant_id=getattr(tenant, "id", None),
        user_id=getattr(user, "id", None),
        membership_role=role,
        request_id=cid,
        correlation_id=cid,
        environment=getattr(settings, "ENVIRONMENT", "local"),
        source=source,
    )


class TenantLogContextMiddleware:
    """Clear the tenant log-context around every request so it never leaks between
    requests handled by the same worker thread."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        set_current_tenant_id(None)
        try:
            return self.get_response(request)
        finally:
            set_current_tenant_id(None)
