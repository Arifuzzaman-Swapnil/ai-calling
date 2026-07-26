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


def _date_range(request, qs, field="created_at"):
    """?from= / ?to= (ISO-8601 or YYYY-MM-DD). Composes with ?since_hours — both are applied,
    so the narrower wins. Bad input is IGNORED rather than raising: a filter is a view
    preference, and a typo in a URL should not be a 500."""
    from datetime import datetime, time

    from django.utils.dateparse import parse_date, parse_datetime

    def bound(name, end_of_day=False):
        raw = (request.query_params.get(name) or "").strip()
        if not raw:
            return None
        dt = parse_datetime(raw)
        if dt is None:
            d = parse_date(raw)
            if d is None:
                return None
            dt = datetime.combine(d, time.max if end_of_day else time.min)
        return timezone.make_aware(dt) if timezone.is_naive(dt) else dt

    lo, hi = bound("from"), bound("to", end_of_day=True)
    if lo:
        qs = qs.filter(**{f"{field}__gte": lo})
    if hi:
        qs = qs.filter(**{f"{field}__lte": hi})
    return qs


# `source` is a friendly alias over logger_name prefixes, so an operator can ask "was this
# the API, the relay, or a worker?" without knowing the module layout.
_SOURCE_PREFIXES = {
    "api": ("api.", "django."),
    "relay": ("voice.",),
    "worker": ("crm.tasks", "crm.services", "config.celery"),
    "provider": ("crm.services.telephony", "crm.services.retell"),
}


def _apply_system_filters(request, qs):
    """Every filter here runs AFTER _scope(), so it can only ever narrow. A test asserts a
    tenant user filtering by another tenant's row gets zero rows, not a leak."""
    p = request.query_params
    if (level := p.get("level")):
        qs = qs.filter(level=level.upper())
    if (q := p.get("q")):
        qs = qs.filter(message__icontains=q)
    if (cid := (p.get("correlation_id") or "").strip()):
        qs = qs.filter(correlation_id=cid)
    if (cat := (p.get("error_category") or "").strip()):
        qs = qs.filter(error_category=cat)
    if (logger_name := (p.get("logger") or "").strip()):
        qs = qs.filter(logger_name__icontains=logger_name)
    if (source := (p.get("source") or "").strip().lower()) in _SOURCE_PREFIXES:
        from django.db.models import Q

        clause = Q()
        for prefix in _SOURCE_PREFIXES[source]:
            clause |= Q(logger_name__startswith=prefix)
        qs = qs.filter(clause)
    if (has_tb := (p.get("has_traceback") or "").strip().lower()) in ("1", "true", "yes"):
        qs = qs.exclude(traceback="")
    elif has_tb in ("0", "false", "no"):
        qs = qs.filter(traceback="")
    qs = _since(request, qs)
    return _date_range(request, qs)


def _apply_activity_filters(request, qs):
    p = request.query_params
    if (q := p.get("q")):
        from django.db.models import Q

        qs = qs.filter(Q(action__icontains=q) | Q(target_type__icontains=q)
                       | Q(target_id__icontains=q))
    # `action` is a PREFIX filter, mirroring admin_views.audit_feed. This is also how the
    # "webhook type" requirement is served: ?action=webhook. — no new column is worth a
    # migration for a value already encoded in the action slug.
    if (action := (p.get("action") or "").strip()):
        qs = qs.filter(action__startswith=action)
    if (cid := (p.get("correlation_id") or "").strip()):
        qs = qs.filter(correlation_id=cid)
    if (actor := (p.get("actor") or "").strip()):
        from django.db.models import Q

        qs = qs.filter(Q(actor__email__icontains=actor) | Q(actor__username__icontains=actor))
    if (actor_id := (p.get("actor_id") or "").strip()):
        try:
            qs = qs.filter(actor_id=int(actor_id))
        except (TypeError, ValueError):
            qs = qs.none()
    if (tt := (p.get("target_type") or "").strip()):
        qs = qs.filter(target_type=tt)
    if (ti := (p.get("target_id") or "").strip()):
        qs = qs.filter(target_id=str(ti))
    # P3-06 asks for "filter by lead" and "by call" (Phase 3 remediation S13). On AuditLog
    # those are not columns — they are encoded as (target_type, target_id). Exposing them as
    # first-class params means the dashboard can offer one "Lead ID" box that behaves the
    # same on every tab, instead of making an operator know this table's shape.
    for param, target in (("lead_id", "lead"), ("call_id", "call")):
        if (val := (p.get(param) or "").strip()):
            try:
                qs = qs.filter(target_type=target, target_id=str(int(val)))
            except (TypeError, ValueError):
                qs = qs.none()
    qs = _since(request, qs)
    return _date_range(request, qs)


def _apply_call_filters(request, qs):
    p = request.query_params
    for param, field in (("status", "status"), ("disposition", "disposition"),
                         ("provider", "provider"), ("direction", "direction"),
                         ("call_type", "call_type"), ("brain_provider", "brain_provider"),
                         ("recording_status", "recording_status")):
        if (val := (p.get(param) or "").strip()):
            qs = qs.filter(**{field: val})
    if (cid := (p.get("correlation_id") or "").strip()):
        qs = qs.filter(correlation_id=cid)
    if (rcid := (p.get("retell_call_id") or "").strip()):
        qs = qs.filter(retell_call_id=rcid)
    if (lead_id := (p.get("lead_id") or "").strip()):
        try:
            qs = qs.filter(lead_id=int(lead_id))
        except (TypeError, ValueError):
            qs = qs.none()
    # The call itself, so one "Call ID" control works on this tab too (S13).
    if (call_id := (p.get("call_id") or "").strip()):
        try:
            qs = qs.filter(pk=int(call_id))
        except (TypeError, ValueError):
            qs = qs.none()
    if (q := p.get("q")):
        from django.db.models import Q

        qs = qs.filter(
            Q(lead__first_name__icontains=q) | Q(lead__last_name__icontains=q)
            | Q(lead__phone__icontains=q) | Q(summary__icontains=q)
        )
    qs = _since(request, qs)
    return _date_range(request, qs)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def system_logs(request):
    qs = _apply_system_filters(request, _scope(request, SystemLog.objects.select_related("tenant").all()))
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
            "correlation_id": r.correlation_id,
            "error_category": r.error_category,
            "created_at": r.created_at.isoformat(),
            "tenant": _tenant_dict(r),
        } for r in rows],
        "count": count, "limit": limit, "offset": offset,
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def activity_logs(request):
    from crm.utils.log_redaction import redact_structure

    qs = _apply_activity_filters(
        request, _scope(request, AuditLog.objects.select_related("tenant", "actor").all()))
    rows, count, limit, offset = _page(request, qs)
    return Response({
        "results": [{
            "id": r.id,
            "action": r.action,
            "actor": (r.actor.email or r.actor.username) if r.actor else None,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "ip": r.ip,
            # Phase 3 remediation S7: `metadata` is free-form JSON written by every
            # audit.log() call site, so it accumulates whatever kwargs were passed —
            # including, as an audit probe demonstrated, `api_key: sk-…`. It was served
            # raw. redact_structure walks the nested shape rather than stringifying it,
            # so the operator still reads a JSON object, just a safe one.
            "metadata": redact_structure(r.metadata),
            "correlation_id": r.correlation_id,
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
    qs = _apply_call_filters(
        request, _scope(request, CallLog.objects.select_related("tenant", "lead").all()))
    rows, count, limit, offset = _page(request, qs)
    return Response({
        "results": [_call_row(r) for r in rows],
        "count": count, "limit": limit, "offset": offset,
    })


def _call_row(r) -> dict:
    """One call row. Recording lifecycle fields (Phase 3, P3-07) are exposed here so the
    Logs table and the call detail page render the same seven states from one source.

    Never returns the sha256 itself (only its presence) and never `recording_source_url`.
    """
    return {
        "id": r.id,
        "provider": r.provider,
        "call_type": r.call_type,
        "status": r.status,
        "disposition": r.disposition,
        "duration_seconds": r.duration_seconds,
        "summary": r.summary,
        "direction": r.direction,
        "correlation_id": r.correlation_id,
        "retell_call_id": r.retell_call_id,
        "has_recording": bool(r.recording_file),
        "recording_status": r.recording_status,
        "recording_status_label": r.get_recording_status_display() if r.recording_status else "",
        "recording_verified": r.recording_status == "verified",
        "recording_has_checksum": bool(r.recording_sha256),
        "recording_expires_at": r.recording_expires_at.isoformat() if r.recording_expires_at else None,
        "recording_deleted_at": r.recording_deleted_at.isoformat() if r.recording_deleted_at else None,
        "recording_error": r.recording_error,
        # The fixed choice label, never exception text — see CallLog.RecordingError.
        "recording_error_message": r.get_recording_error_display() if r.recording_error else "",
        "recording_retryable": bool(
            r.recording_status == "failed"
            and r.recording_error != "unsafe_url"
            and r.recording_deleted_at is None
        ),
        "recording_url": r.recording_url,
        "lead": {"id": r.lead.id, "name": r.lead.full_name, "phone": r.lead.phone} if r.lead else None,
        "created_at": r.created_at.isoformat(),
        "tenant": _tenant_dict(r),
    }


# ───────────────────────── call lifecycle timeline ─────────────────────────

TIMELINE_CAP = 300


def _ev(at, source, type_, title, *, detail="", level="info", ref=None):
    from crm.utils.log_redaction import redact

    return {
        "at": at.isoformat() if hasattr(at, "isoformat") else str(at),
        "source": source, "type": type_, "title": title,
        "detail": redact(str(detail or ""))[:500],
        "level": level, "ref": ref,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def call_timeline(request, pk):
    """One call's life, assembled across every table that recorded part of it (P3-06).

    Access: resolved through the same _scope rule as the list. A cross-tenant request gets
    404, NOT 403 — a 403 confirms the call exists, which is itself a disclosure.

    Ordering is pinned ASCENDING with a deterministic tiebreak (at, source, type). Every
    other log view in this app is newest-first, but a timeline reads oldest-first; without
    the tiebreak two events sharing a timestamp (call.ended and recording.pending routinely
    do) would swap places between polls.
    """
    from crm.models import Appointment, DeadLetter, Message

    call = _scope(request, CallLog.objects.select_related("tenant", "lead")).filter(pk=pk).first()
    if call is None:
        return Response({"error": "not found"}, status=404)

    staff = is_platform_admin(request.user)
    events: list[dict] = []

    # ── the call itself ──
    events.append(_ev(call.created_at, "call", "call.started",
                      f"{call.direction or 'call'} started"
                      + (f" via {call.provider}" if call.provider else ""),
                      detail=call.retell_call_id))
    ended_at = getattr(call, "ended_at", None)
    if ended_at:
        events.append(_ev(ended_at, "call", "call.ended",
                          f"Call ended — {call.disposition or call.status or 'no disposition'}",
                          detail=f"{call.duration_seconds or 0}s",
                          level="success" if call.disposition == "booked_appointment" else "info"))

    # ── recording lifecycle: only states we can actually evidence ──
    if call.recording_status:
        level = {"failed": "error", "verified": "success"}.get(call.recording_status, "info")
        events.append(_ev(ended_at or call.created_at, "recording",
                          f"recording.{call.recording_status}",
                          f"Recording {call.get_recording_status_display()}", level=level))
    if call.recording_expires_at:
        events.append(_ev(call.recording_expires_at, "recording", "recording.expires",
                          "Recording retention expires", level="info"))
    if call.recording_deleted_at:
        events.append(_ev(call.recording_deleted_at, "recording", "recording.deleted",
                          "Recording deleted", level="info"))

    if call.lead_id:
        for m in Message.objects.filter(lead_id=call.lead_id,
                                        created_at__gte=call.created_at)[:50]:
            events.append(_ev(m.created_at, "message", f"message.{m.channel}",
                              f"{m.get_channel_display()} {m.kind} — {m.status}",
                              level="error" if m.status == "failed" else "info",
                              ref={"kind": "message", "id": m.id}))

        # Appointment has no call FK, so this is "booked around this call" by time window,
        # not a proven link. Labelled that way rather than implying certainty.
        window_end = (ended_at or call.created_at) + timedelta(hours=1)
        for a in Appointment.objects.filter(lead_id=call.lead_id,
                                            created_at__gte=call.created_at,
                                            created_at__lte=window_end)[:20]:
            events.append(_ev(a.created_at, "appointment", "appointment.booked",
                              f"Appointment {a.status} (booked around this call)",
                              level="success",
                              ref={"kind": "appointment", "id": a.id}))

    cid = (call.correlation_id or "").strip()
    if cid:
        for s in SystemLog.objects.filter(correlation_id=cid)[:60]:
            events.append(_ev(s.created_at, "system_log", f"log.{s.level.lower()}",
                              s.message[:160],
                              detail=(s.traceback[:400] if (s.traceback and staff) else ""),
                              level="error" if s.level in ("ERROR", "CRITICAL")
                              else "warning" if s.level == "WARNING" else "info"))
        for a in AuditLog.objects.filter(correlation_id=cid)[:60]:
            events.append(_ev(a.created_at, "audit", a.action, a.action,
                              detail=f"{a.target_type}#{a.target_id}" if a.target_type else ""))

        # Staff-only sources. A tenant user still learns that background work failed —
        # withholding that would be unhelpful — but not the task name or the error.
        for d in DeadLetter.objects.filter(correlation_id=cid)[:20]:
            if staff:
                events.append(_ev(d.created_at, "dead_letter", "task.failed",
                                  f"Background task failed: {d.task_name}",
                                  detail=d.error_code, level="error",
                                  ref={"kind": "dead_letter", "id": d.id}))
            else:
                events.append(_ev(d.created_at, "dead_letter", "task.failed",
                                  "A background task failed", level="error"))

    events.sort(key=lambda e: (e["at"], e["source"], e["type"]))
    truncated = len(events) > TIMELINE_CAP
    return Response({
        "call": _call_row(call),
        "correlation_id": cid,
        "events": events[:TIMELINE_CAP],
        "truncated": truncated,
    })


# ───────────────────────────── CSV export ─────────────────────────────

LOG_EXPORT_MAX_ROWS = 10_000

_EXPORT_TABLES = {
    # `traceback` is deliberately absent from every header below — see the docstring.
    "system": (["id", "level", "logger", "message", "correlation_id", "error_category",
                "tenant", "created_at"], "system-logs"),
    "activity": (["id", "action", "actor", "target_type", "target_id", "ip",
                  "correlation_id", "tenant", "created_at"], "activity-logs"),
    "calls": (["id", "provider", "direction", "status", "disposition", "duration_seconds",
               "recording_status", "correlation_id", "lead_id", "tenant", "created_at"],
              "call-logs"),
}


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def export_logs(request):
    """GET /api/logs/export?table=system|activity|calls — the current filter set, as CSV.

    STRICTER than the on-screen view, because a file leaves the audited perimeter:
      * every free-text cell carrying subject data goes through redact() — the system
        `message`, and the activity `target_type`/`target_id`. The activity `actor` is
        intentionally left readable: they are the accountable party, and an audit export
        that masks who did what has lost the reason it exists;
      * the `traceback` column is omitted ENTIRELY — including for staff, who can read it
        on screen where it is not sitting in a shared Downloads folder;
      * every export writes an audit row;
      * capped at LOG_EXPORT_MAX_ROWS with an X-Export-Truncated header.
    """
    from crm.utils.log_redaction import redact

    from api.csv_utils import csv_response

    table = (request.query_params.get("table") or "system").strip().lower()
    if table not in _EXPORT_TABLES:
        return Response({"error": "table must be one of system, activity, calls"}, status=400)
    header, stem = _EXPORT_TABLES[table]

    if table == "system":
        qs = _apply_system_filters(request, _scope(request, SystemLog.objects.select_related("tenant")))
    elif table == "activity":
        qs = _apply_activity_filters(
            request, _scope(request, AuditLog.objects.select_related("tenant", "actor")))
    else:
        qs = _apply_call_filters(
            request, _scope(request, CallLog.objects.select_related("tenant", "lead")))

    total = qs.count()
    truncated = total > LOG_EXPORT_MAX_ROWS
    rows = qs[:LOG_EXPORT_MAX_ROWS]

    def to_row(r):
        if table == "system":
            return [r.id, r.level, r.logger_name, redact(r.message or "")[:2000],
                    r.correlation_id, r.error_category,
                    r.tenant.slug if r.tenant_id else "", r.created_at.isoformat()]
        if table == "activity":
            # Phase 3 remediation S7: this branch redacted NOTHING, contradicting the
            # docstring above. `target_type`/`target_id` describe the object an action was
            # taken on and routinely carry a lead's phone or email; those are the data
            # subject's PII, and this file is leaving the audited perimeter.
            # The actor is deliberately NOT masked — they are the accountable party, and an
            # audit export that hides who did what has lost its purpose.
            return [r.id, r.action,
                    (r.actor.email or r.actor.username) if r.actor_id else "",
                    redact(r.target_type or ""), redact(str(r.target_id or "")),
                    r.ip or "", r.correlation_id,
                    r.tenant.slug if r.tenant_id else "", r.created_at.isoformat()]
        return [r.id, r.provider, r.direction, r.status, r.disposition,
                r.duration_seconds or "", r.recording_status, r.correlation_id,
                r.lead_id or "", r.tenant.slug if r.tenant_id else "",
                r.created_at.isoformat()]

    from tenants import audit

    audit.log("platform.log_export", request=request, target_type="logs", target_id=table,
              table=table, rows=min(total, LOG_EXPORT_MAX_ROWS), truncated=truncated,
              filters={k: v for k, v in request.query_params.items() if k != "limit"})

    stamp = timezone.now().strftime("%Y%m%d-%H%M")
    return csv_response(f"{stem}-{stamp}.csv", header,
                        (to_row(r) for r in rows.iterator()), truncated=truncated)
