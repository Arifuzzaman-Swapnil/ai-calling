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
    transferred = getattr(session, "transferred", False)

    # DNC backstop (belt & braces on the in-call detector): if the caller asked not to be contacted
    # anywhere in the transcript, make sure the lead is suppressed even if the live path missed it.
    from crm.utils.consent import looks_like_dnc, revoke_all
    caller_text = " ".join(t for r, t in session.transcript if r == "user")
    if not lead.is_dnc and looks_like_dnc(caller_text):
        try:
            revoke_all(lead, source="voice-dnc-postcall",
                       note="Do-not-call request detected in the call transcript.")
        except Exception:
            logger.exception("post-call DNC suppression failed for lead %s", lead.id)

    # Precedence: DNC suppression wins; then a booking; a live-agent handoff outranks a plain
    # qualified follow-up so the lead is scored HOT/TRANSFERRED (lead_score.py), not manual.
    if lead.is_dnc:
        disposition = Disposition.DO_NOT_CONTACT
    elif booked:
        disposition = Disposition.BOOKED
    elif transferred:
        disposition = Disposition.TRANSFERRED
    else:
        disposition = Disposition.QUALIFIED_MANUAL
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
        "summary": _ai_summary(session, transcript),
    }
    # Record which prompt VERSION drove this call, for per-version A/B outcome reporting. Only when
    # set (don't null a version already stamped on the dial-time row).
    if getattr(session, "prompt_id", None):
        defaults["prompt_id"] = session.prompt_id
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
    lead.next_retry_at = None  # the call connected — cancel any pending no-answer retry
    lead.save(update_fields=["urgency_score", "status", "next_action", "disposition",
                             "next_retry_at", "updated_at"])
                             
    # AI Quality Scoring + deep lead extraction (Phase 5). The extraction task re-derives the
    # structured `collected` dict this path can't build inline and re-scores the lead from it.
    try:
        from crm.tasks_analysis import run_call_analysis
        run_call_analysis(call_log.id, extract=True)  # off-thread; never blocks call teardown
    except Exception:
        logger.exception("Failed to dispatch post-call analysis for %s", call_log.id)

    # Webhooks (Phase 6)
    if tenant is not None:
        try:
            from tenants.webhooks import fire_webhook
            fire_webhook(tenant, "call.completed", {
                "call_id": call_log.id,
                "lead_id": lead.id,
                "disposition": disposition,
                "summary": call_log.summary,
            })
        except Exception:
            logger.exception("Failed to fire webhook for call %s", call_log.id)
                             
    logger.info("Voice call saved for lead %s (booked=%s)", lead.id, booked)


def _summary(session) -> str:
    """First assistant line + last few turns as a quick recap (cheap, no extra LLM call)."""
    lines = [t for r, t in session.transcript if r == "assistant"]
    return (lines[0] if lines else "")[:500]


def _ai_summary(session, transcript: str) -> str:
    """A proper post-call summary note: what the caller wanted, key answers, outcome,
    and follow-ups — generated with the LLM. Falls back to the agent's own recap
    (send_notification) and then to the first assistant line. Never raises."""
    if not transcript or len(transcript) < 80:
        return getattr(session, "summary", "") or _summary(session)
    try:
        from openai import OpenAI

        from voice import tenancy

        key = tenancy.openai_key()
        if not key:
            raise RuntimeError("no key")
        resp = OpenAI(api_key=key).chat.completions.create(
            model=tenancy.openai_model(),
            temperature=0.2,
            messages=[
                {"role": "system", "content": (
                    "Summarize this phone call between an AI real-estate assistant and a lead "
                    "as a CRM note. 3-5 short sentences covering: (1) what the caller wanted, "
                    "(2) key details/answers collected, (3) the outcome (booked/rescheduled/"
                    "callback/no interest), (4) any follow-ups for the team. Plain text only."
                )},
                {"role": "user", "content": transcript[:12000]},
            ],
        )
        text = (resp.choices[0].message.content or "").strip()
        if text:
            return text[:2000]
    except Exception:
        logger.exception("AI call summary failed — falling back")
    return getattr(session, "summary", "") or _summary(session)
