"""
Twilio outbound voice (Part M-5) — places a call that connects to our ConversationRelay
voice agent. Drop-in replacement for the Retell outbound path; same compliance gate.
"""
import logging

from django.conf import settings

from crm.models import CallLog
from crm.utils.consent import can_call

logger = logging.getLogger(__name__)


def _client(account_sid: str, auth_token: str):
    from twilio.rest import Client

    if not (account_sid and auth_token):
        raise RuntimeError("Twilio credentials are not configured")
    return Client(account_sid, auth_token)


def start_outbound_call(lead, call_type: str = "qualify") -> dict:
    """Gate → dial via the tenant's Twilio → connect to /voice/twiml (ConversationRelay) → log."""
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

    account_sid, auth_token, from_number = tenancy.twilio_creds(tenant)
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    if not base or not from_number:
        return {"started": False, "reason": "VOICE_PUBLIC_BASE or tenant Twilio from-number not configured"}

    tenant_q = f"&tenant_id={tenant.id}" if tenant else ""
    try:
        call = _client(account_sid, auth_token).calls.create(
            to=lead.phone,
            from_=from_number,
            url=f"{base}/voice/twiml?lead_id={lead.id}{tenant_q}",
        )
    except Exception:
        # Redacted (Phase 2, 2F): raw provider error text (URLs, SIDs, payload fragments)
        # stays in the server logs under this correlation id — never in API responses or
        # user-visible CallLog fields.
        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        logger.exception("Twilio call creation failed for lead %s (correlation_id=%s)",
                         lead.id, cid)
        CallLog.objects.create(
            tenant=tenant, lead=lead, call_type=call_type, status="failed",
            summary=f"Twilio error — call could not be placed (ref {cid[:12]})",
        )
        return {"started": False, "reason": "twilio error: call could not be placed",
                "correlation_id": cid}

    sid = getattr(call, "sid", "") or ""
    try:
        from voice import script as _script
        call_script = _script.script_for_dial(lead, tenant=tenant)
    except Exception:
        logger.exception("call-script snapshot failed for lead %s", lead.id)
        call_script = {}
    call_log = CallLog.objects.create(tenant=tenant, lead=lead, retell_call_id=f"twilio:{sid}",
                                      provider="twilio", call_type=call_type, status="ongoing",
                                      script=call_script)
    usage.record(tenant, "call", 1, call_log=call_log, external_ref=f"call:{call_log.id}")
    from tenants import audit

    audit.log("call.started", tenant=tenant, target_type="lead", target_id=lead.id,
              call_type=call_type, call_sid=sid)
    lead.status = "calling"
    lead.call_attempts = (lead.call_attempts or 0) + 1
    lead.save(update_fields=["status", "call_attempts", "updated_at"])
    logger.info("Started Twilio voice call %s for lead %s", sid, lead.id)
    return {"started": True, "reason": "ok", "call_id": sid}
