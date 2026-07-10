"""
Retell AI client wrapper (spec §8, §13.1 step 4).

`trigger_outbound_call` is the single entry point used by both the intake flow and
the admin "Call now" action. It enforces the compliance gate, places the call via
the Retell SDK, and records a CallLog.
"""
import logging

from django.conf import settings

from crm.models import CallLog
from crm.utils.consent import can_call

logger = logging.getLogger(__name__)


def _client():
    from retell import Retell  # imported lazily so the project loads without creds

    api_key = settings.RETELL["API_KEY"]
    if not api_key:
        raise RuntimeError("RETELL_API_KEY is not configured")
    return Retell(api_key=api_key)


def build_dynamic_variables(lead) -> dict:
    """Context passed to the Retell agent before the call (spec §4, A2). All strings."""
    return {
        "first_name": lead.first_name or "there",
        "last_name": lead.last_name or "",
        "service_interest": lead.get_service_interest_display(),
        "message": lead.message or "",
        "lead_id": str(lead.id),
        "source_page": lead.source_page or "",
        "property_id": lead.property_id or "",
        "transfer_number_default": settings.TRANSFER_NUMBER_DEFAULT,
        "transfer_number_fallback": settings.TRANSFER_NUMBER_FALLBACK,
        # Aliases for the single-prompt agent's {{name}}/{{phone}}/{{email}}/{{summary}} vars.
        "name": lead.full_name or lead.first_name or "there",
        "phone": lead.phone or "",
        "email": lead.email or "",
        "summary": lead.message or "",
    }


def _retell_call(lead, call_type: str = "qualify") -> dict:

    allowed, reason = can_call(lead)
    if not allowed:
        logger.info("Call skipped for lead %s: %s", lead.id, reason)
        CallLog.objects.create(
            tenant=getattr(lead, "tenant", None), lead=lead, provider="retell",
            call_type=call_type, status="failed", summary=f"Blocked: {reason}"
        )
        return {"started": False, "reason": reason}

    try:
        client = _client()
        call = client.call.create_phone_call(
            from_number=settings.RETELL["FROM_NUMBER"],
            to_number=lead.phone,
            override_agent_id=settings.RETELL["AGENT_ID"] or None,
            retell_llm_dynamic_variables=build_dynamic_variables(lead),
            metadata={"lead_id": str(lead.id), "call_type": call_type},
        )
    except Exception as exc:  # network/SDK/credential error
        logger.exception("Retell call creation failed for lead %s", lead.id)
        tenant = getattr(lead, "tenant", None)
        CallLog.objects.create(
            tenant=tenant, lead=lead, call_type=call_type, status="failed",
            summary=f"Retell error: {exc}",
        )
        return {"started": False, "reason": f"retell error: {exc}"}

    call_id = getattr(call, "call_id", "") or ""
    try:
        from voice import script as _script
        call_script = _script.script_for_dial(lead, tenant=getattr(lead, "tenant", None))
    except Exception:
        logger.exception("call-script snapshot failed for lead %s", lead.id)
        call_script = {}
    try:
        from voice.tenancy import active_prompt
        prompt_obj = active_prompt(getattr(lead, "tenant", None))
    except Exception:
        prompt_obj = None

    CallLog.objects.create(
        tenant=getattr(lead, "tenant", None),
        lead=lead,
        retell_call_id=call_id,
        provider="retell",
        prompt=prompt_obj,
        call_type=call_type,
        status=getattr(call, "call_status", "registered"),
        script=call_script,
    )
    lead.status = "calling"
    lead.call_attempts = (lead.call_attempts or 0) + 1
    lead.save(update_fields=["status", "call_attempts", "updated_at"])

    logger.info("Started Retell call %s for lead %s", call_id, lead.id)
    return {"started": True, "reason": "ok", "call_id": call_id}

def trigger_outbound_call(lead, call_type: str = "qualify") -> dict:
    """
    Gate → place call → log. Returns {started, reason, call_id?}.
    Single entry point for ALL dialing (admin, intake, test_call, sheet, /calls/start).
    Routes to the configured voice provider with automatic fallback circuit breaker.
    """
    tenant = getattr(lead, "tenant", None)
    cfg = getattr(tenant, "config", None) if tenant else None
    
    primary = cfg.primary_provider if cfg else settings.VOICE.get("PROVIDER", "twilio")
    fallback = cfg.fallback_provider if cfg else None
    
    def _call(provider):
        if provider == "twilio":
            from crm.services.telephony import start_outbound_call
            return start_outbound_call(lead, call_type=call_type)
        elif provider == "telnyx":
            try:
                from crm.services.telephony_telnyx import start_outbound_call
                return start_outbound_call(lead, call_type=call_type)
            except ImportError:
                return {"started": False, "reason": "Telnyx provider not configured"}
        else:
            return _retell_call(lead, call_type)
            
    res = _call(primary)
    if not res.get("started") and fallback and fallback != primary:
        logger.warning(f"Primary provider {primary} failed for lead {lead.id}. Failing over to {fallback}.")
        res = _call(fallback)
        
    return res
