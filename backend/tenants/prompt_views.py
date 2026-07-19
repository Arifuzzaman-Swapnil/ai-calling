"""
Prompt versioning + A/B management (admin only).

Each tenant can keep several AgentPrompt VERSIONS. `voice.tenancy.active_prompt` selects among the
active ones (single active = always that prompt; several active = weighted A/B). Authoring a new
version never disrupts live calls until it is explicitly activated. When NO version is active the
agent falls back to TenantConfig.agent_prompt, then the bundled default (voice.agent._base_prompt).
"""
from django.db.models import Avg, Count, Max, Q
from rest_framework import generics, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import AgentPrompt, CallLog, Disposition
from tenants.permissions import IsTenantAdmin
from tenants.utils import require_tenant


class AgentPromptSerializer(serializers.ModelSerializer):
    char_count = serializers.SerializerMethodField()

    class Meta:
        model = AgentPrompt
        fields = ["id", "name", "content", "version", "is_active", "weight",
                  "char_count", "created_at", "updated_at"]
        read_only_fields = ["version", "created_at", "updated_at"]

    def get_char_count(self, obj):
        return len(obj.content or "")


class AgentPromptListCreate(generics.ListCreateAPIView):
    serializer_class = AgentPromptSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]
    pagination_class = None  # a tenant has only a handful of versions — return a plain array

    def get_queryset(self):
        return (AgentPrompt.objects.filter(tenant=require_tenant(self.request))
                .order_by("-is_active", "-version", "-created_at"))

    def perform_create(self, serializer):
        tenant = require_tenant(self.request)
        next_version = (AgentPrompt.objects.filter(tenant=tenant)
                        .aggregate(m=Max("version"))["m"] or 0) + 1
        # New versions start INACTIVE (a draft) — authoring never changes live behaviour until
        # the version is explicitly activated.
        serializer.save(tenant=tenant, version=next_version, is_active=False)


class AgentPromptDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AgentPromptSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]

    def get_queryset(self):
        return AgentPrompt.objects.filter(tenant=require_tenant(self.request))


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def activate_prompt(request, pk):
    """Make this version live. Default is EXCLUSIVE — it becomes the sole active prompt and every
    other version for this tenant is deactivated. Pass {"exclusive": false} to instead add it to a
    weighted A/B pool alongside the other active versions (optionally with {"weight": N})."""
    tenant = require_tenant(request)
    prompt = AgentPrompt.objects.filter(tenant=tenant, pk=pk).first()
    if not prompt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    exclusive = request.data.get("exclusive", True)
    if exclusive:
        AgentPrompt.objects.filter(tenant=tenant).exclude(pk=pk).update(is_active=False)
    prompt.is_active = True
    weight = request.data.get("weight")
    if weight is not None:
        try:
            prompt.weight = max(1, int(weight))
        except (TypeError, ValueError):
            pass
    prompt.save(update_fields=["is_active", "weight", "updated_at"])
    return Response(AgentPromptSerializer(prompt).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def prompt_report(request):
    """Per-version outcome report on REAL calls: how each prompt version actually performed —
    call volume, booking rate, and the AI QA scores. Lets an A/B test be judged on live results,
    not just the offline eval. Only calls stamped with a version (post this feature) are counted."""
    tenant = require_tenant(request)
    # Live per-version outcomes on REAL calls (Wave 4): calls stamped with CallLog.prompt (set in
    # agent.init_session at A/B selection), booking rate, and the CallAnalysis LLM QA score +
    # hallucination rate. Prompts with no calls yet show zeros.
    stats = {
        r["prompt"]: r
        for r in (CallLog.objects.filter(tenant=tenant, prompt__isnull=False)
                  .values("prompt")
                  .annotate(
                      calls=Count("id"),
                      booked=Count("id", filter=Q(disposition=Disposition.BOOKED)),
                      avg_ai_score=Avg("analysis__ai_score"),
                      avg_objection=Avg("analysis__objection_handling_score"),
                      hallucinations=Count("id", filter=Q(analysis__hallucination_detected=True)),
                  ))
    }
    report = []
    for p in AgentPrompt.objects.filter(tenant=tenant):
        r = stats.get(p.id, {})
        calls = r.get("calls", 0) or 0
        booked = r.get("booked", 0) or 0
        report.append({
            "prompt_id": p.id,
            "name": p.name,
            "version": p.version,
            "is_active": p.is_active,
            "weight": p.weight,
            "calls": calls,
            "booked": booked,
            "booking_rate": round(booked / calls, 3) if calls else 0.0,
            "avg_ai_score": round(r["avg_ai_score"], 1) if r.get("avg_ai_score") is not None else None,
            "avg_objection_score": round(r["avg_objection"], 1) if r.get("avg_objection") is not None else None,
            "hallucination_rate": round((r.get("hallucinations", 0) or 0) / calls, 3) if calls else 0.0,
        })
    report.sort(key=lambda x: (not x["is_active"], -(x["version"] or 0)))
    return Response({"report": report})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def deactivate_prompt(request, pk):
    """Take a version out of the live pool. If it was the only active one, the agent falls back to
    the tenant's base prompt / bundled default."""
    tenant = require_tenant(request)
    prompt = AgentPrompt.objects.filter(tenant=tenant, pk=pk).first()
    if not prompt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    prompt.is_active = False
    prompt.save(update_fields=["is_active", "updated_at"])
    return Response(AgentPromptSerializer(prompt).data)
