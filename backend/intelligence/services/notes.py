"""
Structured, provenance-aware call notes (roadmap P4-17).

The requirement that shapes this module: *"Separate confirmed facts, unconfirmed information,
AI interpretation and outstanding questions."*

The old note was one LLM-written paragraph in `CallLog.summary`. In prose, "their budget is
£700k" and "they seem motivated by the school catchment" are indistinguishable — one is a
number the caller spelled out and confirmed, the other is a model's read of someone's tone.
A rep acting on the second as if it were the first is how a meeting goes wrong.

So the note is BUILT, not written: assembled from records that already carry their own
provenance (`LeadFact.explicitly_confirmed`, `CallQuestionAnswer.answer_status`,
`extraction`'s per-item confidence), and only the human-readable prose is generated. Nothing
can drift between the sections and the underlying data, because the sections *are* the data.

Deterministic and LLM-free by default: `crm_note` falls back to assembled prose when no
OpenAI key is configured, so a tenant without one still gets a usable note.
"""
import logging

from django.utils import timezone

from intelligence.models import (
    AnswerStatus,
    CallNote,
    CallQuestionAnswer,
    FactCategory,
    FactSource,
    KnowledgeState,
    LeadFact,
    LeadFirstInteraction,
    LeadLatestInteraction,
)

logger = logging.getLogger(__name__)

#: Interpretation buckets from post-call extraction. These are the model's READ of the
#: caller, never their words, so they land in the interpretation section whatever their
#: confidence — a confident guess is still a guess (P4-17, Appendix A).
_INTERPRETATION_BUCKETS = ("motivations", "pain_points")


def build_note(call_log, *, tenant=None) -> CallNote:
    """Assemble (or rebuild) the structured note for one call. Idempotent."""
    lead = call_log.lead
    tenant = tenant or getattr(call_log, "tenant", None) or getattr(lead, "tenant", None)

    facts = _facts_for_call(call_log, lead)
    answers = list(
        CallQuestionAnswer.objects.filter(call_log=call_log).select_related("question")
    )
    extraction = call_log.collected_fields or {}
    latest = LeadLatestInteraction.objects.filter(lead=lead).first()
    first = LeadFirstInteraction.objects.filter(lead=lead).first()
    appointment = _appointment_for(call_log, lead)

    confirmed = _confirmed_section(facts, answers)
    unconfirmed = _unconfirmed_section(facts, answers)
    interpretation = _interpretation_section(extraction)
    outstanding = _outstanding_section(answers, extraction, latest)

    structured = {
        "purpose": _purpose(call_log, first),
        "outcome": call_log.disposition or call_log.status or "",
        "confirmed": confirmed,
        "unconfirmed": unconfirmed,
        "interpretation": interpretation,
        "outstanding": outstanding,
        "questions": _questions_section(answers),
        "corrections": _corrections_section(call_log, lead),
        "objections": _objections_section(facts, extraction),
        "preferences": _preferences_section(facts, extraction),
        "commitments": _commitments_section(facts, extraction),
        "appointment": _appointment_section(appointment),
        "next_action": _next_action_section(latest, extraction),
    }

    short = _short_summary(call_log, structured, appointment)
    prose = _crm_note(call_log, structured)

    note, _ = CallNote.objects.update_or_create(
        call_log=call_log,
        defaults={
            "tenant": tenant, "lead": lead,
            "short_summary": short[:400], "crm_note": prose,
            "structured": structured,
            "confirmed_count": len(confirmed),
            "unconfirmed_count": len(unconfirmed),
            "outstanding_count": len(outstanding),
            "generated_at": timezone.now(),
        },
    )
    return note


# ─────────────────────────── sections ───────────────────────────

def _facts_for_call(call_log, lead) -> list[LeadFact]:
    """Facts this call produced. Falls back to the lead's active facts for calls that predate
    fact capture, so an older call still gets a useful note rather than an empty one."""
    rows = list(LeadFact.objects.filter(source_call=call_log))
    if rows:
        return rows
    return list(LeadFact.objects.filter(lead=lead, status="active")[:20])


def _confirmed_section(facts, answers) -> list[dict]:
    """Things the caller said AND confirmed. Every entry carries its quote."""
    out = []
    for fact in facts:
        if not fact.explicitly_confirmed or fact.knowledge_state != KnowledgeState.KNOWN:
            continue
        out.append({
            "label": _label(fact.fact_key),
            "value": fact.fact_value or fact.normalised_value,
            "evidence": fact.evidence_text,
            "source_call_id": fact.source_call_id,
        })
    for answer in answers:
        if not answer.explicitly_confirmed or answer.answer_status != AnswerStatus.ANSWERED:
            continue
        out.append({
            "label": answer.question.title,
            "value": answer.raw_answer or answer.normalised_answer,
            "evidence": answer.evidence_text,
            "source_call_id": answer.call_log_id,
        })
    return out


def _unconfirmed_section(facts, answers) -> list[dict]:
    """Captured but never read back. The section a rep should verify before relying on it."""
    out = []
    for fact in facts:
        if fact.explicitly_confirmed or fact.source_type == FactSource.AI_INFERENCE:
            continue
        if fact.knowledge_state != KnowledgeState.KNOWN:
            continue
        out.append({
            "label": _label(fact.fact_key),
            "value": fact.fact_value or fact.normalised_value,
            "evidence": fact.evidence_text,
            "confidence": round(fact.confidence, 2),
        })
    for answer in answers:
        if answer.explicitly_confirmed:
            continue
        if answer.answer_status not in (AnswerStatus.ANSWERED,
                                        AnswerStatus.NEEDS_CONFIRMATION,
                                        AnswerStatus.PARTIAL):
            continue
        out.append({
            "label": answer.question.title,
            "value": answer.raw_answer or answer.normalised_answer,
            "evidence": answer.evidence_text,
            "confidence": round(answer.confidence, 2),
        })
    return out


def _interpretation_section(extraction: dict) -> list[dict]:
    """The model's read of the caller — motivations, pain points, AI-inferred facts.

    Explicitly labelled as interpretation so nobody repeats it back to the customer as
    something they said.
    """
    out = []
    for bucket in _INTERPRETATION_BUCKETS:
        for item in (extraction.get(bucket) or []):
            if not isinstance(item, dict):
                continue
            value = str(item.get("value") or "").strip()
            if value:
                out.append({
                    "claim": value,
                    "basis": str(item.get("evidence") or "")[:500],
                    "confidence": item.get("confidence"),
                    "kind": bucket[:-1] if bucket.endswith("s") else bucket,
                })
    summary = str(extraction.get("relationship_summary") or "").strip()
    if summary:
        out.append({"claim": summary, "basis": "post-call summary", "kind": "summary"})
    return out


def _outstanding_section(answers, extraction: dict, latest) -> list[dict]:
    """What the caller asked that we never answered, plus required questions left unasked."""
    out, seen = [], set()

    def add(question: str, call_id=None, why: str = ""):
        key = question.strip().lower()
        if question.strip() and key not in seen:
            seen.add(key)
            out.append({"question": question.strip(), "asked_on_call_id": call_id,
                        "reason": why})

    for item in (extraction.get("unanswered_questions") or []):
        if isinstance(item, dict):
            add(str(item.get("value") or ""), why="caller asked, unanswered")

    if latest is not None:
        for item in (latest.unresolved_questions or []):
            if isinstance(item, dict):
                add(str(item.get("question") or ""), item.get("asked_on_call_id"),
                    "carried over")

    for answer in answers:
        if answer.question.is_required and not answer.is_complete:
            add(answer.question.question_text, answer.call_log_id,
                "required question not completed")
    return out


def _questions_section(answers) -> list[dict]:
    return [
        {
            "question": a.question_text_snapshot or a.question.question_text,
            "spoken": a.spoken_question,
            "answer": a.raw_answer or a.normalised_answer,
            "status": a.answer_status,
            "confirmed": a.explicitly_confirmed,
            "required": a.question.is_required,
            "evidence": a.evidence_text,
        }
        for a in answers
    ]


def _corrections_section(call_log, lead) -> list[dict]:
    """Values the caller corrected on this call — the thing most likely to be stale in
    anyone else's copy of the record."""
    from intelligence.models import LeadMemoryEvent, MemoryEventType

    return [
        {
            "label": _label(str((e.payload or {}).get("fact_key", "")) or e.summary),
            "old": (e.payload or {}).get("old"),
            "new": (e.payload or {}).get("new"),
            "evidence": (e.payload or {}).get("evidence", ""),
        }
        for e in LeadMemoryEvent.objects.filter(
            lead=lead, call=call_log, event_type=MemoryEventType.FACT_CORRECTED)[:10]
    ]


def _objections_section(facts, extraction: dict) -> list[dict]:
    out = [
        {"detail": f.fact_value or f.normalised_value, "evidence": f.evidence_text,
         "confirmed": f.explicitly_confirmed}
        for f in facts if f.category == FactCategory.OBJECTION
    ]
    for item in (extraction.get("objections") or []):
        if isinstance(item, dict) and str(item.get("value") or "").strip():
            out.append({"detail": item["value"], "evidence": item.get("evidence", ""),
                        "confirmed": False})
    return _dedupe(out, "detail")


def _preferences_section(facts, extraction: dict) -> list[dict]:
    out = [
        {"detail": f.fact_value or f.normalised_value, "evidence": f.evidence_text,
         "confirmed": f.explicitly_confirmed}
        for f in facts if f.category == FactCategory.PREFERENCE
    ]
    for item in (extraction.get("preferences") or []):
        if isinstance(item, dict) and str(item.get("value") or "").strip():
            out.append({"detail": item["value"], "evidence": item.get("evidence", ""),
                        "confirmed": False})
    return _dedupe(out, "detail")


def _commitments_section(facts, extraction: dict) -> dict:
    """Lead vs business commitments, kept apart. Getting the direction wrong is how a
    follow-up gets chased from the wrong end."""
    lead_side, business_side = [], []
    for fact in facts:
        if fact.category != FactCategory.COMMITMENT:
            continue
        target = business_side if ".business_" in fact.fact_key else lead_side
        target.append({"detail": fact.fact_value or fact.normalised_value,
                       "evidence": fact.evidence_text})
    for bucket, target in (("lead_commitments", lead_side),
                           ("business_commitments", business_side)):
        for item in (extraction.get(bucket) or []):
            if isinstance(item, dict) and str(item.get("value") or "").strip():
                target.append({"detail": item["value"], "evidence": item.get("evidence", "")})
    return {"lead": _dedupe(lead_side, "detail"),
            "business": _dedupe(business_side, "detail")}


def _appointment_for(call_log, lead):
    booked = getattr(call_log, "appointments_booked", None)
    if booked is not None:
        appointment = booked.order_by("-created_at").first()
        if appointment is not None:
            return appointment
    return (lead.appointments.filter(status="booked", start_time__gte=timezone.now())
            .order_by("start_time").first())


def _appointment_section(appointment) -> dict | None:
    if appointment is None:
        return None
    return {
        "id": appointment.id,
        "event_type": appointment.get_event_type_display(),
        "start_time": appointment.start_time.isoformat() if appointment.start_time else None,
        "timezone": appointment.timezone,
        "status": appointment.status,
    }


def _next_action_section(latest, extraction: dict) -> dict:
    nba = extraction.get("next_best_action") or {}
    if latest is not None and latest.next_best_action:
        return {"action": latest.next_best_action, "reason": latest.next_best_action_reason,
                "confidence": latest.next_best_action_confidence}
    if isinstance(nba, dict) and nba.get("action"):
        return {"action": nba.get("action"), "reason": nba.get("reason", ""),
                "confidence": nba.get("confidence", 0.0)}
    return {}


def _purpose(call_log, first) -> str:
    direction = (call_log.direction or "").lower()
    if direction == "inbound":
        return "The caller contacted us."
    if first is not None and first.original_message:
        return f"Follow-up on their enquiry: {first.original_message[:200]}"
    return f"Outbound {call_log.call_type or 'qualification'} call."


# ─────────────────────────── rendering ───────────────────────────

def _short_summary(call_log, structured: dict, appointment) -> str:
    """One line for a dashboard row. Leads with the outcome, because that is what a list is
    scanned for."""
    bits = []
    if appointment is not None and appointment.status == "booked":
        when = (appointment.start_time.strftime("%a %d %b, %H:%M")
                if appointment.start_time else "a time")
        bits.append(f"Booked {appointment.get_event_type_display()} for {when}")
    elif call_log.disposition:
        bits.append(call_log.get_disposition_display())

    confirmed = structured.get("confirmed") or []
    if confirmed:
        bits.append(f"{len(confirmed)} detail{'s' if len(confirmed) != 1 else ''} confirmed")
    outstanding = structured.get("outstanding") or []
    if outstanding:
        bits.append(f"{len(outstanding)} open item{'s' if len(outstanding) != 1 else ''}")
    return " · ".join(bits) or "Call completed."


def _crm_note(call_log, structured: dict) -> str:
    """Human-readable prose a rep can paste into any CRM.

    Assembled from the structured sections rather than written by a model: the note must not
    be able to claim something the structured data does not support, and an LLM writing free
    prose over the same inputs can. `CallLog.summary` remains the model's own narrative.
    """
    lines: list[str] = []
    if structured.get("purpose"):
        lines.append(structured["purpose"])

    outcome = structured.get("outcome")
    appointment = structured.get("appointment")
    if appointment:
        lines.append(f"Outcome: booked {appointment['event_type']} "
                     f"({appointment.get('start_time') or 'time TBC'}).")
    elif outcome:
        lines.append(f"Outcome: {outcome.replace('_', ' ')}.")

    if structured.get("confirmed"):
        lines.append("Confirmed with the caller:")
        lines += [f"  - {c['label']}: {c['value']}" for c in structured["confirmed"][:10]]

    if structured.get("unconfirmed"):
        lines.append("Mentioned but NOT confirmed (verify before relying on it):")
        lines += [f"  - {u['label']}: {u['value']}" for u in structured["unconfirmed"][:10]]

    corrections = structured.get("corrections") or []
    if corrections:
        lines.append("Corrected on this call:")
        lines += [f"  - {c['label']}: {c.get('old')} → {c.get('new')}" for c in corrections[:5]]

    objections = structured.get("objections") or []
    if objections:
        lines.append("Concerns raised:")
        lines += [f"  - {o['detail']}" for o in objections[:5]]

    commitments = structured.get("commitments") or {}
    if commitments.get("business"):
        lines.append("WE promised:")
        lines += [f"  - {c['detail']}" for c in commitments["business"][:5]]
    if commitments.get("lead"):
        lines.append("They said they would:")
        lines += [f"  - {c['detail']}" for c in commitments["lead"][:5]]

    if structured.get("outstanding"):
        lines.append("Still open:")
        lines += [f"  - {o['question']}" for o in structured["outstanding"][:5]]

    interpretation = structured.get("interpretation") or []
    if interpretation:
        lines.append("AI interpretation (not stated by the caller):")
        lines += [f"  - {i['claim']}" for i in interpretation[:4]]

    action = structured.get("next_action") or {}
    if action.get("action"):
        lines.append(f"Next: {action['action']}.")
    return "\n".join(lines)


# ─────────────────────────── helpers ───────────────────────────

def _label(fact_key: str) -> str:
    from intelligence.services.retrieval import _fact_label

    return _fact_label(fact_key) if fact_key else "detail"


def _dedupe(rows: list[dict], key: str) -> list[dict]:
    seen, out = set(), []
    for row in rows:
        value = str(row.get(key) or "").strip().lower()
        if value and value not in seen:
            seen.add(value)
            out.append(row)
    return out


__all__ = ["build_note"]
