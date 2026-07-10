"""
Twilio outbound voice (Part M-5) — places a call that connects to our ConversationRelay
voice agent. Drop-in replacement for the Retell outbound path; same compliance gate.
"""
import logging

from django.conf import settings

from crm.models import CallLog
from crm.utils.consent import can_call
from tenants import usage
from voice import tenancy

logger = logging.getLogger(__name__)


def _client(account_sid: str, auth_token: str):
    from twilio.rest import Client

    if not (account_sid and auth_token):
        raise RuntimeError("Twilio credentials are not configured")
    return Client(account_sid, auth_token)


def start_outbound_call(lead, call_type: str = "qualify") -> dict:
    """Gate → dial via the tenant's Twilio → connect to /voice/twiml (ConversationRelay) → log."""
    tenant = getattr(lead, "tenant", None)
    
    allowed, reason = can_call(lead)
    if not allowed:
        logger.info("Voice call skipped for lead %s: %s", lead.id, reason)
        CallLog.objects.create(
            tenant=tenant, lead=lead, provider="twilio",
            call_type=call_type, status="failed", summary=f"Blocked: {reason}"
        )
        return {"started": False, "reason": reason}

    # Plan/quota gate (Part P4): block once the monthly call-minute limit is hit.
    if tenant is not None:
        ok, qreason = usage.within_call_quota(tenant)
        if not ok:
            logger.info("Voice call blocked for lead %s: %s", lead.id, qreason)
            CallLog.objects.create(
                tenant=tenant, lead=lead, provider="twilio",
                call_type=call_type, status="failed", summary=f"Blocked: {qreason}"
            )
            return {"started": False, "reason": qreason}

    account_sid, auth_token, from_number = tenancy.twilio_creds(tenant)
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    if not base or not from_number:
        reason = "VOICE_PUBLIC_BASE or tenant Twilio from-number not configured"
        CallLog.objects.create(
            tenant=tenant, lead=lead, provider="twilio",
            call_type=call_type, status="failed", summary=f"Blocked: {reason}"
        )
        return {"started": False, "reason": reason}

    tenant_q = f"&tenant_id={tenant.id}" if tenant else ""
    try:
        call = _client(account_sid, auth_token).calls.create(
            to=lead.phone,
            from_=from_number,
            machine_detection="Enable",
            async_amd="true",
            async_amd_status_callback=f"{base}/voice/amd-webhook",
            async_amd_status_callback_method="POST",
            url=f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}",
            record=True,
            recording_status_callback=f"{base}/voice/recording-callback",
            recording_status_callback_event=["completed"]
        )
    except Exception as exc:
        logger.exception("Twilio call creation failed for lead %s", lead.id)
        CallLog.objects.create(
            tenant=tenant, lead=lead, call_type=call_type, status="failed",
            summary=f"Twilio error: {exc}",
        )
        return {"started": False, "reason": f"twilio error: {exc}"}

    sid = getattr(call, "sid", "") or ""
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
        
    call_log = CallLog.objects.create(tenant=tenant, lead=lead, retell_call_id=f"twilio:{sid}",
                                      provider="twilio", prompt=prompt_obj, call_type=call_type, status="ongoing",
                                      script=call_script)
    usage.record(tenant, "call", 1, call_log=call_log)
    from tenants import audit

    audit.log("call.started", tenant=tenant, target_type="lead", target_id=lead.id,
              call_type=call_type, call_sid=sid)
    lead.status = "calling"
    lead.call_attempts = (lead.call_attempts or 0) + 1
    lead.save(update_fields=["status", "call_attempts", "updated_at"])
    logger.info("Started Twilio voice call %s for lead %s", sid, lead.id)
    return {"started": True, "reason": "ok", "call_id": sid}


def transfer_call(call_sid: str, to_number: str, tenant=None):
    """
    Dynamically transfers an in-progress Twilio call to a human agent.
    We do this by updating the call's TwiML in-flight via the REST API to a <Dial> verb.
    """
    from xml.sax.saxutils import escape, quoteattr

    from crm.utils.validate import normalize_phone

    account_sid, auth_token, from_number = tenancy.twilio_creds(tenant)
    dest = normalize_phone(to_number)
    if not dest:
        raise RuntimeError(f"Invalid transfer destination number: {to_number!r}")
    caller = normalize_phone(from_number) or from_number
    try:
        # Escape/quote the operands so a malformed configured number can't produce broken TwiML.
        twiml = f"<Response><Dial callerId={quoteattr(caller)}>{escape(dest)}</Dial></Response>"
        _client(account_sid, auth_token).calls(call_sid).update(twiml=twiml)
        logger.info("Transferred Twilio call %s to %s", call_sid, dest)
        return True
    except Exception as exc:
        logger.exception("Failed to transfer Twilio call %s", call_sid)
        raise RuntimeError(f"Transfer failed: {exc}")
