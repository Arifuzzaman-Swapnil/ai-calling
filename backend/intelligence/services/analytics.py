"""
Question performance analytics (roadmap P4-21).

The objective is blunt: *"Measure whether each question helps qualification and booking or
creates friction."* Most question sets grow by accretion — someone adds a field, nobody ever
removes one, and three calls later the agent is running a survey. This is the evidence for
cutting one.

Two halves:

  `rollup_day(...)`  writes QuestionStatDaily rows from the raw answers of one day
  `report(...)`      reads them back as the per-question metric table

The recommendation engine at the bottom is deliberately advisory. P4-21 ends with *"Never
change production questions automatically without approval"*, so `recommendations()` returns
suggestions with the evidence behind them and nothing here mutates an AIQuestion.
"""
import logging
from datetime import timedelta

from django.db.models import Count, Max, Sum
from django.utils import timezone

from intelligence.models import (
    AIQuestion,
    AnswerStatus,
    AnswerValidationAttempt,
    CallQuestionAnswer,
    QuestionStatDaily,
)

logger = logging.getLogger(__name__)

#: Below this many asks, a rate is noise. Every recommendation is gated on it — telling
#: someone to delete a question because 1 of 2 callers refused it would be worse than silence.
MIN_SAMPLE = 20

#: Thresholds the recommendations fire on. Deliberately conservative: a false "remove this"
#: costs a tenant real qualification data.
HIGH_REFUSAL = 0.25
HIGH_CONFUSION = 0.30      # rejected attempts per ask
LOW_ANSWER_RATE = 0.50
BOOKING_DRAG = 0.15        # booking rate this much below the tenant average


# ─────────────────────────── rollup ───────────────────────────

def rollup_day(day=None, *, tenant=None) -> int:
    """Aggregate one day's answers into QuestionStatDaily. Idempotent — safe to re-run."""
    day = day or (timezone.now().date() - timedelta(days=1))
    start = timezone.make_aware(
        timezone.datetime.combine(day, timezone.datetime.min.time()))
    end = start + timedelta(days=1)

    answers = (CallQuestionAnswer.objects
               .filter(created_at__gte=start, created_at__lt=end)
               .select_related("question", "call_log"))
    if tenant is not None:
        answers = answers.filter(tenant=tenant)

    buckets: dict[tuple, dict] = {}
    for answer in answers:
        key = (answer.question_id, answer.question_version)
        row = buckets.setdefault(key, _empty_bucket(answer))
        row["selected"] += 1
        status = answer.answer_status

        if status != AnswerStatus.NOT_ASKED and status != AnswerStatus.SKIPPED:
            row["asked"] += 1
        if status == AnswerStatus.ANSWERED:
            row["answered"] += 1
        elif status == AnswerStatus.PARTIAL:
            row["partial"] += 1
        elif status == AnswerStatus.REFUSED:
            row["refused"] += 1
        elif status == AnswerStatus.UNKNOWN:
            row["unknown"] += 1
        elif status == AnswerStatus.SKIPPED:
            row["skipped"] += 1
        elif status == AnswerStatus.CONFLICTS:
            row["conflicts"] += 1
        if answer.explicitly_confirmed:
            row["confirmed"] += 1

        # P4-21 answer time. Only rows with both ends stamped contribute, so the average is
        # over real measurements rather than being dragged toward zero by unmeasured ones.
        seconds = answer.answer_seconds
        if seconds is not None:
            row["answer_seconds_total"] += seconds
            row["answer_seconds_count"] += 1

        order = _order_of(answer)
        if order:
            row["display_order"] = order

        call = answer.call_log
        if call is not None:
            if call.disposition == "booked_appointment":
                row["booked_after"] += 1
            # "Dropped" = the caller was asked this and the call never completed. A rough
            # proxy for the question costing us the conversation; only meaningful in
            # aggregate, which is why the recommendations gate on MIN_SAMPLE.
            elif call.status in ("failed", "error"):
                row["dropped_after"] += 1

    attempts = (AnswerValidationAttempt.objects
                .filter(created_at__gte=start, created_at__lt=end)
                .values("question_id")
                .annotate(n=Count("id")))
    attempt_counts = {a["question_id"]: a["n"] for a in attempts}

    written = 0
    for (question_id, version), row in buckets.items():
        row["failed_attempts"] = attempt_counts.get(question_id, 0)
        QuestionStatDaily.objects.update_or_create(
            question_id=question_id, question_version=version, day=day, defaults=row)
        written += 1
    return written


def _order_of(answer) -> int:
    """The question's position in the set this answer belonged to (P4-21 ordering).

    Read from the membership row rather than the question's global `display_order`, because
    the same question can sit third in one set and first in another — and "does asking it
    earlier help?" is a per-set question.
    """
    try:
        from intelligence.questions import QuestionSetItem

        if not answer.question_set_id:
            return 0
        item = QuestionSetItem.objects.filter(
            question_set_id=answer.question_set_id,
            question_id=answer.question_id).only("display_order").first()
        return item.display_order if item else 0
    except Exception:
        logger.exception("order lookup failed for answer %s", answer.pk)
        return 0


def _empty_bucket(answer) -> dict:
    return {
        "tenant": answer.tenant, "selected": 0, "asked": 0, "answered": 0, "partial": 0,
        "refused": 0, "unknown": 0, "skipped": 0, "confirmed": 0, "conflicts": 0,
        "failed_attempts": 0, "booked_after": 0, "dropped_after": 0,
        "answer_seconds_total": 0.0, "answer_seconds_count": 0, "display_order": 0,
    }


# ─────────────────────────── report ───────────────────────────

def report(tenant, *, days: int = 30, question_set=None, campaign=None) -> dict:
    """The per-question metric table (P4-21).

    Reads the rollup where it exists and falls back to live aggregation for TODAY, which the
    nightly rollup has not covered yet — without that, a tenant who just changed a question
    sees nothing until tomorrow, which is exactly when they want to look.
    """
    since = timezone.now().date() - timedelta(days=days)
    stats = (QuestionStatDaily.objects.for_tenant(tenant)
             .filter(day__gte=since)
             .values("question_id", "question_version")
             .annotate(
                 selected=_sum("selected"), asked=_sum("asked"), answered=_sum("answered"),
                 partial=_sum("partial"), refused=_sum("refused"), unknown=_sum("unknown"),
                 skipped=_sum("skipped"), confirmed=_sum("confirmed"),
                 conflicts=_sum("conflicts"), failed_attempts=_sum("failed_attempts"),
                 booked_after=_sum("booked_after"), dropped_after=_sum("dropped_after"),
                 answer_seconds_total=_sum("answer_seconds_total"),
                 answer_seconds_count=_sum("answer_seconds_count"),
                 display_order=Max("display_order"),
             ))
    aggregated = {(s["question_id"], s["question_version"]): s for s in stats}
    _merge_today(aggregated, tenant, question_set=question_set, campaign=campaign)

    questions = {
        q.id: q for q in AIQuestion.objects.for_tenant(tenant).filter(is_archived=False)
    }
    if question_set is not None:
        allowed = set(question_set.items.values_list("question_id", flat=True))
        questions = {k: v for k, v in questions.items() if k in allowed}

    rows = []
    for (question_id, version), stat in aggregated.items():
        question = questions.get(question_id)
        if question is None:
            continue
        rows.append(_row(question, version, stat))

    rows.sort(key=lambda r: (-r["asked"], r["title"]))
    return {
        "rows": rows,
        "totals": _totals(rows),
        "days": days,
        "min_sample": MIN_SAMPLE,
        "recommendations": recommendations(rows),
    }


def _sum(field):
    return Sum(field)


def _merge_today(aggregated: dict, tenant, *, question_set=None, campaign=None) -> None:
    """Fold today's un-rolled-up answers into the aggregate.

    Without this a tenant who changed a question this morning sees nothing until the nightly
    rollup — which is precisely when they want to look.
    """
    today = timezone.now().date()
    start = timezone.make_aware(
        timezone.datetime.combine(today, timezone.datetime.min.time()))
    answers = (CallQuestionAnswer.objects.for_tenant(tenant)
               .filter(created_at__gte=start)
               .select_related("call_log"))
    if question_set is not None:
        answers = answers.filter(question_set=question_set)
    if campaign is not None:
        answers = answers.filter(question__campaign=campaign)

    for answer in answers:
        key = (answer.question_id, answer.question_version)
        row = aggregated.setdefault(key, {
            "question_id": answer.question_id, "question_version": answer.question_version,
            "selected": 0, "asked": 0, "answered": 0, "partial": 0, "refused": 0,
            "unknown": 0, "skipped": 0, "confirmed": 0, "conflicts": 0,
            "failed_attempts": 0, "booked_after": 0, "dropped_after": 0,
        })
        for field in row:
            if row[field] is None:
                row[field] = 0
        row["selected"] += 1
        status = answer.answer_status
        if status not in (AnswerStatus.NOT_ASKED, AnswerStatus.SKIPPED):
            row["asked"] += 1
        for name, match in (("answered", AnswerStatus.ANSWERED),
                            ("partial", AnswerStatus.PARTIAL),
                            ("refused", AnswerStatus.REFUSED),
                            ("unknown", AnswerStatus.UNKNOWN),
                            ("skipped", AnswerStatus.SKIPPED),
                            ("conflicts", AnswerStatus.CONFLICTS)):
            if status == match:
                row[name] += 1
        if answer.explicitly_confirmed:
            row["confirmed"] += 1
        if answer.call_log and answer.call_log.disposition == "booked_appointment":
            row["booked_after"] += 1


def _row(question, version, stat: dict) -> dict:
    asked = stat.get("asked") or 0
    selected = stat.get("selected") or 0
    answered = stat.get("answered") or 0

    def rate(n, d):
        return round((n or 0) / d, 3) if d else None

    return {
        "question_id": question.id,
        "key": question.internal_key,
        "title": question.title,
        "version": version,
        "current_version": question.version,
        "is_required": question.is_required,
        "answer_type": question.answer_type,
        "selected": selected,
        "asked": asked,
        "answered": answered,
        "skipped": stat.get("skipped") or 0,
        "refused": stat.get("refused") or 0,
        "unknown": stat.get("unknown") or 0,
        "partial": stat.get("partial") or 0,
        "confirmed": stat.get("confirmed") or 0,
        "conflicts": stat.get("conflicts") or 0,
        "failed_attempts": stat.get("failed_attempts") or 0,
        "display_order": stat.get("display_order") or 0,
        "avg_answer_seconds": (
            round((stat.get("answer_seconds_total") or 0)
                  / (stat.get("answer_seconds_count") or 1), 1)
            if (stat.get("answer_seconds_count") or 0) else None),
        "answer_rate": rate(answered, asked),
        "refusal_rate": rate(stat.get("refused"), asked),
        "partial_rate": rate(stat.get("partial"), asked),
        "confirmation_rate": rate(stat.get("confirmed"), answered),
        "conflict_rate": rate(stat.get("conflicts"), asked),
        "confusion_rate": rate(stat.get("failed_attempts"), asked),
        "booking_rate": rate(stat.get("booked_after"), asked),
        "drop_rate": rate(stat.get("dropped_after"), asked),
        #: Below MIN_SAMPLE every rate above is noise. The UI greys these rows out rather
        #: than hiding them — "not enough data yet" is itself useful.
        "sufficient_sample": asked >= MIN_SAMPLE,
    }


def _totals(rows: list[dict]) -> dict:
    asked = sum(r["asked"] for r in rows)
    answered = sum(r["answered"] for r in rows)
    booked = sum(int((r["booking_rate"] or 0) * r["asked"]) for r in rows)
    return {
        "questions": len(rows),
        "asked": asked,
        "answered": answered,
        "answer_rate": round(answered / asked, 3) if asked else None,
        "booking_rate": round(booked / asked, 3) if asked else None,
    }


# ─────────────────────────── recommendations ───────────────────────────

def recommendations(rows: list[dict]) -> list[dict]:
    """Advisory suggestions with their evidence (P4-21).

    Returns suggestions only — nothing here changes a question. The roadmap's final
    requirement is that production questions never change without approval, so applying one
    is an explicit user action in the dashboard.
    """
    out = []
    scored = [r for r in rows if r["sufficient_sample"]]
    if not scored:
        return out

    booking_rates = [r["booking_rate"] for r in scored if r["booking_rate"] is not None]
    average_booking = (sum(booking_rates) / len(booking_rates)) if booking_rates else None

    for row in scored:
        if (row["refusal_rate"] or 0) >= HIGH_REFUSAL:
            out.append(_suggest(
                row, "make_optional",
                f"{int(row['refusal_rate'] * 100)}% of callers decline this.",
                "Consider making it optional, or asking it later once there is more trust."))

        if (row["confusion_rate"] or 0) >= HIGH_CONFUSION:
            out.append(_suggest(
                row, "reword",
                f"{row['failed_attempts']} answers were rejected across {row['asked']} asks.",
                "The wording or the expected format is tripping people up — try rephrasing "
                "it, or adding a spoken variation."))

        if (row["answer_rate"] or 1) < LOW_ANSWER_RATE:
            out.append(_suggest(
                row, "review",
                f"Only {int((row['answer_rate'] or 0) * 100)}% of asks produce an answer.",
                "Check whether this is answerable on a phone call at all."))

        if (average_booking is not None and row["booking_rate"] is not None
                and average_booking - row["booking_rate"] >= BOOKING_DRAG
                and not row["is_required"]):
            out.append(_suggest(
                row, "reorder_or_remove",
                f"Calls where this is asked book {int((average_booking - row['booking_rate']) * 100)}"
                f" points below average.",
                "Consider moving it later in the set, or dropping it — correlation, not "
                "proof, so check a few of these calls before acting."))

        if (row["conflict_rate"] or 0) > 0 and row["conflicts"] >= 3:
            out.append(_suggest(
                row, "add_condition",
                f"{row['conflicts']} answers conflicted with what was already on file.",
                "This is often a sign the question is being asked of people who already "
                "answered it — a condition could skip them."))
    return out


def _suggest(row: dict, kind: str, evidence: str, advice: str) -> dict:
    return {
        "question_id": row["question_id"],
        "key": row["key"],
        "title": row["title"],
        "kind": kind,
        "evidence": evidence,
        "advice": advice,
        "sample": row["asked"],
    }


__all__ = ["MIN_SAMPLE", "rollup_day", "report", "recommendations"]
