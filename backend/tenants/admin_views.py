"""
Platform admin REST API (Part P4-5). Staff-only (IsAdminUser): cross-tenant
management, usage/analytics, audit feed, and the global OpenAI key status/rotation.
Secrets are never echoed — only masked status.
"""
from datetime import timedelta

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from crm.models import KnowledgeChunk, Lead
from crm.utils.validate import canonical_phone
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


# Keys whose blast radius is the entire platform. A GLOBAL disable of one of these stops a
# revenue-or-compliance-critical surface for every tenant at once, so it needs the operator
# to type the key back (Phase 3 remediation S8). Mirrors `highBlast` in the dashboard's
# CONTROLS table — the UI marks the same set, but the UI is not where this can be enforced.
# `emergency_stop` is absent on purpose: it is inverted (enabled=True is the stop), and its
# own dedicated dialog already handles it.
HIGH_BLAST_KEYS = frozenset({
    "outbound_calls", "inbound_calls", "messaging", "sms", "email",
    "provider:twilio", "provider:telnyx", "function_endpoints",
})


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

        # Phase 3, P3-02: the reason is enforced HERE, not only in the UI. A client-side-only
        # requirement is a convention, not a control — anyone with curl and a staff token
        # bypasses it, and "every high-impact change carries a written reason" is a
        # compliance claim we either enforce or should not make.
        note = (request.data.get("note") or "").strip()
        if not note:
            return Response(
                {"error": "a written reason is required for every flag change",
                 "code": "reason_required"},
                status=status.HTTP_400_BAD_REQUEST)

        tenant = None
        slug = (request.data.get("tenant_slug") or "").strip()
        if slug:
            tenant = Tenant.objects.filter(slug=slug).first()
            if tenant is None:
                return Response({"error": "unknown tenant"}, status=status.HTTP_404_NOT_FOUND)

        # User scope (Phase 3, P3-02): the resolver has always supported it
        # (flags.py `_pick` ranks user > tenant > global) but the API had no way to create
        # one, so the scope was unreachable in practice.
        user = None
        user_email = (request.data.get("user_email") or "").strip()
        if user_email:
            from django.contrib.auth.models import User

            user = User.objects.filter(email__iexact=user_email).first()
            if user is None:
                return Response({"error": "unknown user"}, status=status.HTTP_404_NOT_FOUND)

        rollout = request.data.get("rollout_percent", None)
        try:
            rollout = int(rollout) if rollout is not None and rollout != "" else None
        except (TypeError, ValueError):
            return Response({"error": "rollout_percent must be a whole number 0-100"},
                            status=status.HTTP_400_BAD_REQUEST)
        if rollout is not None and not (0 <= rollout <= 100):
            return Response({"error": "rollout_percent must be between 0 and 100"},
                            status=status.HTTP_400_BAD_REQUEST)

        # Typed confirmation for a PLATFORM-WIDE disable of a high-blast key (Phase 3
        # remediation S8). The reason check above is not a confirmation: it asks why, not
        # whether you meant it. The page had two write paths into this endpoint — the
        # toggle, which showed a typed dialog, and the scope-editor modal, which did not —
        # so a mis-set scope dropdown could turn off outbound calling for every tenant with
        # one click. Enforcing it server-side means the guarantee does not depend on which
        # UI path, or which client, made the call.
        #
        # Deliberately narrow: only a global disable, and only for the keys whose blast
        # radius is the whole platform. Tenant/user overrides and any enable stay one step,
        # because a confirmation everywhere is a confirmation nobody reads.
        enabled = bool(request.data.get("enabled", True))
        global_scope = tenant is None and user is None
        if key in HIGH_BLAST_KEYS and global_scope and not enabled:
            if (request.data.get("confirm") or "").strip() != key:
                return Response(
                    {"error": f'this disables "{key}" for every tenant — send the key as '
                              f"`confirm` to proceed",
                     "code": "confirmation_required"},
                    status=status.HTTP_400_BAD_REQUEST)

        row = flags.set_flag(
            key, enabled, tenant=tenant, user=user,
            environment=(request.data.get("environment") or "").strip(),
            rollout_percent=rollout, note=note[:200], request=request,
        )
        return Response(_flag_row(row))

    rows = FeatureFlag.objects.select_related("tenant", "user", "updated_by").order_by("key")
    # The running environment ships with the rows (Phase 3 remediation S9). Without it the
    # dashboard cannot reproduce the resolver's first filter — `flags._pick` skips any row
    # whose `environment` is set and does not match — so it folded a staging-scoped row into
    # the platform view and rendered a staging kill as the production state, red banner and
    # all. A flags page that misreports which environment is stopped is worse than none.
    from django.conf import settings as dj_settings

    return Response({
        "flags": [_flag_row(f) for f in rows],
        "environment": getattr(dj_settings, "ENVIRONMENT", "local"),
    })


def _flag_row(f):
    return {
        "id": f.id, "key": f.key, "enabled": f.enabled,
        "tenant": f.tenant.slug if f.tenant_id else None,
        "user_id": f.user_id,
        "user_email": f.user.email if f.user_id else None,
        "environment": f.environment,
        "rollout_percent": f.rollout_percent,
        "note": f.note,
        "updated_at": f.updated_at,
        "updated_by": f.updated_by.email if f.updated_by_id else None,
        "scope": "user" if f.user_id else "tenant" if f.tenant_id else "global",
    }


@api_view(["DELETE"])
@permission_classes([IsAdminUser])
def feature_flag_delete(request, pk):
    """Remove a flag row so the key returns to its code default (Phase 3, P3-02).

    Body `{confirm}` must equal the flag key — deleting a row silently changes behaviour for
    everyone it scoped, which is not obviously destructive from the UI, so the confirmation
    makes the operator name what they are releasing."""
    from tenants import flags
    from tenants.models import FeatureFlag

    row = FeatureFlag.objects.select_related("tenant").filter(pk=pk).first()
    if row is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    if (request.data.get("confirm") or "").strip() != row.key:
        return Response(
            {"error": "confirmation mismatch — type the flag key to confirm",
             "code": "confirmation_required"},
            status=status.HTTP_400_BAD_REQUEST)
    flags.delete_flag(row, request=request)
    return Response({"removed": 1})


def _suppression_row(s):
    """Serialize a SuppressedNumber for the operator dashboard.

    Two rules the P3-03 requirements make non-negotiable, and which every caller here
    depends on:
      1. The raw number is never stored, so it can never be returned.
      2. Only a 12-char hash PREFIX leaves the server — the same exposure `audit.log`
         already accepts. The full digest is withheld because phone_hash is an unsalted
         sha256 over E.164 and the NANP space is ~2^33, i.e. trivially enumerable.
    """
    return {
        "id": s.id,
        "phone_hash_prefix": s.phone_hash[:12],
        "scope": "tenant" if s.tenant_id else "global",
        "tenant": s.tenant.slug if s.tenant_id else None,
        "reason": s.reason,
        "source": s.source,
        "created_by": s.created_by.email if s.created_by_id else None,
        "created_at": s.created_at,
    }


@api_view(["GET"])
@permission_classes([IsAdminUser])
def suppressions_list(request):
    """Search/list the suppression ledger (Phase 3, P3-03).

    Filters: ?scope=global|tenant, ?tenant=<slug>, ?source=, ?hash_prefix=, ?q= (reason),
    ?from=/?to= (ISO dates), ?limit= (<=200), ?offset=.
    """
    from datetime import datetime, time

    from django.utils.dateparse import parse_date, parse_datetime

    from crm.models import SuppressedNumber

    qs = SuppressedNumber.objects.select_related("tenant", "created_by").order_by("-created_at")

    scope = (request.query_params.get("scope") or "").strip()
    if scope == "global":
        qs = qs.filter(tenant__isnull=True)
    elif scope == "tenant":
        qs = qs.filter(tenant__isnull=False)

    slug = (request.query_params.get("tenant") or "").strip()
    if slug:
        qs = qs.filter(tenant__slug=slug)
    source = (request.query_params.get("source") or "").strip()
    if source:
        qs = qs.filter(source=source)
    prefix = (request.query_params.get("hash_prefix") or "").strip()
    if prefix:
        qs = qs.filter(phone_hash__startswith=prefix)
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(reason__icontains=q)

    def _bound(name, end_of_day=False):
        raw = (request.query_params.get(name) or "").strip()
        if not raw:
            return None
        dt = parse_datetime(raw)
        if dt is None:
            d = parse_date(raw)
            if d is None:
                return None  # bad input is ignored, never a 500
            dt = datetime.combine(d, time.max if end_of_day else time.min)
        return timezone.make_aware(dt) if timezone.is_naive(dt) else dt

    lo, hi = _bound("from"), _bound("to", end_of_day=True)
    if lo:
        qs = qs.filter(created_at__gte=lo)
    if hi:
        qs = qs.filter(created_at__lte=hi)

    try:
        limit = min(int(request.query_params.get("limit", 50)), 200)
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except (TypeError, ValueError):
        offset = 0

    count = qs.count()
    rows = qs[offset:offset + limit]

    # Counts are computed over the WHOLE ledger, not the filtered page — they are a
    # standing summary, not a description of the current filter.
    week_ago = timezone.now() - timedelta(days=7)
    all_rows = SuppressedNumber.objects.all()
    counts = {
        "total": all_rows.count(),
        "global": all_rows.filter(tenant__isnull=True).count(),
        "tenant": all_rows.filter(tenant__isnull=False).count(),
        "last_7d": all_rows.filter(created_at__gte=week_ago).count(),
    }
    return Response({
        "results": [_suppression_row(s) for s in rows],
        "count": count, "limit": limit, "offset": offset, "counts": counts,
    })


@api_view(["POST"])
@permission_classes([IsAdminUser])
def suppressions_check(request):
    """Is this number suppressed anywhere? POST {phone} → {suppressed, matches:[row]}.

    Deliberately a POST for a read: a raw phone number in a query string lands in nginx
    access logs, any CDN in front, and browser history. A JSON body does not.

    Deliberately UNSCOPED — it returns every row that would block this number, global and
    per-tenant. A tenant-scoped verdict would read "not suppressed for this workspace",
    which is a materially different and much more dangerous sentence to put on screen.
    """
    from crm.models import SuppressedNumber
    from crm.utils.dedupe import phone_hash

    phone = (request.data.get("phone") or "").strip()
    if not phone:
        return Response({"error": "phone required"}, status=status.HTTP_400_BAD_REQUEST)

    # `key_for` is THE hash for this list (Phase 3 remediation S1) — hashing the operator's
    # raw "(212) 555-0123" produced a digest no enforcement path computes, so the panel
    # answered "not suppressed" about a number that was: a false negative on a compliance
    # screen, the worst possible direction to be wrong in.
    if canonical_phone(phone) is None:
        return Response(
            {"error": "that is not a valid phone number", "code": "invalid_phone"},
            status=status.HTTP_400_BAD_REQUEST)

    h = SuppressedNumber.key_for(phone)
    matches = (SuppressedNumber.objects.select_related("tenant", "created_by")
               .filter(phone_hash=h).order_by("-created_at"))
    rows = [_suppression_row(s) for s in matches]
    # A staff member probing whether a specific number is suppressed is itself a
    # PII-adjacent read. Record it — with the hash prefix only, never the number.
    audit.log("number.suppress_lookup", request=request, phone_hash=h[:12], matched=len(rows))
    return Response({"suppressed": bool(rows), "matches": rows})


@api_view(["POST", "DELETE"])
@permission_classes([IsAdminUser])
def suppress_number(request):
    """Operator-invokable per-number kill (Phase 2, 2G; extended Phase 3, P3-03).

    POST {phone, tenant_slug?, reason?, confirm?} adds a SuppressedNumber (blocks calls,
    SMS and email via the consent gates); DELETE {phone, tenant_slug?, confirm} removes it.
    Only the sha256 hash is stored — the raw number never persists.

    A GLOBAL create (no tenant_slug) requires confirm == "GLOBAL": since the P3-03
    enforcement fix, a tenant-NULL row blocks every tenant on the platform.
    """
    from crm.models import SuppressedNumber
    from crm.utils.dedupe import phone_hash

    phone = (request.data.get("phone") or "").strip()
    if not phone:
        return Response({"error": "phone required"}, status=status.HTTP_400_BAD_REQUEST)

    # Canonicalise BEFORE hashing (Phase 3 remediation S1). Without this, suppressing
    # "(212) 555-0123" stored the hash of that literal string while every enforcement gate
    # looks up a different one — so the operator got a green "Suppressed platform-wide"
    # confirmation for a row that blocked nobody, and each written form of the same line
    # accumulated its own inert row. Rejecting input with no number in it matters for the
    # same reason: a stored non-number looks like protection and is not.
    if canonical_phone(phone) is None:
        return Response(
            {"error": "that is not a valid phone number", "code": "invalid_phone"},
            status=status.HTTP_400_BAD_REQUEST)

    tenant = None
    slug = (request.data.get("tenant_slug") or "").strip()
    if slug:
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            return Response({"error": "unknown tenant"}, status=status.HTTP_404_NOT_FOUND)

    h = SuppressedNumber.key_for(phone)
    confirm = (request.data.get("confirm") or "").strip()

    if request.method == "DELETE":
        if confirm != h[:12]:
            return Response(
                {"error": "confirmation mismatch — send the 12-character hash prefix as `confirm`",
                 "code": "confirmation_required"},
                status=status.HTTP_400_BAD_REQUEST)
        deleted, _ = SuppressedNumber.objects.filter(tenant=tenant, phone_hash=h).delete()
        audit.log("number.unsuppress", request=request, tenant=tenant, phone_hash=h[:12],
                  reason=(request.data.get("reason") or "")[:200],
                  scope="tenant" if tenant else "global")
        return Response({"removed": deleted})

    if tenant is None and confirm != "GLOBAL":
        return Response(
            {"error": 'a platform-wide suppression blocks every tenant — send confirm: "GLOBAL"',
             "code": "confirmation_required"},
            status=status.HTTP_400_BAD_REQUEST)

    _, created = SuppressedNumber.objects.get_or_create(
        tenant=tenant, phone_hash=h,
        defaults={"reason": (request.data.get("reason") or "operator suppression")[:200],
                  "source": SuppressedNumber.Source.OPERATOR,
                  "created_by": request.user if request.user.is_authenticated else None},
    )
    audit.log("number.suppress", request=request, tenant=tenant, phone_hash=h[:12],
              created=created, scope="tenant" if tenant else "global",
              reason=(request.data.get("reason") or "")[:200])
    return Response({"suppressed": True, "created": created,
                     "scope": "tenant" if tenant else "global"})


@api_view(["DELETE"])
@permission_classes([IsAdminUser])
def suppression_delete(request, pk):
    """Remove one suppression by id. Body {confirm, reason?}; `confirm` must equal the row's
    12-char hash prefix — the operator has to type back the thing they can actually see,
    which is a real "you are looking at the right row" check rather than a rubber stamp."""
    from crm.models import SuppressedNumber

    row = SuppressedNumber.objects.select_related("tenant").filter(pk=pk).first()
    if row is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    if (request.data.get("confirm") or "").strip() != row.phone_hash[:12]:
        return Response(
            {"error": "confirmation mismatch — type the 12-character hash prefix to confirm",
             "code": "confirmation_required"},
            status=status.HTTP_400_BAD_REQUEST)

    tenant, h = row.tenant, row.phone_hash
    scope = "tenant" if row.tenant_id else "global"
    row.delete()
    audit.log("number.unsuppress", request=request, tenant=tenant, phone_hash=h[:12],
              scope=scope, reason=(request.data.get("reason") or "")[:200])
    return Response({"removed": 1})


def _ledger_row(r, *, include_payload=False):
    """Serialize an IdempotencyRecord. `response_payload` is withheld from list responses —
    it can carry booking detail and Meet links — and returned only on the detail route."""
    row = {
        "id": r.id,
        "operation": r.operation,
        "idempotency_key": r.idempotency_key,
        "status": r.status,
        "result_type": r.result_type,
        "result_id": r.result_id,
        "response_code": r.response_code,
        "error_code": r.error_code,
        "tenant": r.tenant.slug if r.tenant_id else None,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
        "locked_until": r.locked_until,
        "expires_at": r.expires_at,
    }
    if include_payload:
        row["response_payload"] = r.response_payload or {}
    return row


@api_view(["GET"])
@permission_classes([IsAdminUser])
def idempotency_list(request):
    """The shared idempotency ledger (Phase 3, P3-01).

    Satisfies the acceptance criterion that every protected operation type is *visible in
    the audit trail* without needing Django admin. Filters: ?operation=, ?status=,
    ?tenant=<slug>, ?key= (icontains), ?from=/?to=, ?limit= (<=200), ?offset=.
    """
    from datetime import datetime, time

    from django.utils.dateparse import parse_date, parse_datetime

    from crm.models import IdempotencyRecord

    qs = IdempotencyRecord.objects.select_related("tenant").order_by("-created_at")

    for param, field in (("operation", "operation"), ("status", "status")):
        val = (request.query_params.get(param) or "").strip()
        if val:
            qs = qs.filter(**{field: val})
    slug = (request.query_params.get("tenant") or "").strip()
    if slug:
        qs = qs.filter(tenant__slug=slug)
    key = (request.query_params.get("key") or "").strip()
    if key:
        qs = qs.filter(idempotency_key__icontains=key)

    def _bound(name, end_of_day=False):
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

    lo, hi = _bound("from"), _bound("to", end_of_day=True)
    if lo:
        qs = qs.filter(created_at__gte=lo)
    if hi:
        qs = qs.filter(created_at__lte=hi)

    try:
        limit = min(int(request.query_params.get("limit", 50)), 200)
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except (TypeError, ValueError):
        offset = 0

    count = qs.count()
    rows = qs[offset:offset + limit]

    # Facets over the WHOLE ledger so the operation filter can show which of the six
    # protected types have actually been exercised — that is the acceptance criterion.
    from django.db.models import Count

    all_rows = IdempotencyRecord.objects.all()
    by_operation = {r["operation"]: r["n"] for r in
                    all_rows.values("operation").annotate(n=Count("id")).order_by("operation")}
    by_status = {r["status"]: r["n"] for r in
                 all_rows.values("status").annotate(n=Count("id")).order_by("status")}

    return Response({
        "results": [_ledger_row(r) for r in rows],
        "count": count, "limit": limit, "offset": offset,
        "facets": {"operations": by_operation, "statuses": by_status},
        # The canonical list, so the UI can show a type with zero rows as "never exercised"
        # instead of silently omitting it.
        "protected_operations": ["call:start", "webhook:retell", "fn:book",
                                 "recording:store", "calendar:create", "usage:record",
                                 "extract:call"],
    })


@api_view(["GET"])
@permission_classes([IsAdminUser])
def idempotency_detail(request, pk):
    from crm.models import IdempotencyRecord

    r = IdempotencyRecord.objects.select_related("tenant").filter(pk=pk).first()
    if r is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(_ledger_row(r, include_payload=True))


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
