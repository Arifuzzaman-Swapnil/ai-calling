"""
In-app Logs viewer API (three sources, one page):
  GET /api/logs/system    — persisted application logs (SystemLog: errors/warnings)
  GET /api/logs/activity  — audit trail (AuditLog: who did what)
  GET /api/logs/calls     — call events (CallLog)

Scoping: a tenant user sees only their own rows. A platform admin (is_staff) may pass
?scope=all to see every tenant's rows, optionally narrowed by ?tenant_id=.
Common query params: ?q= (search), ?since_hours=, ?limit= (<=200), ?offset=.
"""
from datetime import timedelta

from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import CallLog
from tenants.models import AuditLog, SystemLog
from tenants.utils import tenant_for_user


def is_platform_admin(user) -> bool:
    """The ONE definition of platform-admin for cross-tenant read access (Phase 2, 2H)."""
    return bool(getattr(user, "is_staff", False))


def _scope(request, qs):
    """Tenant-scope a queryset, or show all tenants for a staff user with ?scope=all.

    The platform-admin bypass is explicit AND audited (Phase 2, 2H): every cross-tenant
    read lands in the AuditLog so support access is traceable."""
    user = request.user
    if is_platform_admin(user) and request.query_params.get("scope") == "all":
        from tenants import audit

        tid = request.query_params.get("tenant_id")
        audit.log("platform.cross_tenant_view", request=request,
                  target_type="logs", target_id=tid or "all",
                  path=request.path)
        if tid:
            try:
                return qs.filter(tenant_id=int(tid))
            except (ValueError, TypeError):
                return qs.none()  # bad tenant_id → empty, not a 500
        return qs
    tenant = tenant_for_user(user)
    return qs.filter(tenant=tenant) if tenant is not None else qs.none()


# Cap the window so a huge ?since_hours can't overflow timedelta (→ 500). ~20 years.
_MAX_SINCE_HOURS = 24 * 366 * 20


def _since(request, qs, field="created_at"):
    raw = request.query_params.get("since_hours")
    if raw:
        try:
            hours = min(int(raw), _MAX_SINCE_HOURS)
            if hours > 0:
                qs = qs.filter(**{f"{field}__gte": timezone.now() - timedelta(hours=hours)})
        except (ValueError, TypeError, OverflowError):
            pass
    return qs


def _page(request, qs, default=50, maximum=200):
    try:
        limit = min(max(int(request.query_params.get("limit", default)), 1), maximum)
    except (ValueError, TypeError):
        limit = default
    try:
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except (ValueError, TypeError):
        offset = 0
    count = qs.count()
    return list(qs[offset:offset + limit]), count, limit, offset


def _tenant_dict(obj):
    t = obj.tenant
    return {"id": t.id, "name": t.name} if t else None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def system_logs(request):
    qs = _scope(request, SystemLog.objects.select_related("tenant").all())
    level = request.query_params.get("level")
    if level:
        qs = qs.filter(level=level.upper())
    q = request.query_params.get("q")
    if q:
        qs = qs.filter(message__icontains=q)
    qs = _since(request, qs)
    rows, count, limit, offset = _page(request, qs)
    # Stack traces can echo platform secrets/PII (third-party SDK errors, framework 500s) that
    # got tenant-attributed. Only platform admins see the raw traceback; tenants get the message.
    is_staff = bool(getattr(request.user, "is_staff", False))
    return Response({
        "results": [{
            "id": r.id,
            "level": r.level,
            "logger_name": r.logger_name,
            "message": r.message,
            "traceback": r.traceback if is_staff else "",
            "has_traceback": bool(r.traceback),
            "module": r.module,
            "func": r.func,
            "line": r.line,
            "created_at": r.created_at.isoformat(),
            "tenant": _tenant_dict(r),
        } for r in rows],
        "count": count, "limit": limit, "offset": offset,
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def activity_logs(request):
    qs = _scope(request, AuditLog.objects.select_related("tenant", "actor").all())
    q = request.query_params.get("q")
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(action__icontains=q) | Q(target_type__icontains=q) | Q(target_id__icontains=q))
    qs = _since(request, qs)
    rows, count, limit, offset = _page(request, qs)
    return Response({
        "results": [{
            "id": r.id,
            "action": r.action,
            "actor": (r.actor.email or r.actor.username) if r.actor else None,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "ip": r.ip,
            "metadata": r.metadata,
            "created_at": r.created_at.isoformat(),
            "tenant": _tenant_dict(r),
        } for r in rows],
        "count": count, "limit": limit, "offset": offset,
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def call_recording(request, call_id):
    """Stream a call's recording through the backend, attaching the tenant's Twilio Basic-auth.

    Twilio recording URLs are private (they 401 a bare browser <audio> request), so the frontend
    fetches this authed, tenant-scoped proxy as a blob. Tenant-scoped so one tenant can never pull
    another's recording. Provider-agnostic: only Twilio URLs get Basic-auth; Retell/public URLs
    stream as-is.
    """
    import requests as _requests
    from django.http import StreamingHttpResponse

    from voice.tenancy import twilio_creds

    tenant = tenant_for_user(request.user)
    if tenant is None:
        return Response({"error": "no tenant for this account"}, status=403)
    call = CallLog.objects.filter(id=call_id, tenant=tenant).select_related("tenant").first()
    if not call or not call.recording_url:
        return Response({"error": "no recording for this call"}, status=404)

    url = call.recording_url
    auth = None
    if "api.twilio.com" in url:
        sid, token, _ = twilio_creds(call.tenant)
        auth = (sid, token) if (sid and token) else None
    try:
        upstream = _requests.get(url, auth=auth, stream=True, timeout=15)
    except Exception:
        return Response({"error": "recording is temporarily unavailable"}, status=502)
    if upstream.status_code == 404:
        # Twilio can still be processing the recording right after hangup.
        return Response({"error": "recording is still processing"}, status=425)
    if upstream.status_code >= 400:
        return Response({"error": "recording fetch failed"}, status=502)

    resp = StreamingHttpResponse(
        upstream.iter_content(chunk_size=8192),
        content_type=upstream.headers.get("Content-Type", "audio/mpeg"),
    )
    if upstream.headers.get("Content-Length"):
        resp["Content-Length"] = upstream.headers["Content-Length"]
    resp["Cache-Control"] = "private, max-age=3600"
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def call_logs(request):
    qs = _scope(request, CallLog.objects.select_related("tenant", "lead").all())
    status_f = request.query_params.get("status")
    if status_f:
        qs = qs.filter(status=status_f)
    disp = request.query_params.get("disposition")
    if disp:
        qs = qs.filter(disposition=disp)
    q = request.query_params.get("q")
    if q:
        from django.db.models import Q
        qs = qs.filter(
            Q(lead__first_name__icontains=q) | Q(lead__last_name__icontains=q)
            | Q(lead__phone__icontains=q) | Q(summary__icontains=q)
        )
    qs = _since(request, qs)
    rows, count, limit, offset = _page(request, qs)
    return Response({
        "results": [{
            "id": r.id,
            "provider": r.provider,
            "call_type": r.call_type,
            "status": r.status,
            "disposition": r.disposition,
            "duration_seconds": r.duration_seconds,
            "summary": r.summary,
            "direction": r.direction,
            "has_recording": bool(r.recording_file),
            "recording_status": r.recording_status,
            "recording_url": r.recording_url,
            "lead": {"id": r.lead.id, "name": r.lead.full_name, "phone": r.lead.phone} if r.lead else None,
            "created_at": r.created_at.isoformat(),
            "tenant": _tenant_dict(r),
        } for r in rows],
        "count": count, "limit": limit, "offset": offset,
    })
