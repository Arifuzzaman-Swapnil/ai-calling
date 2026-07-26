"""
Pre-call AI Q&A script generation (flow step 2).

Before dialing, build a structured, per-lead call plan — opening, goals, questions,
objection handling, talking points — grounded in the lead's profile + the tenant's approved
knowledge base (RAG). It is persisted on `Lead.call_script` (an editable draft the dashboard
can view/regenerate), snapshotted onto `CallLog.script` at dial time, and injected into the
live agent by `voice/agent.init_session` → `system_prompt(..., script=...)`.

Degrades gracefully: any failure returns a sensible generic script so a call is never blocked.
"""
import json
import logging

from django.conf import settings

from voice import rag, tenancy

logger = logging.getLogger(__name__)

SCRIPT_KEYS = ("opening", "goals", "questions", "objections", "talking_points")

_SYS = (
    "You are a sales-operations assistant for a real-estate calling team. Given a lead's "
    "profile and approved knowledge-base facts, produce a concise, practical phone-call plan "
    "the live AI agent will follow. Be specific to THIS lead and their stated interest. Give "
    "NO legal, tax, mortgage, valuation, or price advice. Output STRICT JSON only."
)


def _model() -> str:
    return getattr(settings, "SCRIPT_MODEL", "") or tenancy.openai_model()


def _client():
    from openai import OpenAI

    key = tenancy.openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not configured")
    return OpenAI(api_key=key)


def _lead_brief(lead) -> str:
    if not lead:
        return "(no lead record — cold inbound)"
    parts = [
        f"name: {lead.full_name or '(unknown)'}",
        f"service interest: {lead.get_service_interest_display() if lead.service_interest else '(unknown)'}",
        f"source: {lead.get_lead_source_display() if lead.lead_source else '(unknown)'}",
    ]
    if lead.message:
        parts.append(f"their message: {lead.message[:400]}")
    if lead.target_locations:
        parts.append(f"target locations: {lead.target_locations}")
    if lead.property_type:
        parts.append(f"property type: {lead.property_type}")
    if lead.budget_min or lead.budget_max:
        parts.append(f"budget: {lead.budget_min or '?'}–{lead.budget_max or '?'}")
    if lead.timeline:
        parts.append(f"timeline: {lead.timeline}")
    if lead.financing_status:
        parts.append(f"financing: {lead.financing_status}")
    return "\n".join(f"- {p}" for p in parts)


def _as_list(v) -> list:
    """Only real arrays count — a stray string must not be iterated char-by-char."""
    return list(v) if isinstance(v, (list, tuple)) else []


def _normalize(data: dict) -> dict:
    """Coerce the model output into the canonical shape, dropping junk."""
    out: dict = {}
    out["opening"] = str(data.get("opening") or "").strip()
    out["goals"] = [str(x).strip() for x in _as_list(data.get("goals")) if str(x).strip()][:6]
    out["questions"] = [str(x).strip() for x in _as_list(data.get("questions")) if str(x).strip()][:10]
    objs = []
    for o in _as_list(data.get("objections"))[:6]:
        if isinstance(o, dict):
            trig = str(o.get("trigger") or "").strip()
            resp = str(o.get("response") or "").strip()
            if trig or resp:
                objs.append({"trigger": trig, "response": resp})
        elif str(o).strip():
            objs.append({"trigger": "", "response": str(o).strip()})
    out["objections"] = objs
    out["talking_points"] = [
        str(x).strip() for x in _as_list(data.get("talking_points")) if str(x).strip()
    ][:6]
    return out


def _fallback_script(lead) -> dict:
    interest = (lead.get_service_interest_display() if lead and lead.service_interest else "their goals")
    name = (lead.first_name if lead and lead.first_name else "there")
    return {
        "opening": f"Hi {name}, thanks for reaching out — I'd love to learn a bit about {interest} "
                   "and see how we can help.",
        "goals": ["Understand their needs", "Qualify timeline and budget", "Book a consultation"],
        "questions": [
            "What are you hoping to accomplish?",
            "What's your ideal timeline?",
            "Is there a particular area or property type you have in mind?",
            "Would a quick consultation with the team be helpful?",
        ],
        "objections": [
            {"trigger": "I'm just looking", "response": "Totally fine — I can share helpful info and "
             "keep you posted with no pressure."},
            {"trigger": "I'm busy right now", "response": "No problem — I can book a quick time that "
             "works better for you."},
        ],
        "talking_points": ["We tailor everything to your goals", "No obligation to move forward"],
    }


def generate_call_script(lead, tenant=None) -> dict:
    """Generate a per-lead call script. Always returns a valid script dict."""
    tenant = tenant if tenant is not None else getattr(lead, "tenant", None)
    brief = _lead_brief(lead)
    query = (lead.get_service_interest_display()
             if lead and lead.service_interest else "real estate consultation")
    try:
        kb = rag.context_for(query, tenant=tenant)
    except Exception:
        kb = ""

    user = (
        f"LEAD PROFILE:\n{brief}\n\n"
        f"APPROVED KNOWLEDGE-BASE FACTS (use ONLY these for any factual claim):\n{kb or '(none)'}\n\n"
        "Return JSON with EXACTLY these keys:\n"
        "  opening: one warm, natural sentence to open the call\n"
        "  goals: array of 3-5 short objectives for this call\n"
        "  questions: array of 4-8 specific questions tailored to this lead\n"
        "  objections: array of {trigger, response} for likely pushback\n"
        "  talking_points: array of 2-5 short points to weave in\n"
    )
    try:
        resp = _client().chat.completions.create(
            model=_model(),
            messages=[{"role": "system", "content": _SYS}, {"role": "user", "content": user}],
            temperature=0.4,
            response_format={"type": "json_object"},
        )
        data = json.loads(resp.choices[0].message.content or "{}")
        script = _normalize(data)
        if script.get("questions") or script.get("goals"):
            return script
    except Exception:
        logger.exception("call-script generation failed for lead %s", getattr(lead, "id", "?"))
    return _fallback_script(lead)


def script_for_dial(lead, tenant=None, *, direction: str = "outbound",
                    call_type: str = "") -> dict:
    """The script to snapshot onto a CallLog at dial time: the lead's saved draft if one
    exists (the user reviewed/edited it in the dashboard), else freshly generated and saved
    back to the lead so the dashboard reflects it. Never raises.

    Phase 4: the tenant's custom question plan is attached under `question_plan` on EVERY
    dial, even when the free-text draft is reused. The draft is a saved artifact; the plan is
    not — it depends on what the lead has since confirmed, so a stale one would have the
    agent asking for a budget the caller gave last week (P4-12).
    """
    if lead is not None and getattr(lead, "call_script", None):
        script = dict(lead.call_script)
    else:
        script = generate_call_script(lead, tenant=tenant)
        if lead is not None:
            try:
                from django.utils import timezone as djtz

                lead.call_script = script
                lead.call_script_updated_at = djtz.now()
                lead.save(update_fields=["call_script", "call_script_updated_at", "updated_at"])
            except Exception:
                logger.exception("failed to persist generated call script for lead %s",
                                 getattr(lead, "id", "?"))
            script = dict(script)

    plan = question_plan_for(lead, tenant=tenant, direction=direction, call_type=call_type)
    if plan:
        script["question_plan"] = plan
    return script


def question_plan_for(lead, *, tenant=None, direction: str = "outbound",
                      call_type: str = "") -> dict:
    """The custom-question plan for this call, or {} when the tenant has no active set.

    Never raises: a tenant with no questions configured (the default) must dial exactly as it
    did before Phase 4, and a bug in question selection must not cost a call.
    """
    if lead is None:
        return {}
    try:
        from intelligence.services.selection import build_plan

        return build_plan(lead, tenant=tenant, direction=direction, call_type=call_type)
    except Exception:
        logger.exception("question plan build failed for lead %s", getattr(lead, "id", "?"))
        return {}
