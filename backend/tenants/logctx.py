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

_current_tenant_id: contextvars.ContextVar = contextvars.ContextVar(
    "current_tenant_id", default=None
)


def set_current_tenant_id(tenant_id):
    _current_tenant_id.set(tenant_id)


def get_current_tenant_id():
    return _current_tenant_id.get()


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
