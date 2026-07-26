"""
Call notes, appointment briefs and question analytics (P4-17, P4-19, P4-21).

All tenant-scoped via `require_tenant` + `.for_tenant()`. Reads are open to any authenticated
member — a rep needs the brief to run their meeting — while regenerating a brief is
tenant-admin, because it overwrites what someone may already have printed.
"""
import logging

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import Appointment, CallLog
from intelligence.models import AppointmentBrief, CallNote, QuestionSet
from tenants import audit
from tenants.permissions import IsTenantAdmin
from tenants.utils import require_tenant

logger = logging.getLogger(__name__)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def call_note(request, pk):
    """The structured, provenance-separated note for one call (P4-17).

    Built on demand when it does not exist yet, so notes work for calls that completed before
    Phase 4 rather than only for new ones.
    """
    call_log = (CallLog.objects.for_tenant(require_tenant(request))
                .filter(pk=pk).select_related("lead").first())
    if call_log is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    note = CallNote.objects.filter(call_log=call_log).first()
    if note is None:
        try:
            from intelligence.services.notes import build_note

            note = build_note(call_log)
        except Exception:
            logger.exception("on-demand note build failed for call %s", pk)
            return Response({"note": None, "summary": call_log.summary or ""})

    return Response({
        "note": {
            "short_summary": note.short_summary,
            "crm_note": note.crm_note,
            "structured": note.structured,
            "confirmed_count": note.confirmed_count,
            "unconfirmed_count": note.unconfirmed_count,
            "outstanding_count": note.outstanding_count,
            "generated_at": note.generated_at,
        },
        # The model's own narrative, kept alongside the assembled note rather than replaced —
        # they answer different questions and disagreeing is informative.
        "summary": call_log.summary or "",
    })


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def appointment_brief(request, pk):
    """GET the rep's preparation brief; POST to regenerate it (P4-19)."""
    tenant = require_tenant(request)
    appointment = (Appointment.objects.for_tenant(tenant).filter(pk=pk)
                   .select_related("lead", "source_call").first())
    if appointment is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "POST":
        if not IsTenantAdmin().has_permission(request, None):
            return Response({"error": "admin only", "code": "forbidden"},
                            status=status.HTTP_403_FORBIDDEN)
        from intelligence.services.briefs import build_brief

        brief = build_brief(appointment, actor=request.user)
        audit.log("appointment.brief_regenerated", request=request, tenant=tenant,
                  target_type="appointment", target_id=appointment.id, version=brief.version)
        return Response(_payload(brief))

    brief = AppointmentBrief.objects.filter(appointment=appointment).first()
    if brief is None:
        # Built on first view so bookings made before Phase 4 (or before the brief task ran)
        # still give the rep something.
        try:
            from intelligence.services.briefs import build_brief

            brief = build_brief(appointment)
        except Exception:
            logger.exception("on-demand brief build failed for appointment %s", pk)
            return Response({"brief": None})
    return Response(_payload(brief))


def _payload(brief) -> dict:
    return {
        "brief": {
            "id": brief.id,
            "version": brief.version,
            "content": brief.content,
            "missing_required": brief.missing_required,
            "source_call_id": brief.source_call_id,
            "generated_at": brief.generated_at,
            "generated_by": brief.generated_by.email if brief.generated_by_id else None,
        }
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_metrics(request):
    """Per-question performance (P4-21). Filters: ?days=, ?question_set=, ?campaign=."""
    from intelligence.services.analytics import report

    tenant = require_tenant(request)
    try:
        days = max(1, min(int(request.query_params.get("days", 30)), 365))
    except (TypeError, ValueError):
        days = 30

    question_set = None
    set_id = request.query_params.get("question_set")
    if set_id:
        question_set = QuestionSet.objects.for_tenant(tenant).filter(pk=set_id).first()
        if question_set is None:
            return Response({"error": "unknown question set", "code": "unknown_set"},
                            status=status.HTTP_400_BAD_REQUEST)

    campaign = None
    campaign_id = request.query_params.get("campaign")
    if campaign_id:
        from crm.models import Campaign

        campaign = Campaign.objects.for_tenant(tenant).filter(pk=campaign_id).first()
        if campaign is None:
            return Response({"error": "unknown campaign", "code": "unknown_campaign"},
                            status=status.HTTP_400_BAD_REQUEST)

    return Response(report(tenant, days=days, question_set=question_set, campaign=campaign))
