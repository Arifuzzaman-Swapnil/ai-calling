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
from tenants import usage
from voice import tenancy

logger = logging.getLogger(__name__)

# {app_id} = the TeXML Application ID (Telnyx "connection_id" for TeXML calls).
_TEXML_CALLS_URL = "https://api.telnyx.com/v2/texml/calls/{app_id}"


def start_outbound_call(lead, call_type: str = "qualify") -> dict:
    """Gate → dial via Telnyx TeXML → connect to /voice/twiml (ConversationRelay) → log."""
    tenant = getattr(lead, "tenant", None)
    
    allowed, reason = can_call(lead)
    if not allowed:
        logger.info("Voice call skipped for lead %s: %s", lead.id, reason)
        CallLog.objects.create(
            tenant=tenant, lead=lead, provider="telnyx",
            call_type=call_type, status="failed", summary=f"Blocked: {reason}"
        )
        return {"started": False, "reason": reason}

    # Plan/quota gate (Part P4): block once the monthly call-minute limit is hit.
    if tenant is not None:
        ok, qreason = usage.within_call_quota(tenant)
        if not ok:
            logger.info("Voice call blocked for lead %s: %s", lead.id, qreason)
            CallLog.objects.create(
                tenant=tenant, lead=lead, provider="telnyx",
                call_type=call_type, status="failed", summary=f"Blocked: {qreason}"
            )
            return {"started": False, "reason": qreason}

    api_key, from_number, app_id = tenancy.telnyx_creds(tenant)
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    if not (api_key and from_number and app_id and base):
        reason = "Telnyx not configured (TELNYX_API_KEY/FROM_NUMBER/TEXML_APP_ID or VOICE_PUBLIC_BASE)"
        CallLog.objects.create(
            tenant=tenant, lead=lead, provider="telnyx",
            call_type=call_type, status="failed", summary=f"Blocked: {reason}"
        )
        return {"started": False, "reason": reason}

    tenant_q = f"&tenant_id={tenant.id}" if tenant else ""
    texml_url = f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}&provider=telnyx"
    # Text mode (ConversationRelay) is our only path: Telnyx does ALL the audio (STT + TTS), so
    # there is NO raw media stream that needs a specific codec. We therefore do NOT force
    # PreferredCodecs — forcing µ-law (PCMU) on international routes (e.g. Bangladesh) that natively
    # use a-law/G.729 makes Telnyx transcode the leg, which muffles the audio and adds noise.
    # Letting Telnyx negotiate the best codec for the route gives the clearest call. (Only re-add a
    # forced codec if the raw-audio Realtime path is ever re-enabled — see VOICE.ALLOW_REALTIME.)
    dial = {"From": from_number, "To": lead.phone, "Url": texml_url}
    if settings.VOICE.get("ALLOW_REALTIME"):
        dial["PreferredCodecs"] = "PCMU"  # Realtime API needs µ-law/a-law/PCM16, never G.729
    try:
        resp = requests.post(
            _TEXML_CALLS_URL.format(app_id=app_id),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=dial,
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json() or {}
    except Exception as exc:
        logger.exception("Telnyx call creation failed for lead %s", lead.id)
        CallLog.objects.create(
            tenant=tenant, lead=lead, call_type=call_type, status="failed",
            summary=f"Telnyx error: {exc}",
        )
        return {"started": False, "reason": f"telnyx error: {exc}"}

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
        call_script = _script.script_for_dial(lead, tenant=tenant)
    except Exception:
        logger.exception("call-script snapshot failed for lead %s", lead.id)
        call_script = {}
    try:
        from voice.tenancy import active_prompt
        prompt_obj = active_prompt(tenant)
    except Exception:
        prompt_obj = None
        
    call_log = CallLog.objects.create(tenant=tenant, lead=lead, retell_call_id=f"telnyx:{call_id}",
                                      provider="telnyx", prompt=prompt_obj, call_type=call_type, status="ongoing",
                                      script=call_script)
    usage.record(tenant, "call", 1, call_log=call_log)
    from tenants import audit

    audit.log("call.started", tenant=tenant, target_type="lead", target_id=lead.id,
              call_type=call_type, call_sid=call_id)
    lead.status = "calling"
    lead.call_attempts = (lead.call_attempts or 0) + 1
    lead.save(update_fields=["status", "call_attempts", "updated_at"])
    logger.info("Started Telnyx voice call %s for lead %s", call_id, lead.id)
    return {"started": True, "reason": "ok", "call_id": call_id}


def transfer_call(call_sid: str, to_number: str, tenant=None):
    """
    Dynamically transfers an in-progress Telnyx TeXML call to a human agent by updating the
    call in-flight with new TeXML (a <Dial> verb) via the Twilio-compatible TeXML REST API:

        POST /v2/texml/Accounts/{account_sid}/Calls/{call_sid}   (form-encoded, key "Texml")

    NOTE: this endpoint requires the TeXML Account SID (a stable per-account UUID) — configure
    it as TELNYX_ACCOUNT_SID or per-tenant TenantConfig.telnyx_account_sid. The previous code
    POSTed to the *create* surface (/v2/texml/calls/{id}) with Twilio's "Twiml" key as JSON,
    which never updated the leg — so every Telnyx transfer silently failed.
    """
    from xml.sax.saxutils import escape, quoteattr

    from crm.utils.validate import normalize_phone

    api_key, from_number, _ = tenancy.telnyx_creds(tenant)
    account_sid = tenancy.telnyx_account_sid(tenant)
    if not account_sid:
        raise RuntimeError(
            "Telnyx transfer requires a TeXML Account SID "
            "(set TELNYX_ACCOUNT_SID or tenant telnyx_account_sid)"
        )
    dest = normalize_phone(to_number)
    if not dest:
        raise RuntimeError(f"Invalid transfer destination number: {to_number!r}")
    caller = normalize_phone(from_number) or from_number
    try:
        texml = f"<Response><Dial callerId={quoteattr(caller)}>{escape(dest)}</Dial></Response>"
        resp = requests.post(
            f"https://api.telnyx.com/v2/texml/Accounts/{account_sid}/Calls/{call_sid}",
            headers={"Authorization": f"Bearer {api_key}"},
            data={"Texml": texml},  # UpdateCallRequest is form-urlencoded; key is CamelCase "Texml"
            timeout=10,
        )
        resp.raise_for_status()
        logger.info("Transferred Telnyx call %s to %s", call_sid, dest)
        return True
    except Exception as exc:
        logger.exception("Failed to transfer Telnyx call %s", call_sid)
        raise RuntimeError(f"Transfer failed: {exc}")
