"""
Platform admin REST API (Part P4-5). Staff-only (IsAdminUser): cross-tenant
management, usage/analytics, audit feed, and the global OpenAI key status/rotation.
Secrets are never echoed — only masked status.
"""
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from crm.models import KnowledgeChunk, Lead
from tenants import audit, usage
from tenants.models import AuditLog, PlatformSetting, Tenant


def _tenant_brief(t):
    cfg = getattr(t, "config", None)
    sub = getattr(t, "subscription", None)
    return {
        "id": t.id,
        "name": t.name,
        "slug": t.slug,
        "status": t.status,
        "owner_email": t.owner.email,
        "created_at": t.created_at,
        "plan": sub.plan if sub else None,
        "sub_status": sub.status if sub else None,
        "twilio_configured": bool(cfg and cfg.twilio_configured),
        "kb_chunks": KnowledgeChunk.objects.filter(tenant=t).count(),
        "leads": Lead.objects.filter(tenant=t).count(),
        "usage": usage.summary(t),
        "limits": {
            "call_minutes": sub.monthly_call_minutes if sub else None,
            "sms": sub.monthly_sms if sub else None,
        },
    }


@api_view(["GET"])
@permission_classes([IsAdminUser])
def tenants_list(request):
    qs = Tenant.objects.select_related("owner", "config", "subscription").order_by("-created_at")
    return Response({"tenants": [_tenant_brief(t) for t in qs]})


@api_view(["GET"])
@permission_classes([IsAdminUser])
def tenant_detail(request, pk):
    t = Tenant.objects.filter(id=pk).select_related("owner", "config", "subscription").first()
    if not t:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(_tenant_brief(t))


@api_view(["POST"])
@permission_classes([IsAdminUser])
def tenant_suspend(request, pk):
    t = Tenant.objects.filter(id=pk).first()
    if not t:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    t.status = Tenant.Status.ACTIVE if t.status == Tenant.Status.SUSPENDED else Tenant.Status.SUSPENDED
    t.save(update_fields=["status"])
    audit.log("tenant.suspend" if t.status == Tenant.Status.SUSPENDED else "tenant.reactivate",
              request=request, tenant=t, target_type="tenant", target_id=t.id)
    return Response({"id": t.id, "status": t.status})


@api_view(["GET"])
@permission_classes([IsAdminUser])
def audit_feed(request):
    """Return up to 200 recent audit log entries.

    Optional query params:
      ?tenant=<slug>   filter to a specific tenant's events
      ?action=<str>    filter by action prefix (e.g. ?action=call)
    """
    qs = AuditLog.objects.select_related("actor", "tenant").order_by("-created_at")
    slug = request.query_params.get("tenant")
    if slug:
        qs = qs.filter(tenant__slug=slug)
    action = request.query_params.get("action")
    if action:
        qs = qs.filter(action__startswith=action)
    qs = qs[:200]
    return Response({"entries": [
        {
            "id": a.id, "created_at": a.created_at, "action": a.action,
            "actor": a.actor.email if a.actor else None,
            "tenant": a.tenant.slug if a.tenant else None,
            "target_type": a.target_type, "target_id": a.target_id, "ip": a.ip,
            "metadata": a.metadata,
        } for a in qs
    ]})


@api_view(["GET", "PUT"])
@permission_classes([IsAdminUser])
def openai_key(request):
    """GET masked AI-provider status / PUT rotate keys + set the system-default brain. Key values are
    never returned. Manages the platform OpenAI + Gemini (Phase 1.5) credentials and the default
    reasoning brain; an unconfigured provider can never be made the default."""
    ps = PlatformSetting.load()
    if request.method == "PUT":
        key = (request.data.get("openai_api_key") or "").strip()
        model = (request.data.get("openai_model") or "").strip()
        if key:
            ps.openai_api_key = key
        if model:
            ps.openai_model = model
        # Multi-brain (Phase 1.5): Gemini credentials + the system-default reasoning brain.
        gkey = (request.data.get("gemini_api_key") or "").strip()
        gmodel = (request.data.get("gemini_model") or "").strip()
        if gkey:
            ps.gemini_api_key = gkey
        if gmodel:
            ps.gemini_model = gmodel
        dbp = (request.data.get("default_brain_provider") or "").strip().lower()
        if dbp in ("openai", "gemini"):
            if (ps.openai_api_key if dbp == "openai" else ps.gemini_api_key):
                ps.default_brain_provider = dbp
            else:
                return Response({"error": f"{dbp} is not configured — add its API key first."}, status=400)
        ps.save()
        audit.log("platform.ai_providers_updated", request=request,
                  default_brain=ps.default_brain_provider)
    return Response({
        "configured": bool(ps.openai_api_key),
        "model": ps.openai_model,
        "embed_model": ps.embed_model,
        "gemini_configured": bool(ps.gemini_api_key),
        "gemini_model": ps.gemini_model,
        "default_brain_provider": ps.default_brain_provider,
        "updated_at": ps.updated_at,
    })
