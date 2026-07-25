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


@api_view(["GET", "POST"])
@permission_classes([IsAdminUser])
def feature_flags(request):
    """Staff-only feature-flag / kill-switch surface (Phase 2, 2G).

    GET  → current flag rows (the resolver's raw inputs).
    POST → audited upsert: {key, enabled, tenant_slug?, environment?, rollout_percent?, note?}.
    Flipping {key: "emergency_stop", enabled: true} is the platform emergency stop — every
    gated surface (calls, messaging, calendar, recordings, functions…) turns off within the
    flag-cache TTL, with no deploy. Server-enforced at the chokepoints; recoverable by
    flipping back."""
    from tenants import flags
    from tenants.models import FeatureFlag

    if request.method == "POST":
        key = (request.data.get("key") or "").strip()
        if not key:
            return Response({"error": "key required"}, status=status.HTTP_400_BAD_REQUEST)
        tenant = None
        slug = (request.data.get("tenant_slug") or "").strip()
        if slug:
            tenant = Tenant.objects.filter(slug=slug).first()
            if tenant is None:
                return Response({"error": "unknown tenant"}, status=status.HTTP_404_NOT_FOUND)
        rollout = request.data.get("rollout_percent", None)
        row = flags.set_flag(
            key, bool(request.data.get("enabled", True)), tenant=tenant,
            environment=(request.data.get("environment") or "").strip(),
            rollout_percent=int(rollout) if rollout is not None else None,
            note=(request.data.get("note") or "")[:200], request=request,
        )
        return Response({"id": row.id, "key": row.key, "enabled": row.enabled})

    rows = FeatureFlag.objects.select_related("tenant").order_by("key")
    return Response({"flags": [
        {"id": f.id, "key": f.key, "enabled": f.enabled,
         "tenant": f.tenant.slug if f.tenant_id else None, "user_id": f.user_id,
         "environment": f.environment, "rollout_percent": f.rollout_percent,
         "note": f.note, "updated_at": f.updated_at}
        for f in rows
    ]})


@api_view(["POST", "DELETE"])
@permission_classes([IsAdminUser])
def suppress_number(request):
    """Operator-invokable per-number kill (Phase 2, 2G): POST {phone, tenant_slug?, reason?}
    adds a SuppressedNumber (blocks calls AND SMS via the consent gates); DELETE removes it.
    Only the sha256 hash is stored — the raw number never persists."""
    from crm.models import SuppressedNumber
    from crm.utils.dedupe import phone_hash

    phone = (request.data.get("phone") or "").strip()
    if not phone:
        return Response({"error": "phone required"}, status=status.HTTP_400_BAD_REQUEST)
    tenant = None
    slug = (request.data.get("tenant_slug") or "").strip()
    if slug:
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            return Response({"error": "unknown tenant"}, status=status.HTTP_404_NOT_FOUND)

    h = phone_hash(phone)
    if request.method == "DELETE":
        deleted, _ = SuppressedNumber.objects.filter(tenant=tenant, phone_hash=h).delete()
        audit.log("number.unsuppress", request=request, tenant=tenant, phone_hash=h[:12])
        return Response({"removed": deleted})

    _, created = SuppressedNumber.objects.get_or_create(
        tenant=tenant, phone_hash=h,
        defaults={"reason": (request.data.get("reason") or "operator suppression")[:200]},
    )
    audit.log("number.suppress", request=request, tenant=tenant, phone_hash=h[:12],
              created=created)
    return Response({"suppressed": True, "created": created})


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
