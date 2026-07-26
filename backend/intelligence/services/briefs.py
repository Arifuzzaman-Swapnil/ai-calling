"""
Appointment enrichment and the representative's preparation brief (P4-18, P4-19).

Two jobs:

  `enrich_appointment`  attach the call's collected intelligence to the booking
  `build_brief`         assemble the briefing the human rep reads before the meeting

P4-19's objective is precise: *"without requiring them to replay the call."* So the brief is
not a summary — it is everything a rep would otherwise have to reconstruct, in the order they
need it: who is this, why did they come to us, what did we agree, what do they object to, and
what is still missing.

The hard boundary this module enforces is P4-18's last requirement: **no internal AI scores or
private staff notes in anything customer-facing.** `Appointment.notes` is customer-visible —
it reaches the confirmation SMS/email and the Google Calendar description — so the internal
payload goes in `Appointment.collected` and the brief, and never into `notes`. A regression
test locks that.
"""
import logging

from django.utils import timezone

from intelligence.models import (
    AnswerStatus,
    AppointmentBrief,
    CallNote,
    CallQuestionAnswer,
    FactCategory,
    KnowledgeState,
    LeadFirstInteraction,
    LeadLatestInteraction,
)

logger = logging.getLogger(__name__)


# ─────────────────────────── P4-18: enrich the booking ───────────────────────────

def enrich_appointment(appointment, *, call_log=None, question_set=None) -> dict:
    """Attach the call's structured intelligence to the appointment. Never raises.

    Returns the `collected` payload. Deliberately does NOT touch `appointment.notes`.
    """
    lead = appointment.lead
    tenant = getattr(appointment, "tenant", None) or getattr(lead, "tenant", None)
    try:
        from intelligence.services.facts import active_facts

        facts = list(active_facts(lead))
        answers = list(
            CallQuestionAnswer.objects.filter(lead=lead)
            .select_related("question").order_by("-answered_at")[:40]
        )
        latest = LeadLatestInteraction.objects.filter(lead=lead).first()

        collected = {
            "service_interest": lead.service_interest or "",
            "purpose": _purpose(lead, appointment),
            "requirements": _requirements(facts),
            "budget": _first_value(facts, ("budget.max", "budget.min", "budget")),
            "location": _first_value(facts, ("location.target",)) or lead.target_locations,
            "timeline": _first_value(facts, ("timeline",)) or lead.timeline,
            "objections": [
                {"detail": f.fact_value or f.normalised_value, "evidence": f.evidence_text}
                for f in facts if f.category == FactCategory.OBJECTION
            ],
            "requests": [
                {"detail": f.fact_value or f.normalised_value}
                for f in facts if f.category == FactCategory.FOLLOW_UP
            ],
            "open_questions": list((latest.unresolved_questions or []) if latest else []),
            "answers": [
                {"question": a.question.title, "answer": a.raw_answer or a.normalised_answer,
                 "status": a.answer_status, "confirmed": a.explicitly_confirmed}
                for a in answers if a.answer_status != AnswerStatus.NOT_ASKED
            ],
        }

        appointment.collected = collected
        fields = ["collected"]
        if call_log is not None and appointment.source_call_id is None:
            appointment.source_call = call_log
            fields.append("source_call")
        if question_set is not None and appointment.question_set_id is None:
            appointment.question_set = question_set
            fields.append("question_set")
        if tenant is not None and appointment.tenant_id is None:
            appointment.tenant = tenant
            fields.append("tenant")
        appointment.save(update_fields=fields)
        return collected
    except Exception:
        logger.exception("appointment enrichment failed for appointment %s", appointment.pk)
        return {}


def _purpose(lead, appointment) -> str:
    label = (appointment.get_event_type_display() if appointment.event_type
             else "consultation")
    interest = lead.get_service_interest_display() if lead.service_interest else ""
    return f"{label}{f' — {interest}' if interest else ''}"


def _requirements(facts) -> list[dict]:
    """CONFIRMED needs only. A "requirement" a rep prepares against has to be something the
    caller actually stated and agreed, not an inference."""
    wanted = {FactCategory.NEED, FactCategory.LOCATION, FactCategory.BUDGET,
              FactCategory.TIMELINE, FactCategory.FINANCING, FactCategory.DECISION_MAKER}
    return [
        {"label": _label(f.fact_key), "value": f.fact_value or f.normalised_value,
         "evidence": f.evidence_text, "call_id": f.source_call_id}
        for f in facts
        if f.category in wanted
        and f.explicitly_confirmed
        and f.knowledge_state == KnowledgeState.KNOWN
    ]


def _first_value(facts, keys) -> str:
    by_key = {f.fact_key: f for f in facts}
    for key in keys:
        fact = by_key.get(key)
        if fact is not None:
            return fact.fact_value or fact.normalised_value
    return ""


# ─────────────────────────── P4-19: the brief ───────────────────────────

def build_brief(appointment, *, actor=None) -> AppointmentBrief:
    """Assemble (or refresh) the rep's preparation brief. Idempotent; bumps `version`."""
    lead = appointment.lead
    tenant = getattr(appointment, "tenant", None) or getattr(lead, "tenant", None)

    from intelligence.services.facts import active_facts

    facts = list(active_facts(lead))
    first = LeadFirstInteraction.objects.filter(lead=lead).first()
    latest = LeadLatestInteraction.objects.filter(lead=lead).first()
    source_call = appointment.source_call or _latest_call(lead)
    answers = list(
        CallQuestionAnswer.objects.filter(lead=lead)
        .select_related("question", "call_log").order_by("-answered_at")[:40]
    )
    note = CallNote.objects.filter(call_log=source_call).first() if source_call else None
    missing = missing_required(lead)

    content = {
        "identity": {
            "name": lead.full_name or "(no name on file)",
            "phone": lead.phone,
            "email": lead.email,
            "timezone": lead.timezone,
        },
        "appointment": {
            "id": appointment.id,
            "event_type": appointment.get_event_type_display(),
            "start_time": appointment.start_time.isoformat() if appointment.start_time else None,
            "timezone": appointment.timezone,
            "meet_link": appointment.meet_link,
        },
        "original_enquiry": (first.original_message if first else lead.message) or "",
        "first_interaction": _first_block(first, lead),
        "latest_interaction": _latest_block(latest),
        "questions": [
            {"question": a.question_text_snapshot or a.question.question_text,
             "answer": a.raw_answer or a.normalised_answer,
             "status": a.answer_status, "confirmed": a.explicitly_confirmed,
             "evidence": a.evidence_text, "call_id": a.call_log_id}
            for a in answers if a.answer_status != AnswerStatus.NOT_ASKED
        ],
        "confirmed_requirements": _requirements(facts),
        "objections": [
            {"detail": f.fact_value or f.normalised_value, "evidence": f.evidence_text}
            for f in facts if f.category == FactCategory.OBJECTION
        ],
        # Interpretation is passed through from the call note, still LABELLED as
        # interpretation — a rep may find "seems motivated by schools" useful, but must not
        # mistake it for something the caller said.
        "motivation": [i for i in ((note.structured.get("interpretation") if note else []) or [])
                       if i.get("kind") in ("motivation", "pain_point")],
        "budget": _first_value(facts, ("budget.max", "budget.min", "budget")),
        "timeline": _first_value(facts, ("timeline",)) or lead.timeline,
        "communication_preference": (latest.contact_preference if latest else ""),
        "commitments": (note.structured.get("commitments") if note else {}) or {},
        "open_questions": list((latest.unresolved_questions or []) if latest else []),
        "missing_required": missing,
        "recommended_next_step": _next_step(latest, missing),
        "links": {
            "call_id": source_call.id if source_call else None,
            "transcript_available": bool(source_call and source_call.transcript),
            "recording_available": bool(
                source_call and source_call.recording_status in ("stored", "verified", "ready")),
        },
    }

    existing = AppointmentBrief.objects.filter(appointment=appointment).first()
    brief, _ = AppointmentBrief.objects.update_or_create(
        appointment=appointment,
        defaults={
            "tenant": tenant, "lead": lead, "source_call": source_call,
            "question_set": appointment.question_set,
            "content": content, "missing_required": missing,
            "version": (existing.version + 1) if existing else 1,
            "generated_at": timezone.now(), "generated_by": actor,
        },
    )
    return brief


def _first_block(first, lead) -> dict:
    if first is None:
        return {"source": lead.lead_source or "", "message": lead.message or ""}
    return {
        "source": first.original_source,
        "message": first.original_message,
        "service_interest": first.original_service_interest,
        "campaign": (first.campaign.name if first.campaign_id else first.campaign_key),
        "occurred_at": first.occurred_at.isoformat() if first.occurred_at else None,
        "first_contact_result": first.first_contact_result,
    }


def _latest_block(latest) -> dict:
    if latest is None:
        return {}
    return {
        "outcome": latest.latest_outcome,
        "channel": latest.latest_channel,
        "at": latest.latest_at.isoformat() if latest.latest_at else None,
        "current_objection": latest.current_objection,
        "sentiment": latest.sentiment,
        "promised_followup": latest.promised_followup,
        "next_best_action": latest.next_best_action,
    }


def _next_step(latest, missing) -> str:
    """What the rep should actually do. Collecting missing required answers outranks the
    generic next action — it is the thing the AI could not finish."""
    if missing:
        labels = ", ".join(m["title"] for m in missing[:3])
        return f"Collect the missing required details at the start of the meeting: {labels}."
    if latest is not None and latest.next_best_action:
        return latest.next_best_action
    return "Confirm their requirements and agree the next step."


def _latest_call(lead):
    return lead.calls.order_by("-created_at").first()


def _label(fact_key: str) -> str:
    from intelligence.services.retrieval import _fact_label

    return _fact_label(fact_key) if fact_key else "detail"


# ─────────────────────────── P4-20 support ───────────────────────────

def missing_required(lead) -> list[dict]:
    """Required questions with no completed answer for this lead.

    Shared by the booking policy (P4-20) and the brief (P4-19) so the two can never disagree
    about what is outstanding.
    """
    from intelligence.models import AIQuestion

    tenant = getattr(lead, "tenant", None)
    if tenant is None:
        return []

    answered = set(
        CallQuestionAnswer.objects
        .filter(lead=lead, answer_status__in=list(AnswerStatus.complete()))
        .values_list("question__internal_key", flat=True)
    )
    try:
        from intelligence.services.selection import known_answers

        answered |= {k for k, v in known_answers(lead).items() if str(v).strip()}
    except Exception:
        logger.exception("known-answer lookup failed for lead %s", lead.pk)

    return [
        {"id": q.id, "key": q.internal_key, "title": q.title, "text": q.question_text}
        for q in AIQuestion.objects.filter(tenant=tenant, is_required=True,
                                           is_active=True, is_archived=False)
        if q.internal_key not in answered
    ]


# ─────────────────────── P4-18 propagation ───────────────────────

def notify_rep(appointment, brief=None) -> bool:
    """Email the tenant's representative that a booking landed, with the brief essentials.

    Sent to the TENANT OWNER, not the lead — this is the one message in the booking flow
    that legitimately carries internal detail (missing required answers, objections), because
    its only recipient is the business.

    There is no assigned-rep concept in the data model yet, so the owner is the correct
    single recipient; when per-appointment assignment lands this is the one place to change.
    Best-effort: a failed notification must never affect the booking.
    """
    try:
        from django.core.mail import EmailMessage

        tenant = getattr(appointment, "tenant", None)
        owner = getattr(tenant, "owner", None)
        to = getattr(owner, "email", "") or ""
        if not to:
            logger.info("rep notification skipped for appointment %s: no owner email",
                        appointment.pk)
            return False

        brief = brief or AppointmentBrief.objects.filter(appointment=appointment).first()
        lead = appointment.lead
        when = (appointment.start_time.strftime("%a %d %b, %H:%M")
                if appointment.start_time else "time TBC")

        lines = [
            f"{lead.full_name or lead.phone} booked a {appointment.get_event_type_display()}.",
            f"When: {when} ({appointment.timezone or 'business time'})",
            f"Contact: {lead.phone}{f' · {lead.email}' if lead.email else ''}",
            "",
        ]
        collected = appointment.collected or {}
        if collected.get("budget"):
            lines.append(f"Budget: {collected['budget']}")
        if collected.get("timeline"):
            lines.append(f"Timeline: {collected['timeline']}")
        for objection in (collected.get("objections") or [])[:3]:
            lines.append(f"Concern raised: {objection.get('detail')}")

        missing = (brief.missing_required if brief else []) or []
        if missing:
            lines += ["", "You'll need to collect these yourself — the AI didn't get them:"]
            lines += [f"  - {m['title']}" for m in missing]

        if brief is not None:
            lines += ["", f"Full brief: appointment #{appointment.pk} in the dashboard."]

        EmailMessage(
            subject=f"New booking: {lead.full_name or lead.phone} — {when}",
            body="\n".join(lines),
            to=[to],
        ).send(fail_silently=True)
        return True
    except Exception:
        logger.exception("rep notification failed for appointment %s",
                         getattr(appointment, "pk", "?"))
        return False


def fire_booked_webhook(appointment, brief=None) -> None:
    """Fire `appointment.booked` to the tenant's registered endpoints (P4-18).

    Carries the internal `collected` payload: webhook targets are the TENANT'S own systems
    (their CRM), so this is the integration path for everything the Calendar description
    deliberately withholds. Best-effort, and already delivered off-thread by `fire_webhook`.
    """
    try:
        from tenants.webhooks import fire_webhook

        brief = brief or AppointmentBrief.objects.filter(appointment=appointment).first()
        lead = appointment.lead
        fire_webhook(getattr(appointment, "tenant", None), "appointment.booked", {
            "appointment_id": appointment.pk,
            "lead_id": lead.pk,
            "lead_name": lead.full_name or "",
            "lead_phone": lead.phone,
            "event_type": appointment.event_type,
            "start_time": (appointment.start_time.isoformat()
                           if appointment.start_time else None),
            "timezone": appointment.timezone,
            "source_call_id": appointment.source_call_id,
            "question_set_id": appointment.question_set_id,
            "collected": appointment.collected or {},
            "missing_required": (brief.missing_required if brief else []) or [],
            "brief_version": brief.version if brief else None,
        })
    except Exception:
        logger.exception("appointment.booked webhook failed for appointment %s",
                         getattr(appointment, "pk", "?"))


__all__ = ["enrich_appointment", "build_brief", "missing_required",
           "notify_rep", "fire_booked_webhook"]
