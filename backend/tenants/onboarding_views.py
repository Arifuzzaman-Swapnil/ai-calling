import logging

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import TenantConfig

logger = logging.getLogger(__name__)


def _compose_business_facts(data, business_name: str) -> str:
    """Turn the wizard answers into a single approved-facts document (markdown).

    Accepts EITHER a freeform blob (`business_facts` / `business_info`) OR structured fields
    (services, service_area, hours, …). This document becomes the agent's primary knowledge so
    it can actually answer callers — the whole point of the wizard."""
    blob = (data.get("business_facts") or data.get("business_info") or "").strip()
    if blob:
        return blob
    lines = [f"# {business_name or 'Our business'} — business information"]
    fieldmap = [
        ("services", "Services / what we offer"),
        ("service_area", "Service area"),
        ("hours", "Hours"),
        ("pricing", "Pricing / packages"),
        ("contact", "Contact"),
        ("website", "Website"),
        ("about", "About us"),
        ("faq", "Common questions"),
    ]
    for key, label in fieldmap:
        val = (data.get(key) or "").strip()
        if val:
            lines.append(f"\n## {label}\n{val}")
    return "\n".join(lines) if len(lines) > 1 else ""


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def submit_wizard(request):
    """
    Complete onboarding: set the business profile AND turn the entered business facts into
    approved knowledge (chunked + embedded) so the agent is informed from day one — instead of
    a generic prompt with an empty knowledge base (which left callers with an agent that stalls).
    """
    membership = request.user.memberships.first()
    if not membership:
        return Response({"error": "No tenant found"}, status=400)

    tenant = membership.tenant
    config, _ = TenantConfig.objects.get_or_create(tenant=tenant)

    industry = (request.data.get("industry") or "general").strip()
    business_name = (request.data.get("business_name") or "").strip()
    agent_name = (request.data.get("agent_name") or "Alex").strip() or "Alex"

    config.business_name = business_name
    config.agent_name = agent_name

    # Industry-flavored behavior prompt. Business FACTS come from the knowledge base (below),
    # never hardcoded here — so the agent only states things the tenant actually provided.
    if industry == "real_estate":
        config.agent_prompt = (
            f"You are {agent_name}, a friendly assistant for {business_name}, a real estate "
            f"business. Qualify the lead briefly (budget, timeline, pre-approval) and book a "
            f"consultation when it fits. Answer factual questions only from your approved facts."
        )
    elif industry == "medical":
        config.agent_prompt = (
            f"You are {agent_name}, a virtual receptionist for {business_name}. Collect the "
            f"reason for the visit and book an appointment. Answer only from your approved facts."
        )
    else:
        config.agent_prompt = (
            f"You are {agent_name}, a virtual assistant for {business_name}. Answer questions "
            f"from your approved facts and book appointments. Never guess — offer a callback."
        )
    # Use the dynamic, engaging default greeting (built from agent + business name) unless the
    # tenant later sets a custom one.
    config.welcome_greeting = ""

    # ── Build #1: capture business facts → approved knowledge ──
    facts = _compose_business_facts(request.data, business_name)
    if facts:
        config.business_facts = facts
    config.save()

    # Auto-ingest (chunk + embed) so the agent knows the business immediately. Best-effort:
    # never fail onboarding if embeddings are briefly unavailable — the user can hit Rebuild.
    kb_chunks, kb_error = 0, None
    try:
        from voice.ingest import rebuild_knowledge
        kb_chunks = rebuild_knowledge(tenant, include_default_files=False).get("created", 0)
    except Exception:
        # Redacted (Phase 2, 2F): the raw provider/OpenAI error stays in server logs.
        logger.exception("onboarding KB ingest failed")
        kb_error = "knowledge ingest failed — you can retry from Settings → Rebuild"

    return Response({
        "message": "Onboarding complete",
        "kb_chunks": kb_chunks,
        "kb_error": kb_error,
        "config": {
            "business_name": config.business_name,
            "agent_name": config.agent_name,
            "agent_prompt": config.agent_prompt,
            "has_business_facts": bool(facts),
        },
    })
