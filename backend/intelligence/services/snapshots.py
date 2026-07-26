"""
First- and latest-interaction snapshots (roadmap P4-03, P4-04).

Two snapshots, opposite lifetimes, and the contrast is the point:

  LeadFirstInteraction  written ONCE at intake, sealed after first contact, never edited.
                        It answers "why did this relationship start?" — a question later
                        calls kept destroying when `booking.py` overwrote `lead.message`
                        with a booking summary.

  LeadLatestInteraction rewritten after every call, message and appointment change. It
                        answers "what does the rep need to know right now?" Safe to
                        overwrite because everything in it was already written immutably as
                        a LeadFact and a LeadMemoryEvent first.

`refresh_latest` is deliberately cheap and defensive: it runs on the post-call teardown path
and must never be the reason a call fails to save.
"""
import logging

from django.utils import timezone

from intelligence.models import (
    FactCategory,
    FactStatus,
    KnowledgeState,
    LeadFirstInteraction,
    LeadLatestInteraction,
)

logger = logging.getLogger(__name__)


# ─────────────────────── first interaction (P4-03) ───────────────────────

def capture_first_interaction(lead, *, tenant=None, extra: dict | None = None):
    """Freeze the original enquiry. Idempotent — the first call wins, forever.

    Called at intake. Also called lazily elsewhere so leads created before this feature (or
    through a path that predates it) still get a snapshot from whatever the Lead row can
    still tell us — imperfect, but far better than nothing, and it can only ever run once.
    """
    if lead is None or not lead.pk:
        return None
    existing = LeadFirstInteraction.objects.filter(lead=lead).first()
    if existing is not None:
        return existing

    tenant = tenant if tenant is not None else getattr(lead, "tenant", None)
    extra = extra or {}
    try:
        return LeadFirstInteraction.objects.create(
            tenant=tenant,
            lead=lead,
            original_source=lead.lead_source or "",
            original_message=lead.message or "",
            original_service_interest=lead.service_interest or "",
            original_source_page=lead.source_page or "",
            campaign=getattr(lead, "campaign", None),
            campaign_key=extra.get("campaign_key", "") or lead.utm_campaign or "",
            utm_source=lead.utm_source or "",
            utm_campaign=lead.utm_campaign or "",
            urgency=extra.get("urgency", "") or lead.urgency_score or "",
            location=extra.get("location", "") or lead.target_locations or "",
            budget_text=extra.get("budget_text", "") or _budget_text(lead),
            expectation=extra.get("expectation", ""),
            objection=extra.get("objection", ""),
            consent_snapshot={
                "voice": bool(lead.voice_consent),
                "sms": bool(lead.sms_consent),
                "email": bool(lead.email_consent),
                "captured_at": timezone.now().isoformat(),
            },
            occurred_at=lead.created_at or timezone.now(),
        )
    except Exception:
        # A duplicate here means a concurrent intake won the race — that's the correct
        # outcome (one snapshot), so return theirs rather than raising.
        logger.exception("first-interaction capture failed for lead %s", lead.pk)
        return LeadFirstInteraction.objects.filter(lead=lead).first()


def seal_first_interaction(lead, *, result: str = "", call=None):
    """Record how the first contact went, then freeze the row permanently. Idempotent."""
    snapshot = LeadFirstInteraction.objects.filter(lead=lead).first()
    if snapshot is None or snapshot.sealed_at is not None:
        return snapshot
    try:
        return snapshot.seal(result=result, call=call)
    except Exception:
        logger.exception("first-interaction seal failed for lead %s", getattr(lead, "pk", "?"))
        return snapshot


def _budget_text(lead) -> str:
    lo, hi = lead.budget_min, lead.budget_max
    if lo and hi:
        return f"{lo}-{hi}"
    return str(lo or hi or "")


# ─────────────────────── latest interaction (P4-04) ───────────────────────

def refresh_latest(lead, *, call=None, channel: str = "", tenant=None):
    """Recompute the lead's current-state snapshot from facts + calls + appointments.

    Never raises: it is called from `voice/postcall.save_call`, and a snapshot problem must
    not cost us the call record.
    """
    if lead is None or not lead.pk:
        return None
    tenant = tenant if tenant is not None else getattr(lead, "tenant", None)
    try:
        snapshot, _ = LeadLatestInteraction.objects.get_or_create(
            lead=lead, defaults={"tenant": tenant})

        latest_call = call or _latest_call(lead)
        snapshot.tenant = tenant
        snapshot.latest_call = latest_call
        snapshot.latest_outcome = (getattr(latest_call, "disposition", "")
                                   or lead.disposition or "")
        snapshot.latest_channel = channel or ("call" if latest_call is not None else "")
        snapshot.latest_at = (getattr(latest_call, "ended_at", None)
                              or getattr(latest_call, "created_at", None)
                              or timezone.now())
        snapshot.sentiment = getattr(latest_call, "sentiment", "") or snapshot.sentiment

        snapshot.confirmed_requirements = _confirmed_requirements(lead)
        snapshot.current_objection = _current_objection(lead)
        snapshot.contact_preference = _contact_preference(lead)
        snapshot.next_appointment = _next_appointment(lead)
        snapshot.promised_followup, snapshot.promised_followup_at = _promised_followup(lead)
        snapshot.unresolved_questions = _unresolved_questions(lead)

        # Next best action has TWO possible writers: post-call extraction (which has a
        # reason and a real confidence) and the rule-based scorer in crm.services.lead_score
        # (which has neither). The scorer is the FALLBACK, not the owner — otherwise every
        # refresh triggered by an appointment or message change would wipe the richer
        # recommendation the last call produced. So only fill the field when extraction has
        # not already claimed it. The proper Next Best Action engine is P7-06.
        extraction_owns_it = bool(snapshot.next_best_action
                                  and snapshot.next_best_action_confidence > 0)
        if not extraction_owns_it:
            snapshot.next_best_action = lead.next_action or ""
            snapshot.next_best_action_reason = (
                f"derived from disposition '{snapshot.latest_outcome or 'unknown'}'"
                if snapshot.next_best_action else "")
            snapshot.next_best_action_confidence = 0.0

        # P4-02 relationship-stage event. Emitted only on an ACTUAL transition — refresh runs
        # on every call, message and appointment change, so writing unconditionally would
        # bury the real stage changes under identical no-op rows.
        previous_stage = snapshot.relationship_stage
        snapshot.relationship_stage = lead.status or ""
        if previous_stage and previous_stage != snapshot.relationship_stage:
            _stage_event(lead, previous_stage, snapshot.relationship_stage, call=call)

        snapshot.save()
        return snapshot
    except Exception:
        logger.exception("latest-interaction refresh failed for lead %s", lead.pk)
        return None


def _stage_event(lead, previous: str, current: str, *, call=None) -> None:
    """Record a relationship-stage transition on the timeline (P4-02). Never raises."""
    try:
        from intelligence.models import LeadMemoryEvent, MemoryEventType

        LeadMemoryEvent.objects.create(
            tenant=getattr(lead, "tenant", None), lead=lead,
            event_type=MemoryEventType.STAGE_CHANGED, call=call,
            summary=f"Stage: {previous} → {current}"[:300],
            payload={"old": previous, "new": current},
        )
    except Exception:
        logger.exception("stage-change event failed for lead %s", getattr(lead, "pk", "?"))


def _latest_call(lead):
    return lead.calls.order_by("-created_at").first()


def _confirmed_requirements(lead) -> list:
    """The confirmed need/budget/location/timeline/financing facts, with citations.

    Confirmed-only by design: P4-04 says latest CONFIRMED information gets prompt priority,
    and a rep briefing that mixes guesses into "requirements" is worse than a short one.
    """
    from intelligence.services.facts import active_facts

    rows = active_facts(
        lead,
        categories=[FactCategory.NEED, FactCategory.BUDGET, FactCategory.LOCATION,
                    FactCategory.TIMELINE, FactCategory.FINANCING,
                    FactCategory.DECISION_MAKER],
        confirmed_only=True,
    )[:20]
    return [
        {
            "fact_key": f.fact_key,
            "label": f.fact_key.split(".")[-1].replace("_", " "),
            "value": f.fact_value or f.normalised_value,
            "confidence": round(f.confidence, 2),
            "call_id": f.source_call_id,
            "confirmed_at": f.last_confirmed_at.isoformat() if f.last_confirmed_at else None,
        }
        for f in rows
        if f.knowledge_state == KnowledgeState.KNOWN
    ]


def _current_objection(lead) -> str:
    from intelligence.services.facts import active_facts

    row = active_facts(lead, categories=[FactCategory.OBJECTION]).first()
    return ((row.fact_value or row.normalised_value)[:300] if row else "")


def _contact_preference(lead) -> str:
    from intelligence.models import LeadFact

    row = (LeadFact.objects.filter(lead=lead, status=FactStatus.ACTIVE,
                                   category=FactCategory.COMMUNICATION)
           .order_by("-explicitly_confirmed", "-last_confirmed_at").first())
    return ((row.fact_value or row.normalised_value)[:120] if row else "")


def _next_appointment(lead):
    return (lead.appointments.filter(status="booked", start_time__gte=timezone.now())
            .order_by("start_time").first())


def _promised_followup(lead):
    """What we committed to, and when. Commitment facts first (they carry evidence); the
    lead's own callback slot is the fallback."""
    from intelligence.services.facts import active_facts

    row = active_facts(lead, categories=[FactCategory.COMMITMENT]).first()
    if row is not None:
        return (row.fact_value or row.normalised_value)[:300], lead.callback_datetime
    if lead.callback_datetime:
        return "callback requested", lead.callback_datetime
    return "", None


def _unresolved_questions(lead) -> list:
    from intelligence.services.facts import active_facts

    return [
        {"question": (f.fact_value or f.normalised_value)[:300],
         "asked_on_call_id": f.source_call_id}
        for f in active_facts(lead, categories=[FactCategory.FOLLOW_UP])[:10]
    ]


__all__ = ["capture_first_interaction", "seal_first_interaction", "refresh_latest"]
