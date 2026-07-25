"""
Lead-intelligence API (roadmap P4-01…P4-06, P4-15 groundwork).

Every endpoint is tenant-scoped through `require_tenant` + `.for_tenant()`, which is
fail-closed: a request whose user has no tenant raises 403 rather than falling through to a
cross-tenant queryset. Lead lookups go through `_lead_or_404`, which scopes by tenant FIRST
and then by id, so a forged lead id from another tenant is a 404, not a leak.

Writes never touch the ORM directly — they call `intelligence.services.facts`, so a
dashboard edit produces exactly the same timeline event and audit trail as a mid-call tool.
"""
import logging

from django.db.models import Count
from rest_framework import generics, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import Campaign, Lead
from intelligence.models import (
    LeadFact,
    LeadFirstInteraction,
    LeadLatestInteraction,
    LeadMemoryEvent,
    MemoryReviewItem,
    ReviewStatus,
)
from intelligence.serializers import (
    CampaignSerializer,
    LeadFactSerializer,
    LeadMemoryEventSerializer,
    MemoryReviewItemSerializer,
)
from intelligence.services import facts
from tenants.permissions import IsTenantAdmin
from tenants.utils import require_tenant

logger = logging.getLogger(__name__)

MAX_PAGE = 200
DEFAULT_PAGE = 50


def _lead_or_404(request, pk):
    """Tenant-scoped lead lookup. Returns (lead, error_response)."""
    lead = Lead.objects.for_tenant(require_tenant(request)).filter(pk=pk).first()
    if lead is None:
        return None, Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return lead, None


def _page(request):
    try:
        limit = min(int(request.query_params.get("limit", DEFAULT_PAGE)), MAX_PAGE)
    except (TypeError, ValueError):
        limit = DEFAULT_PAGE
    try:
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except (TypeError, ValueError):
        offset = 0
    return max(limit, 1), offset


# ─────────────────────────── lead facts (P4-01) ───────────────────────────

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def lead_facts(request, pk):
    """Current facts for a lead, plus the first/latest interaction snapshots.

    `?history=1` includes superseded rows so the dashboard can show "previous answers"
    without a second round trip. `?category=` filters.
    """
    lead, error = _lead_or_404(request, pk)
    if error:
        return error

    qs = LeadFact.objects.filter(lead=lead)
    if request.query_params.get("history") not in ("1", "true"):
        qs = qs.filter(status="active")
    category = (request.query_params.get("category") or "").strip()
    if category:
        qs = qs.filter(category=category)
    qs = qs.order_by("-explicitly_confirmed", "-last_confirmed_at", "-first_seen_at", "-id")

    first = LeadFirstInteraction.objects.filter(lead=lead).first()
    latest = LeadLatestInteraction.objects.filter(lead=lead).first()
    return Response({
        "facts": LeadFactSerializer(qs[:MAX_PAGE], many=True).data,
        "first_interaction": _first_payload(first),
        "latest_interaction": _latest_payload(latest),
        "open_reviews": MemoryReviewItem.objects.filter(
            lead=lead, status=ReviewStatus.OPEN).count(),
    })


def _first_payload(snap):
    if snap is None:
        return None
    return {
        "original_source": snap.original_source,
        "original_message": snap.original_message,
        "original_service_interest": snap.original_service_interest,
        "original_source_page": snap.original_source_page,
        "campaign": snap.campaign.name if snap.campaign_id else snap.campaign_key,
        "utm_source": snap.utm_source,
        "utm_campaign": snap.utm_campaign,
        "urgency": snap.urgency,
        "location": snap.location,
        "budget_text": snap.budget_text,
        "expectation": snap.expectation,
        "objection": snap.objection,
        "consent_snapshot": snap.consent_snapshot,
        "first_contact_result": snap.first_contact_result,
        "first_contact_call_id": snap.first_contact_call_id,
        "first_contact_at": snap.first_contact_at,
        "sealed": bool(snap.sealed_at),
        "occurred_at": snap.occurred_at,
    }


def _latest_payload(snap):
    if snap is None:
        return None
    return {
        "latest_call_id": snap.latest_call_id,
        "latest_outcome": snap.latest_outcome,
        "latest_channel": snap.latest_channel,
        "latest_at": snap.latest_at,
        "confirmed_requirements": snap.confirmed_requirements,
        "current_objection": snap.current_objection,
        "sentiment": snap.sentiment,
        "next_appointment_id": snap.next_appointment_id,
        "promised_followup": snap.promised_followup,
        "promised_followup_at": snap.promised_followup_at,
        "unresolved_questions": snap.unresolved_questions,
        "contact_preference": snap.contact_preference,
        "next_best_action": snap.next_best_action,
        "next_best_action_reason": snap.next_best_action_reason,
        "next_best_action_confidence": snap.next_best_action_confidence,
        "relationship_stage": snap.relationship_stage,
        "updated_at": snap.updated_at,
    }


@api_view(["PATCH"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def lead_fact_detail(request, pk, fact_id):
    """Confirm, correct or retract one fact from the dashboard (P4-15).

    Body: {"action": "confirm" | "correct" | "retract", "value": ..., "evidence": ...,
           "reason": ...}

    Tenant-admin only: these writes change what the AI will say on the next call, so they
    sit behind the same gate as prompt and template edits.
    """
    lead, error = _lead_or_404(request, pk)
    if error:
        return error
    fact = LeadFact.objects.filter(lead=lead, pk=fact_id).first()
    if fact is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    action = (request.data.get("action") or "").strip().lower()
    evidence = (request.data.get("evidence") or "").strip()
    try:
        if action == "confirm":
            facts.confirm_fact(fact=fact, evidence_text=evidence, actor=request.user,
                               request=request)
        elif action == "correct":
            value = request.data.get("value")
            if value in (None, ""):
                return Response({"error": "value is required to correct a fact",
                                 "code": "missing_value"},
                                status=status.HTTP_400_BAD_REQUEST)
            # source_type=MANUAL: an authorised human looking at the record IS the
            # confirming authority, which is also what lets this outrank a confirmed value.
            facts.correct_fact(
                lead=lead, fact_key=fact.fact_key, value=value,
                evidence_text=evidence or f"edited in the dashboard by {request.user}",
                category=fact.category, source_type="manual", actor=request.user,
                request=request, tenant=lead.tenant,
            )
        elif action == "retract":
            facts.retract_fact(fact=fact, reason=(request.data.get("reason") or "")[:300],
                               actor=request.user, request=request)
        else:
            return Response({"error": "action must be confirm, correct or retract",
                             "code": "unknown_action"},
                            status=status.HTTP_400_BAD_REQUEST)
    except facts.FactWriteError as exc:
        return Response({"error": str(exc), "code": "fact_rejected"},
                        status=status.HTTP_409_CONFLICT)

    current = LeadFact.objects.filter(lead=lead, fact_key=fact.fact_key,
                                      status="active").first()
    return Response({"fact": LeadFactSerializer(current).data if current else None})


# ─────────────────────────── memory timeline (P4-02) ───────────────────────────

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def lead_memory(request, pk):
    """The lead's append-only timeline. Filters: ?call=, ?event_type=, ?since=, ?until=."""
    from django.utils.dateparse import parse_date, parse_datetime

    lead, error = _lead_or_404(request, pk)
    if error:
        return error

    qs = LeadMemoryEvent.objects.filter(lead=lead).select_related("actor")
    call = request.query_params.get("call")
    if call:
        qs = qs.filter(call_id=call)
    event_type = (request.query_params.get("event_type") or "").strip()
    if event_type:
        qs = qs.filter(event_type__in=[t.strip() for t in event_type.split(",") if t.strip()])
    for param, lookup in (("since", "occurred_at__gte"), ("until", "occurred_at__lte")):
        raw = request.query_params.get(param)
        if not raw:
            continue
        parsed = parse_datetime(raw) or parse_date(raw)
        if parsed is not None:
            qs = qs.filter(**{lookup: parsed})

    limit, offset = _page(request)
    total = qs.count()
    rows = qs[offset:offset + limit]
    return Response({
        "results": LeadMemoryEventSerializer(rows, many=True).data,
        "count": total, "limit": limit, "offset": offset,
    })


# ─────────────────────────── review queue (P4-05 / P4-08) ───────────────────────────

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def review_queue(request):
    """Facts awaiting human adjudication. Filters: ?status= (default open), ?kind=, ?lead=."""
    tenant = require_tenant(request)
    qs = (MemoryReviewItem.objects.for_tenant(tenant)
          .select_related("lead", "conflicting_fact", "resolved_by"))

    state = (request.query_params.get("status") or ReviewStatus.OPEN).strip()
    if state != "all":
        qs = qs.filter(status=state)
    kind = (request.query_params.get("kind") or "").strip()
    if kind:
        qs = qs.filter(kind=kind)
    lead_id = request.query_params.get("lead")
    if lead_id:
        qs = qs.filter(lead_id=lead_id)

    limit, offset = _page(request)
    total = qs.count()
    return Response({
        "results": MemoryReviewItemSerializer(qs[offset:offset + limit], many=True).data,
        "count": total, "limit": limit, "offset": offset,
        "open_count": MemoryReviewItem.objects.for_tenant(tenant)
                                     .filter(status=ReviewStatus.OPEN).count(),
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def review_resolve(request, pk):
    """Accept or reject a queued change.

    Body: {"accept": bool, "note": str, "value": <optional override>}

    Accepting is what finally writes the LeadFact — which is how an uncertain extraction can
    never become a confirmed fact on its own (Appendix A).
    """
    tenant = require_tenant(request)
    item = MemoryReviewItem.objects.for_tenant(tenant).filter(pk=pk).first()
    if item is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    if item.status != ReviewStatus.OPEN:
        return Response({"error": "this item was already resolved",
                         "code": "already_resolved"}, status=status.HTTP_409_CONFLICT)

    accept = bool(request.data.get("accept"))
    item, fact = facts.resolve_review(
        item=item, accept=accept, actor=request.user, request=request,
        note=(request.data.get("note") or "")[:300],
        value_override=request.data.get("value"),
    )
    return Response({
        "item": MemoryReviewItemSerializer(item).data,
        "fact": LeadFactSerializer(fact).data if fact else None,
    })


# ─────────────────────────── campaigns ───────────────────────────

class CampaignListCreate(generics.ListCreateAPIView):
    """Tenant campaigns — the dimension AI questions are assigned to (P4-09) and question
    analytics are segmented by (P4-21)."""
    serializer_class = CampaignSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]
    pagination_class = None  # a tenant has a handful — return a plain array

    def get_queryset(self):
        return (Campaign.objects.for_tenant(require_tenant(self.request))
                .annotate(lead_count=Count("leads")).order_by("-is_active", "name"))

    def perform_create(self, serializer):
        from tenants import audit

        campaign = serializer.save(tenant=require_tenant(self.request))
        audit.log("campaign.create", request=self.request,
                  tenant=campaign.tenant, target_type="campaign", target_id=campaign.id,
                  name=campaign.name)


class CampaignDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CampaignSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]

    def get_queryset(self):
        return (Campaign.objects.for_tenant(require_tenant(self.request))
                .annotate(lead_count=Count("leads")))

    def perform_update(self, serializer):
        from tenants import audit

        campaign = serializer.save()
        audit.log("campaign.update", request=self.request, tenant=campaign.tenant,
                  target_type="campaign", target_id=campaign.id, name=campaign.name)

    def perform_destroy(self, instance):
        from tenants import audit

        audit.log("campaign.delete", request=self.request, tenant=instance.tenant,
                  target_type="campaign", target_id=instance.id, name=instance.name)
        # Lead.campaign is SET_NULL, so retiring a campaign never deletes the leads it
        # brought in — they simply stop being attributed to it.
        instance.delete()
