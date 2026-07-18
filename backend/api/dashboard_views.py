import csv
from django.db.models import Count, Q
from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from tenants.utils import require_tenant
from crm.models import CallLog, Lead, Appointment


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def live_calls(request):
    """GET /api/calls/live - returns currently active calls for the dashboard."""
    tenant = require_tenant(request)
    # Statuses: registered, ongoing
    active_calls = CallLog.objects.filter(
        tenant=tenant, 
        status__in=["registered", "ongoing"]
    ).select_related("lead")
    
    data = []
    for call in active_calls:
        lead = call.lead
        data.append({
            "id": call.id,
            "retell_call_id": call.retell_call_id,
            "status": call.status,
            "duration_seconds": call.duration_seconds,
            "transcript_preview": call.transcript[-200:] if call.transcript else "",
            "lead_id": lead.id if lead else None,
            "lead_name": lead.full_name if lead else "Unknown caller",
            "lead_phone": lead.phone if lead else "",
            "started_at": call.created_at.isoformat()
        })
        
    return Response({"live_calls": data})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def funnel_metrics(request):
    """GET /api/metrics/funnel - aggregates lead statuses for conversion funnel."""
    tenant = require_tenant(request)
    
    total_leads = Lead.objects.filter(tenant=tenant, is_archived=False).count()
    contacted = Lead.objects.filter(tenant=tenant, is_archived=False).exclude(status="new").count()
    
    answered = CallLog.objects.filter(
        tenant=tenant,
        status__in=["ended", "ongoing"]
    ).values("lead").distinct().count()
    
    qualified = Lead.objects.filter(
        tenant=tenant,
        is_archived=False,
        disposition__in=[
            "qualified_manual_followup",
            "booked_appointment",
            "transferred_to_human"
        ]
    ).count()
    
    booked = Appointment.objects.filter(tenant=tenant).values("lead").distinct().count()
    
    return Response({
        "funnel": {
            "total_leads": total_leads,
            "contacted": contacted,
            "answered": answered,
            "qualified": qualified,
            "booked": booked
        },
        "conversion_rates": {
            "contact_rate": round(contacted / total_leads * 100, 1) if total_leads else 0,
            "answer_rate": round(answered / contacted * 100, 1) if contacted else 0,
            "qualify_rate": round(qualified / answered * 100, 1) if answered else 0,
            "book_rate": round(booked / qualified * 100, 1) if qualified else 0
        }
    })


class Echo:
    """An object that implements just the write method of the file-like interface."""
    def write(self, value):
        return value


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def export_csv(request):
    """GET /api/exports?entity=leads - streams a CSV export."""
    tenant = require_tenant(request)
    entity = request.query_params.get("entity", "leads")
    
    if entity == "leads":
        queryset = Lead.objects.filter(tenant=tenant, is_archived=False).order_by("-created_at")
        headers = ["ID", "Name", "Phone", "Email", "Status", "Disposition", "Score", "Created"]
        
        def iter_items():
            yield headers
            for obj in queryset.iterator():
                yield [
                    obj.id, obj.full_name, obj.phone, obj.email, 
                    obj.get_status_display(), obj.get_disposition_display(), 
                    obj.get_urgency_score_display(), obj.created_at.isoformat()
                ]
    elif entity == "appointments":
        queryset = Appointment.objects.filter(tenant=tenant).select_related("lead").order_by("-start_time")
        headers = ["ID", "Lead Name", "Event Type", "Start Time", "Status", "Meet Link"]
        
        def iter_items():
            yield headers
            for obj in queryset.iterator():
                yield [
                    obj.id, obj.lead.full_name, obj.get_event_type_display(), 
                    obj.start_time.isoformat() if obj.start_time else "", 
                    obj.get_status_display(), obj.meet_link
                ]
    elif entity == "calls":
        queryset = CallLog.objects.filter(tenant=tenant).select_related("lead").order_by("-created_at")
        headers = ["ID", "Lead Name", "Provider", "Type", "Status", "Disposition", "Duration", "Created"]
        
        def iter_items():
            yield headers
            for obj in queryset.iterator():
                yield [
                    obj.id, obj.lead.full_name, obj.provider, obj.call_type, 
                    obj.get_status_display(), obj.get_disposition_display(), 
                    obj.duration_seconds, obj.created_at.isoformat()
                ]
    else:
        return Response({"error": "invalid entity"}, status=400)

    pseudo_buffer = Echo()
    writer = csv.writer(pseudo_buffer)
    
    response = StreamingHttpResponse(
        (writer.writerow(row) for row in iter_items()),
        content_type="text/csv"
    )
    response["Content-Disposition"] = f'attachment; filename="{entity}_export.csv"'
    return response
