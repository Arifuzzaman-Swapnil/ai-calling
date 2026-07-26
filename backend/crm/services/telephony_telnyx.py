"""
Telnyx outbound voice — places a TeXML call that connects to our ConversationRelay
voice agent. Drop-in alternative to the Twilio path (crm/services/telephony.py):
same compliance gate, same relay WebSocket, same OpenAI brain — only the carrier
and the dial mechanism differ.

Flow: gate → POST https://api.telnyx.com/v2/texml/calls/{app_id} with {From,To,Url}
→ Telnyx fetches TeXML from Url (/voice/twiml?...&provider=telnyx) → <ConversationRelay>
connects the call to wss://.../voice/relay (Telnyx does STT/TTS, we exchange text).
"""
import logging

import requests
from django.conf import settings

from crm.models import CallLog
from crm.utils.consent import can_call

logger = logging.getLogger(__name__)

# {app_id} = the TeXML Application ID (Telnyx "connection_id" for TeXML calls).
_TEXML_CALLS_URL = "https://api.telnyx.com/v2/texml/calls/{app_id}"


def start_outbound_call(lead, call_type: str = "qualify", brain: str = "") -> dict:
    """Gate → dial via Telnyx TeXML → connect to /voice/twiml (ConversationRelay) → log.
    `brain` optionally overrides the reasoning brain for THIS call (Phase 1.5); "" = system default."""
    allowed, reason = can_call(lead)
    if not allowed:
        logger.info("Voice call skipped for lead %s: %s", lead.id, reason)
        return {"started": False, "reason": reason}

    from tenants import usage
    from voice import tenancy

    tenant = getattr(lead, "tenant", None)

    # Plan/quota gate (Part P4): block once the monthly call-minute limit is hit.
    if tenant is not None:
        ok, qreason = usage.within_call_quota(tenant)
        if not ok:
            logger.info("Voice call blocked for lead %s: %s", lead.id, qreason)
            return {"started": False, "reason": qreason}

    api_key, from_number, app_id = tenancy.telnyx_creds(tenant)
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    if not (api_key and from_number and app_id and base):
        return {"started": False,
                "reason": "Telnyx not configured (TELNYX_API_KEY/FROM_NUMBER/TEXML_APP_ID or VOICE_PUBLIC_BASE)"}

    # Multi-brain (Phase 1.5): resolve which reasoning brain runs this call (manual override → tenant
    # → platform default) and carry it on the TwiML URL. A manual choice for an unconfigured provider
    # is refused, not silently switched.
    from voice import brains

    bres = brains.resolve_brain(manual_override=brain, tenant=tenant)
    if brain and not bres["available"]:
        # An explicit choice for an unconfigured provider is refused, never silently switched.
        return {"started": False, "reason": f"{bres['provider']} is not configured for this account"}
    if not bres["available"]:
        # An unconfigured tenant/platform DEFAULT degrades to openai so the CallLog snapshot matches
        # the brain that will actually run (the relay applies the same fallback at setup).
        logger.warning("resolved brain %s unavailable for lead %s — falling back to openai",
                       bres["provider"], lead.id)
        bres = brains.resolve_brain(manual_override="openai", tenant=tenant)
        bres["source"] = "platform_default"  # a fallback, not a real manual choice

    tenant_q = f"&tenant_id={tenant.id}" if tenant else ""
    brain_q = f"&brain={bres['provider']}" + (f"&brain_model={bres['model']}" if bres["model"] else "")
    texml_url = f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}&provider=telnyx{brain_q}"
    try:
        resp = requests.post(
            _TEXML_CALLS_URL.format(app_id=app_id),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"From": from_number, "To": lead.phone, "Url": texml_url},
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json() or {}
    except Exception:
        # Redacted (Phase 2, 2F): raw provider text only in server logs, keyed by correlation id.
        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        logger.exception("Telnyx call creation failed for lead %s (correlation_id=%s)",
                         lead.id, cid)
        CallLog.objects.create(
            tenant=tenant, lead=lead, call_type=call_type, status="failed",
            summary=f"Telnyx error — call could not be placed (ref {cid[:12]})",
        )
        return {"started": False, "reason": "telnyx error: call could not be placed",
                "correlation_id": cid}

    # TeXML call response wraps the call under "data"; id field name varies by API surface.
    payload = body.get("data", body)
    call_id = payload.get("call_sid") or payload.get("call_control_id") or payload.get("sid") or ""
    if not call_id:
        # No id means we could never reconcile the post-call transcript/hangup to this row —
        # treat it as a failed dial instead of creating an unmatchable "ongoing" CallLog.
        logger.error("Telnyx call response missing call id for lead %s: %s", lead.id, body)
        CallLog.objects.create(
            tenant=tenant, lead=lead, provider="telnyx", call_type=call_type, status="failed",
            summary="Telnyx error: response missing call id",
        )
        return {"started": False, "reason": "telnyx error: response missing call id"}

    try:
        from voice import script as _script
        call_script = _script.script_for_dial(lead, tenant=tenant, call_type=call_type)
    except Exception:
        logger.exception("call-script snapshot failed for lead %s", lead.id)
        call_script = {}
    from utils.correlation import get_correlation_id

    call_log = CallLog.objects.create(tenant=tenant, lead=lead, retell_call_id=f"telnyx:{call_id}",
                                      provider="telnyx", call_type=call_type, status="ongoing",
                                      script=call_script,
                                      # Phase 3, P3-06: the join key for the call timeline.
                                      correlation_id=get_correlation_id() or "",
                                      brain_provider=bres["provider"], brain_model=bres["model"],
                                      brain_selection_source=bres["source"], voice_runtime=bres["runtime"])
    usage.record(tenant, "call", 1, call_log=call_log, external_ref=f"call:{call_log.id}")
    from tenants import audit

    audit.log("call.started", tenant=tenant, target_type="lead", target_id=lead.id,
              call_type=call_type, call_sid=call_id)
    lead.status = "calling"
    lead.call_attempts = (lead.call_attempts or 0) + 1
    lead.save(update_fields=["status", "call_attempts", "updated_at"])
    logger.info("Started Telnyx voice call %s for lead %s", call_id, lead.id)
    return {"started": True, "reason": "ok", "call_id": call_id}
