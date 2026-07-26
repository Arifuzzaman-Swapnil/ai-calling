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


def trigger_outbound_call(lead, call_type: str = "qualify", brain: str = "") -> dict:
    """
    Gate → place call → log. Returns {started, reason, call_id?}.
    Single entry point for ALL dialing (admin, intake, test_call, sheet, /calls/start).
    Routes to the configured voice provider (Twilio self-hosted by default; Retell legacy).
    `brain` is an optional per-call reasoning-brain override (Phase 1.5); "" = system default.

    Idempotent per attempt (Phase 2, 2E): the key includes lead.call_attempts, so a
    double-click / retried request / concurrent scheduler pass for the SAME attempt replays
    or refuses instead of double-dialing, while the next legitimate attempt (call_attempts
    incremented at dial time) gets a fresh key. FAIL-CLOSED: if the ledger can't be verified,
    we refuse to dial (§3.4 — money). A provider error of unknown outcome leaves the record
    PROCESSING until its lease expires (record-and-defer, 2F reconciles).
    """
    from crm.services import idempotency
    from tenants import flags

    # Per-provider kill switch (Phase 2, 2G): disable one carrier without a redeploy.
    provider = settings.VOICE["PROVIDER"]
    if not flags.is_enabled(f"provider:{provider}", tenant=getattr(lead, "tenant", None)):
        return {"started": False, "reason": f"provider {provider} disabled by operator"}

    key = f"t{lead.tenant_id or 0}:l{lead.id}:a{lead.call_attempts or 0}"
    # P3-01's "same key, different payload ⇒ conflict" clause, which this operation was
    # claiming without supplying a hash. The attempt counter is in the key, so a genuine
    # redial gets a NEW key; reaching the SAME key with a different call_type/brain/provider
    # means two dispatchers disagree about what this attempt is — dial neither.
    acq = idempotency.acquire("call:start", key, tenant=getattr(lead, "tenant", None),
                              req_hash=idempotency.request_hash({
                                  "lead": lead.id, "call_type": call_type or "",
                                  "brain": brain or "", "provider": provider}),
                              lease_seconds=90, ttl_days=1, fail_open=False)
    if acq.replay:
        return acq.response or {"started": False, "reason": "duplicate call attempt"}
    if acq.in_progress:
        return {"started": False, "reason": "call initiation already in progress"}
    if acq.conflict:
        logger.error("call:start identity conflict for lead %s attempt %s — not dialing",
                     lead.id, lead.call_attempts or 0)
        return {"started": False, "reason": "conflicting call parameters for this attempt"}
    if not acq.proceed:
        return {"started": False, "reason": "cannot verify duplicate-safety — refusing to dial"}

    result = _dispatch_outbound_call(lead, call_type, brain=brain)

    if result.get("started"):
        idempotency.mark_succeeded(acq.record, payload=result, result_type="call",
                                   result_id=result.get("call_id", ""))
    elif "error" in (result.get("reason") or ""):
        # Provider error — the dial may or may not have reached the carrier. Leave the record
        # PROCESSING so the same attempt is NOT blindly repeated inside the lease window.
        pass
    else:
        # Clean policy refusal (consent/DNC/quota/window) — nothing external happened.
        idempotency.mark_failed(acq.record, error_code="POLICY_DENIAL", retryable=True,
                                payload=result)
    return result


def _dispatch_outbound_call(lead, call_type: str = "qualify", brain: str = "") -> dict:
    """Provider dispatch (pre-2E body of trigger_outbound_call). `brain` is threaded to the
    active provider's start_outbound_call for the per-call reasoning-brain override (Phase 1.5)."""
    if settings.VOICE["PROVIDER"] == "twilio":
        from crm.services.telephony import start_outbound_call

        return start_outbound_call(lead, call_type=call_type, brain=brain)

    if settings.VOICE["PROVIDER"] == "telnyx":
        from crm.services.telephony_telnyx import start_outbound_call

        return start_outbound_call(lead, call_type=call_type, brain=brain)

    allowed, reason = can_call(lead)
    if not allowed:
        logger.info("Call skipped for lead %s: %s", lead.id, reason)
        return {"started": False, "reason": reason}

    try:
        client = _client()
        call = client.call.create_phone_call(
            from_number=settings.RETELL["FROM_NUMBER"],
            to_number=lead.phone,
            override_agent_id=settings.RETELL["AGENT_ID"] or None,
            retell_llm_dynamic_variables=build_dynamic_variables(lead),
            metadata={
                "lead_id": str(lead.id), "call_type": call_type,
                "tenant_id": str(lead.tenant_id) if lead.tenant_id else "",
            },
        )
    except Exception:  # network/SDK/credential error
        # Redacted (Phase 2, 2F): raw SDK/provider text only in server logs, keyed by
        # correlation id — never in API responses or user-visible CallLog fields.
        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        logger.exception("Retell call creation failed for lead %s (correlation_id=%s)",
                         lead.id, cid)
        tenant = getattr(lead, "tenant", None)
        CallLog.objects.create(
            tenant=tenant, lead=lead, call_type=call_type, status="failed",
            summary=f"Retell error — call could not be placed (ref {cid[:12]})",
        )
        return {"started": False, "reason": "retell error: call could not be placed",
                "correlation_id": cid}

    call_id = getattr(call, "call_id", "") or ""
    try:
        from voice import script as _script
        call_script = _script.script_for_dial(lead, tenant=getattr(lead, "tenant", None),
                                              call_type=call_type)
    except Exception:
        logger.exception("call-script snapshot failed for lead %s", lead.id)
        call_script = {}
    CallLog.objects.create(
        tenant=getattr(lead, "tenant", None),
        lead=lead,
        retell_call_id=call_id,
        provider="retell",
        call_type=call_type,
        status=getattr(call, "call_status", "registered"),
        script=call_script,
    )
    lead.status = "calling"
    lead.call_attempts = (lead.call_attempts or 0) + 1
    lead.save(update_fields=["status", "call_attempts", "updated_at"])

    logger.info("Started Retell call %s for lead %s", call_id, lead.id)
    return {"started": True, "reason": "ok", "call_id": call_id}
