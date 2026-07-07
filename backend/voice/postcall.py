"""Post-call CRM update (Part M-6) — reuses the same scoring/CallLog the webhook used."""
import logging

from django.conf import settings
from django.utils import timezone

from crm.models import CallLog, Disposition, Lead
from crm.services.lead_score import score_lead

logger = logging.getLogger(__name__)


def save_call(session):
    """Write the transcript + disposition + lead score after a voice call ends."""
    lead = Lead.objects.filter(id=session.lead_id).first() if session.lead_id else None
    if not lead:
        return

    transcript = "\n".join(f"{role}: {text}" for role, text in session.transcript)
    booked = session.appointment_id is not None
    disposition = Disposition.BOOKED if booked else Disposition.QUALIFIED_MANUAL
    tenant = getattr(lead, "tenant", None)

    # Reconcile with the dial-time CallLog row instead of creating a duplicate. The provider is
    # carried on the session from the relay `setup` (customParameters). NOTE: Telnyx exposes TWO
    # ids — the REST dial returns `call_control_id` (v3:…) while the ConversationRelay `setup`
    # gives a different `CallSid` — so an exact id match alone would spawn a duplicate. We match
    # the exact id first, else the most recent still-open row for this lead+provider (the dial-
    # time "ongoing" row, which also carries the pre-call script + the real created_at → duration).
    prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
    key = f"{prefix}:{session.call_sid}"
    defaults = {
        "tenant": tenant,
        "lead": lead,
        "provider": prefix,
        "call_type": "qualify",
        "status": "ended",
        "disposition": disposition,
        "transcript": transcript,
        "summary": getattr(session, "summary", "") or _summary(session),
    }
    call_log = (
        CallLog.objects.filter(retell_call_id=key).first()
        or CallLog.objects.filter(lead=lead, provider=prefix)
                          .exclude(status__in=["ended", "failed"])
                          .order_by("-created_at").first()
    )
    if call_log is None:
        call_log = CallLog.objects.create(retell_call_id=key, **defaults)
    else:
        call_log.retell_call_id = call_log.retell_call_id or key
        for field, value in defaults.items():
            setattr(call_log, field, value)
        call_log.save()

    # Duration + call-minute metering (Part P4): created_at → now.
    now = timezone.now()
    seconds = max(0, int((now - call_log.created_at).total_seconds())) if call_log.created_at else 0
    call_log.duration_seconds = seconds
    call_log.ended_at = now
    call_log.save(update_fields=["duration_seconds", "ended_at"])
    if tenant is not None:
        from tenants import usage

        usage.record(tenant, "call_minutes", round(seconds / 60.0, 2), call_log=call_log)

    # Score from disposition (booking already handled inline by the tool).
    scored = score_lead(disposition=disposition, collected={})
    lead.urgency_score = scored["urgency_score"]
    if not booked:
        lead.status = scored["status"]
    lead.next_action = scored["next_action"]
    lead.disposition = disposition
    lead.save(update_fields=["urgency_score", "status", "next_action", "disposition", "updated_at"])
    logger.info("Voice call saved for lead %s (booked=%s)", lead.id, booked)


def _summary(session) -> str:
    """First assistant line + last few turns as a quick recap (cheap, no extra LLM call)."""
    lines = [t for r, t in session.transcript if r == "assistant"]
    return (lines[0] if lines else "")[:500]
