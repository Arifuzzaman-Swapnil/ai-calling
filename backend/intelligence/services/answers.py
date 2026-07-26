"""
Answer recording (roadmap P4-13, P4-14).

`record_answer` is the single write path for `CallQuestionAnswer`, the same way
`facts.record_fact` is for `LeadFact`. It owns:

  * validating the spoken value against the question's configured type;
  * detecting "I don't know" / "I'd rather not say" as OUTCOMES rather than parse failures;
  * snapshotting what was actually asked, so later question edits cannot rewrite history;
  * logging failed attempts without polluting the accepted answer;
  * promoting a confirmed answer into a LeadFact, so the next call skips the question.

That last one is what closes the loop: an answer nobody turns into memory gets re-asked
forever, which is the exact failure P4-12 exists to prevent.
"""
import logging

from django.db import transaction
from django.utils import timezone

from intelligence.questions import (
    AnswerStatus,
    AnswerType,
    AnswerValidationAttempt,
    CallQuestionAnswer,
)
from intelligence.services import validation

logger = logging.getLogger(__name__)

#: Answer types that map onto a LeadFact category when promoted.
_FACT_CATEGORY = {
    AnswerType.CURRENCY: "budget",
    AnswerType.DATE: "timeline",
    AnswerType.DATETIME: "timeline",
    AnswerType.EMAIL: "identity",
    AnswerType.PHONE: "identity",
    AnswerType.ADDRESS: "identity",
}


class AnswerResult:
    """What `record_answer` did, in the shape the voice tool needs to phrase a reply."""

    __slots__ = ("ok", "answer", "status", "code", "message", "needs_readback", "attempt")

    def __init__(self, ok, *, answer=None, status="", code="", message="",
                 needs_readback=False, attempt=0):
        self.ok = ok
        self.answer = answer
        self.status = status
        self.code = code
        self.message = message
        self.needs_readback = needs_readback
        self.attempt = attempt


@transaction.atomic
def record_answer(*, question, call_log, lead, raw_answer: str = "",
                  status: str = "", evidence_text: str = "", confidence: float = 0.0,
                  explicitly_confirmed: bool = False, spoken_question: str = "",
                  transcript_turn_id: str = "", question_set=None, tenant=None,
                  actor=None) -> AnswerResult:
    """Record one answer. Idempotent per (call, question) — re-answering UPDATES."""
    tenant = tenant if tenant is not None else (getattr(call_log, "tenant", None)
                                                or getattr(lead, "tenant", None))
    raw = (raw_answer or "").strip()

    # An explicit status from the caller-side (skipped / not_asked) short-circuits: there is
    # no value to validate, and forcing one through the validator would reject it.
    if status in (AnswerStatus.NOT_ASKED, AnswerStatus.SKIPPED):
        answer = _upsert(question, call_log, lead, tenant, question_set,
                         raw="", normalised="", status=status,
                         evidence=evidence_text, confidence=confidence,
                         confirmed=False, spoken=spoken_question,
                         turn_id=transcript_turn_id, actor=actor)
        return AnswerResult(True, answer=answer, status=status)

    # "I don't know" and "I'd rather not say" are real outcomes, not failures. Recording them
    # accurately is what stops us asking again next call (P4-12).
    non_answer = validation.classify_non_answer(raw) if raw else ""
    if non_answer or status in (AnswerStatus.REFUSED, AnswerStatus.UNKNOWN):
        resolved = status if status in (AnswerStatus.REFUSED, AnswerStatus.UNKNOWN) else (
            AnswerStatus.REFUSED if non_answer == "refused" else AnswerStatus.UNKNOWN)
        answer = _upsert(question, call_log, lead, tenant, question_set,
                         raw=raw, normalised="", status=resolved,
                         evidence=evidence_text, confidence=confidence,
                         confirmed=True,  # they definitively told us this
                         spoken=spoken_question, turn_id=transcript_turn_id, actor=actor)
        message = ("Understood — I won't ask about that again."
                   if resolved == AnswerStatus.REFUSED
                   else "No problem at all.")
        return AnswerResult(True, answer=answer, status=resolved, message=message)

    if not raw:
        return AnswerResult(False, status=AnswerStatus.NOT_ASKED, code="empty",
                            message="I didn't catch that — could you say it once more?")

    result = validation.validate(question, raw, tenant=tenant)
    if not result.ok:
        attempt = _log_attempt(question, call_log, tenant, raw, result)
        return AnswerResult(False, status=AnswerStatus.PARTIAL, code=result.code,
                            message=result.message, attempt=attempt)

    # P4-14: a read-back type is not CONFIRMED until the caller has heard it back. Store the
    # value either way — losing it would be worse — but flag that a read-back is owed.
    needs_readback = result.needs_readback and not explicitly_confirmed
    resolved_status = (AnswerStatus.NEEDS_CONFIRMATION if needs_readback
                       else AnswerStatus.ANSWERED)

    answer = _upsert(question, call_log, lead, tenant, question_set,
                     raw=result.value, normalised=result.normalised,
                     status=resolved_status, evidence=evidence_text,
                     confidence=confidence, confirmed=explicitly_confirmed,
                     spoken=spoken_question, turn_id=transcript_turn_id, actor=actor)

    if explicitly_confirmed:
        conflicted = _promote_to_fact(answer, question, lead, call_log, tenant,
                                      evidence_text, confidence)
        if conflicted:
            # P4-13: the caller gave a value that disagrees with an already-confirmed fact,
            # and the fact service has opened a MemoryReviewItem rather than overwriting it.
            # The answer stays recorded — but it must not read as settled while that review
            # is open. This is the ONLY writer of CONFLICTS: without it the status is
            # unreachable and `conflict_rate`, the lead panel's conflict list, the per-call
            # completion counts and the analytics add_condition rule are all dead readers.
            resolved_status = AnswerStatus.CONFLICTS
            answer.answer_status = resolved_status
            answer.save(update_fields=["answer_status", "updated_at"])

    message = ("Let me just read that back to make sure I have it right."
               if needs_readback else "Got it.")
    return AnswerResult(True, answer=answer, status=resolved_status, message=message,
                        needs_readback=needs_readback)


def _upsert(question, call_log, lead, tenant, question_set, *, raw, normalised, status,
            evidence, confidence, confirmed, spoken, turn_id, actor) -> CallQuestionAnswer:
    """Create or update the single row for (call, question).

    The snapshot fields are written on CREATE only. Re-answering the same question later in
    the same call must not restamp them — the question version and the wording the caller
    heard are properties of the moment it was asked.
    """
    answer, created = CallQuestionAnswer.objects.get_or_create(
        call_log=call_log, question=question,
        defaults={
            "tenant": tenant, "lead": lead, "question_set": question_set,
            "question_version": question.version,
            "question_text_snapshot": question.question_text,
            "spoken_question": spoken or question.question_text,
            # P4-21 answer time. Stamped at FIRST touch — a re-answer keeps the original,
            # so a caller who corrects themselves doesn't reset the clock and make a slow
            # question look fast.
            "asked_at": timezone.now(),
        },
    )
    answer.raw_answer = raw
    answer.normalised_answer = normalised
    answer.answer_status = status
    answer.evidence_text = (evidence or "")[:5000]
    answer.confidence = max(0.0, min(1.0, float(confidence or 0.0)))
    answer.explicitly_confirmed = bool(confirmed)
    answer.transcript_turn_id = (turn_id or "")[:40]
    answer.answered_at = timezone.now()
    if actor is not None:
        answer.edited_by = actor
        answer.edited_at = timezone.now()
    if not created and spoken and not answer.spoken_question:
        answer.spoken_question = spoken
    answer.save()
    return answer


def _log_attempt(question, call_log, tenant, raw, result) -> int:
    """Record a rejected attempt and return how many there have now been (P4-14).

    The count is what the agent uses to decide whether to rephrase or move on: three failed
    attempts at one question means the wording or the TTS is the problem, not the caller.
    """
    try:
        AnswerValidationAttempt.objects.create(
            tenant=tenant, call_log=call_log, question=question,
            raw_value=raw[:2000], error_code=result.code,
            error_message=result.message[:300],
        )
        return AnswerValidationAttempt.objects.filter(
            call_log=call_log, question=question).count()
    except Exception:
        logger.exception("validation attempt log failed for question %s", question.pk)
        return 0


def _promote_to_fact(answer, question, lead, call_log, tenant, evidence, confidence) -> bool:
    """A confirmed answer becomes a LeadFact, so the next call skips the question.

    Returns True when the fact service escalated the write to a review item instead — i.e.
    the caller's answer disagrees with an already-confirmed fact (P4-05). The caller uses
    that to mark the answer CONFLICTS.

    Best-effort: an answer that fails to promote is still recorded, and the worst outcome is
    that the question gets asked again — bad, but not lossy.
    """
    from intelligence.services import facts
    from intelligence.services.selection import fact_key_for

    fact_key = fact_key_for(question)
    if not fact_key:
        return False
    try:
        _fact, outcome = facts.record_fact(
            lead=lead, tenant=tenant, fact_key=fact_key,
            value=answer.normalised_answer or answer.raw_answer,
            category=_FACT_CATEGORY.get(question.answer_type, "other"),
            source_call=call_log,
            evidence_text=evidence or answer.evidence_text or answer.raw_answer,
            confidence=max(float(confidence or 0.0), 0.9),
            explicitly_confirmed=True,
        )
        return outcome == "review"
    except facts.FactWriteError:
        logger.info("answer for %s not promoted to a fact (rejected by the fact service)",
                    question.internal_key)
    except Exception:
        logger.exception("fact promotion failed for question %s", question.pk)
    return False


def confirm_answer(*, answer, evidence_text: str = "", actor=None) -> CallQuestionAnswer:
    """Mark a NEEDS_CONFIRMATION answer confirmed after a read-back."""
    answer.answer_status = AnswerStatus.ANSWERED
    answer.explicitly_confirmed = True
    if evidence_text:
        answer.evidence_text = evidence_text[:5000]
    if actor is not None:
        answer.edited_by = actor
        answer.edited_at = timezone.now()
    answer.save(update_fields=["answer_status", "explicitly_confirmed", "evidence_text",
                               "edited_by", "edited_at", "updated_at"])
    _promote_to_fact(answer, answer.question, answer.lead, answer.call_log,
                     answer.tenant, evidence_text, answer.confidence)
    return answer


def latest_by_question(lead):
    """{question_id: CallQuestionAnswer} — the newest answer per question for a lead.

    Powers the lead dashboard's "latest answer" column (P4-15); the full chain per question
    is every row ordered by `answered_at`.
    """
    out: dict = {}
    for answer in (CallQuestionAnswer.objects.filter(lead=lead)
                   .select_related("question", "call_log")
                   .order_by("-answered_at", "-created_at", "-id")):
        out.setdefault(answer.question_id, answer)
    return out


def completion_for_call(call_log) -> dict:
    """Per-call completion counts + conflicts, for the call record (P4-16)."""
    rows = list(CallQuestionAnswer.objects.filter(call_log=call_log).select_related("question"))
    answered = [r for r in rows if r.is_complete]
    return {
        "total": len(rows),
        "answered": len(answered),
        "confirmed": sum(1 for r in rows if r.explicitly_confirmed),
        "needs_confirmation": sum(1 for r in rows
                                  if r.answer_status == AnswerStatus.NEEDS_CONFIRMATION),
        "refused": sum(1 for r in rows if r.answer_status == AnswerStatus.REFUSED),
        "skipped": sum(1 for r in rows if r.answer_status == AnswerStatus.SKIPPED),
        "conflicts": sum(1 for r in rows if r.answer_status == AnswerStatus.CONFLICTS),
    }


__all__ = ["AnswerResult", "record_answer", "confirm_answer", "latest_by_question",
           "completion_for_call"]
