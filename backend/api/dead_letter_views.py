"""
Staff dead-letter queue API (Phase 3, P3-05).

Replaces "SSH in and run `manage.py replay_dead_letters`" with an audited dashboard surface.
All routes are IsAdminUser; the replay/discard/review logic lives in
crm/services/dead_letters.py so the CLI and this API cannot drift.

REDACTION IS MANDATORY on args/kwargs: `send_sms_task` args carry a `ctx` dict with
`first_name`, `manage_url` and `meet_link`, and `send_email_task` likewise. Everything
free-text goes through crm.utils.log_redaction.redact() before it leaves the server.
"""
import json
import logging
from datetime import datetime, time

from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from api.errors import ErrorCategory, structured_error
from crm.models import DeadLetter
from crm.services import dead_letters as service
from crm.utils.log_redaction import redact

logger = logging.getLogger(__name__)

MAX_LIMIT = 200


def _redacted(value) -> str:
    """JSON-serialize then redact. Returns a STRING, not a structure: the redactor is
    text-based, and re-parsing after redaction could resurrect a partially-masked value."""
    try:
        raw = json.dumps(value, indent=2, default=str, ensure_ascii=False)
    except Exception:
        raw = str(value)
    return redact(raw)


def _row(dl, *, include_payload=False) -> dict:
    row = {
        "id": dl.id,
        "task_name": dl.task_name,
        "task_id": dl.task_id,
        "status": dl.status,
        "error_code": dl.error_code,
        "error_category": dl.error_category,
        "error_message": redact(dl.error_message or ""),
        "correlation_id": dl.correlation_id,
        "tenant": {"id": dl.tenant_id, "slug": dl.tenant.slug} if dl.tenant_id else None,
        "created_at": dl.created_at,
        "replayed_at": dl.replayed_at,
        "replayed_by": dl.replayed_by.email if dl.replayed_by_id else None,
        "replay_count": dl.replay_count,
        "replay_task_id": dl.replay_task_id,
        "reviewed_at": dl.reviewed_at,
        "reviewed_by": dl.reviewed_by.email if dl.reviewed_by_id else None,
        "review_note": dl.review_note,
        "has_args": bool(dl.args),
        "has_kwargs": bool(dl.kwargs),
    }
    if include_payload:
        row["args"] = _redacted(dl.args)
        row["kwargs"] = _redacted(dl.kwargs)
    return row


def _bound(params, name, end_of_day=False):
    raw = (params.get(name) or "").strip()
    if not raw:
        return None
    dt = parse_datetime(raw)
    if dt is None:
        d = parse_date(raw)
        if d is None:
            return None  # bad input narrows nothing; never a 500
        dt = datetime.combine(d, time.max if end_of_day else time.min)
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


def _filtered(params, *, include_status=True):
    """Build the queryset from a query-params mapping.

    `include_status=False` is what the facets use: tab counts must be computed over the rest
    of the filter set, or every tab would show the active tab's own count.
    """
    qs = DeadLetter.objects.select_related("tenant", "replayed_by", "reviewed_by")
    fields = [("task_name", "task_name"), ("error_code", "error_code"),
              ("error_category", "error_category"), ("correlation_id", "correlation_id")]
    if include_status:
        fields.append(("status", "status"))
    for param, field in fields:
        val = (params.get(param) or "").strip()
        if val:
            qs = qs.filter(**{field: val})

    tenant_id = (params.get("tenant_id") or "").strip()
    if tenant_id == "none":
        # Beat jobs and platform maintenance have tenant=NULL, so "all" and "tenant #7" are
        # not the only two states an operator needs.
        qs = qs.filter(tenant__isnull=True)
    elif tenant_id:
        qs = qs.filter(tenant_id=tenant_id)

    q = (params.get("q") or "").strip()
    if q:
        from django.db.models import Q

        qs = qs.filter(Q(task_name__icontains=q) | Q(error_code__icontains=q)
                       | Q(error_message__icontains=q) | Q(correlation_id__icontains=q))

    lo, hi = _bound(params, "from"), _bound(params, "to", end_of_day=True)
    if lo:
        qs = qs.filter(created_at__gte=lo)
    if hi:
        qs = qs.filter(created_at__lte=hi)
    return qs


@api_view(["GET"])
@permission_classes([IsAdminUser])
def dead_letter_list(request):
    """List + filter. Facets are computed over the filter set with `status` EXCLUDED, so the
    status tab counts stay stable while the operator narrows by task or date."""
    params = request.query_params
    qs = _filtered(params).order_by("-created_at")

    try:
        limit = min(int(params.get("limit", 50)), MAX_LIMIT)
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = max(int(params.get("offset", 0)), 0)
    except (TypeError, ValueError):
        offset = 0

    count = qs.count()
    rows = qs[offset:offset + limit]

    facet_qs = _filtered(params, include_status=False)
    statuses = {r["status"]: r["n"] for r in facet_qs.values("status").annotate(n=Count("id"))}
    tasks = [{"value": r["task_name"], "count": r["n"]} for r in
             facet_qs.values("task_name").annotate(n=Count("id")).order_by("-n")[:25]]
    categories = {r["error_category"]: r["n"]
                  for r in facet_qs.values("error_category").annotate(n=Count("id"))
                  if r["error_category"]}

    return Response({
        "results": [_row(dl) for dl in rows],
        "count": count, "limit": limit, "offset": offset,
        "facets": {"statuses": statuses, "task_names": tasks, "error_categories": categories},
    })


@api_view(["GET"])
@permission_classes([IsAdminUser])
def dead_letter_detail(request, pk):
    dl = (DeadLetter.objects.select_related("tenant", "replayed_by", "reviewed_by")
          .filter(pk=pk).first())
    if dl is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(_row(dl, include_payload=True))


def _act(request, pk, action):
    dl = DeadLetter.objects.select_related("tenant").filter(pk=pk).first()
    if dl is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    note = (request.data.get("note") or "").strip()
    fn = getattr(service, action)
    outcome = (fn(dl, request=request, actor=request.user)
               if action == "replay"
               else fn(dl, request=request, actor=request.user, note=note))
    # A refused replay (already actioned, emergency stop) is a 409, not a silent no-op —
    # the operator must be able to tell "done" from "declined".
    if not outcome.ok and action == "replay":
        return Response(outcome.as_dict(), status=status.HTTP_409_CONFLICT)
    return Response(outcome.as_dict())


@api_view(["POST"])
@permission_classes([IsAdminUser])
def dead_letter_replay(request, pk):
    return _act(request, pk, "replay")


@api_view(["POST"])
@permission_classes([IsAdminUser])
def dead_letter_discard(request, pk):
    return _act(request, pk, "discard")


@api_view(["POST"])
@permission_classes([IsAdminUser])
def dead_letter_review(request, pk):
    if not (request.data.get("note") or "").strip():
        return Response(
            structured_error("REVIEW_NOTE_REQUIRED", ErrorCategory.VALIDATION_ERROR,
                             "A review note is required — it is the whole point of the action."),
            status=status.HTTP_400_BAD_REQUEST)
    return _act(request, pk, "review")


@api_view(["POST"])
@permission_classes([IsAdminUser])
def dead_letter_bulk(request):
    """Bulk replay/discard behind a TYPED confirmation, e.g. {"confirm": "REPLAY 12"}.

    The expected string is computed from the REQUESTED id list, so it always matches what the
    operator saw on screen. Partial failure is the contract: 200 with per-item results.
    """
    action = (request.data.get("action") or "").strip().lower()
    if action not in ("replay", "discard"):
        return Response({"error": "action must be replay or discard"},
                        status=status.HTTP_400_BAD_REQUEST)

    ids = request.data.get("ids") or []
    if not isinstance(ids, list) or not ids:
        return Response({"error": "ids required"}, status=status.HTTP_400_BAD_REQUEST)
    if len(ids) > service.MAX_BULK:
        return Response({"error": f"at most {service.MAX_BULK} rows per request"},
                        status=status.HTTP_400_BAD_REQUEST)

    expected = f"{action.upper()} {len(ids)}"
    if (request.data.get("confirm") or "").strip() != expected:
        return Response(
            structured_error("CONFIRMATION_REQUIRED", ErrorCategory.VALIDATION_ERROR,
                             f'Type "{expected}" to confirm.'),
            status=status.HTTP_400_BAD_REQUEST)

    rows = list(DeadLetter.objects.select_related("tenant").filter(id__in=ids))
    outcomes = service.bulk(action, rows, request=request, actor=request.user,
                            note=(request.data.get("note") or "").strip())

    from tenants import audit

    audit.log(f"deadletter.bulk_{action}", request=request,
              target_type="dead_letter", target_id="",
              count=len(rows), applied=sum(1 for o in outcomes if o.ok),
              ids=[r.id for r in rows][:service.MAX_BULK], confirm=expected)

    return Response({
        "requested": len(ids),
        "applied": sum(1 for o in outcomes if o.ok),
        "results": [o.as_dict() for o in outcomes],
    })
