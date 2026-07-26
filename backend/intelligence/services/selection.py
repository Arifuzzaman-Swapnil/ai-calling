"""
Question selection and the per-call question plan (roadmap P4-11, P4-12).

Two entry points:

    build_plan(lead, ...)   → the plan snapshotted onto CallLog.script at dial time
    next_question(...)      → what to ask right now, mid-call

The rule that shapes this module is P4-12's "skip already confirmed information". A caller
who spelled their budget out last week and gets asked for it again learns that nobody is
listening, and that is more damaging than never asking. So a question is skipped when either
a CONFIRMED LeadFact or a CONFIRMED prior answer already covers it — and skipping is recorded
explicitly (`AnswerStatus.SKIPPED`) rather than the question just quietly not appearing, so
the call record can show *why* it wasn't asked (P4-16).

The impatience rule is the other half: `session.hesitation_count` already tracks callers
pushing back on booking nudges (`voice.tools.note_hesitation`, cap 2). Once it trips, optional
questions stop entirely and only required ones remain — P4-12's "stop optional questioning
when the lead is impatient or ready to book", and P4-20's "never trap a caller".
"""
import logging

from intelligence.questions import (
    AnswerStatus,
    AIQuestion,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import conditions

logger = logging.getLogger(__name__)

#: Hard ceiling on questions in one call plan. A 30-question set is a survey, not a sales
#: call, and the prompt cannot carry it without crowding out everything else.
MAX_PLANNED_QUESTIONS = 12

#: Fact keys a question's `internal_key` maps onto, so a confirmed fact can satisfy a
#: question without it ever being asked. Anything not listed falls back to matching a fact
#: key equal to the internal key.
FACT_KEY_FOR_QUESTION = {
    "budget": "budget.max",
    "budget_max": "budget.max",
    "budget_min": "budget.min",
    "timeline": "timeline",
    "location": "location.target",
    "target_location": "location.target",
    "property_type": "need.property_type",
    "service_interest": "need.service_interest",
    "financing": "financing",
    "email": "identity.email",
    "phone": "identity.phone",
    "address": "identity.address",
}


def fact_key_for(question) -> str:
    key = (question.internal_key or "").strip().lower()
    return FACT_KEY_FOR_QUESTION.get(key, key)


# ─────────────────────────── set resolution ───────────────────────────

def _agent_name_for(tenant) -> str:
    """The tenant's configured AI representative name, for set assignment (P4-11)."""
    try:
        from tenants.models import TenantConfig

        config = TenantConfig.objects.filter(tenant=tenant).only("agent_name").first()
        return (config.agent_name or "") if config else ""
    except Exception:
        logger.exception("agent-name lookup failed for tenant %s", getattr(tenant, "id", "?"))
        return ""


def active_set_for(lead, *, tenant=None, direction: str = "outbound", call_type: str = ""):
    """Pick the question set that should drive this call (P4-11 assignment).

    Most specific wins: campaign match, then service-interest match, then a generic active
    set. Returns None when the tenant has configured none, which is the normal state for a
    tenant that has not adopted questions — the call proceeds exactly as it does today.
    """
    tenant = tenant if tenant is not None else getattr(lead, "tenant", None)
    if tenant is None:
        return None

    candidates = list(
        QuestionSet.objects.for_tenant(tenant)
        .filter(is_active=True)
        .prefetch_related("items__question")
    )
    if not candidates:
        return None

    direction = (direction or "outbound").lower()
    campaign_id = getattr(lead, "campaign_id", None)
    service = (getattr(lead, "service_interest", "") or "").lower()
    agent = _agent_name_for(tenant).strip().lower()

    def usable(qs) -> bool:
        if qs.direction not in ("both", direction):
            return False
        if qs.call_type and call_type and qs.call_type != call_type:
            return False
        # A set bound to a DIFFERENT agent is not applicable to this call (P4-11).
        if qs.agent_name and agent and qs.agent_name.strip().lower() != agent:
            return False
        return True

    def score(qs) -> int:
        """Higher = more specific. A campaign-targeted set beats a service-targeted one,
        which beats a catch-all."""
        points = 0
        if qs.campaign_id and campaign_id and qs.campaign_id == campaign_id:
            points += 4
        elif qs.campaign_id:
            return -1  # targeted at a DIFFERENT campaign — not applicable
        if qs.service_interest and service and qs.service_interest.lower() == service:
            points += 2
        elif qs.service_interest:
            return -1  # targeted at a different service
        if qs.call_type and call_type and qs.call_type == call_type:
            points += 1
        if qs.agent_name and agent and qs.agent_name.strip().lower() == agent:
            points += 1
        return points

    scored = [(score(qs), qs) for qs in candidates if usable(qs)]
    scored = [(s, qs) for s, qs in scored if s >= 0]
    if not scored:
        return None
    scored.sort(key=lambda pair: (-pair[0], pair[1].id))
    return scored[0][1]


def _items_for(question_set) -> list[QuestionSetItem]:
    return [
        item for item in question_set.items.select_related("question").all()
        if item.question.is_active and not item.question.is_archived
    ]


# ─────────────────────────── known-answer detection ───────────────────────────

def stale_keys(lead) -> set:
    """Questions whose confirmed answer has aged past the question's `stale_after_days`.

    P4-10: "ask for confirmation when existing answers are stale". These are NOT skipped like
    a fresh known answer — they are re-asked as a confirmation, because a six-month-old budget
    is worse than no budget: it looks current and isn't.
    """
    from django.utils import timezone

    out: set = set()
    tenant = getattr(lead, "tenant", None)
    if tenant is None:
        return out

    ages = {q.internal_key: q.stale_after_days
            for q in AIQuestion.objects.filter(tenant=tenant, stale_after_days__gt=0)
            .only("internal_key", "stale_after_days")}
    if not ages:
        return out

    now = timezone.now()
    for answer in (CallQuestionAnswer.objects
                   .filter(lead=lead, explicitly_confirmed=True,
                           answer_status=AnswerStatus.ANSWERED)
                   .select_related("question")
                   .order_by("-answered_at", "-id")):
        key = answer.question.internal_key
        days = ages.get(key)
        if not days or key in out or not answer.answered_at:
            continue
        if (now - answer.answered_at).days >= days:
            out.add(key)
    return out


def known_answers(lead) -> dict:
    """{internal_key: normalised_value} for everything already CONFIRMED about this lead.

    Draws on both sources deliberately: a confirmed LeadFact (however it was captured) and a
    confirmed prior answer. Either means "we already know this" — requiring the answer to
    have come from a previous *question* would re-ask things the caller volunteered.
    """
    from intelligence.services.facts import fact_map

    out: dict = {}
    facts = fact_map(lead, confirmed_only=True)

    for answer in (CallQuestionAnswer.objects
                   .filter(lead=lead, explicitly_confirmed=True,
                           answer_status=AnswerStatus.ANSWERED)
                   .select_related("question")
                   .order_by("-answered_at", "-id")):
        key = answer.question.internal_key
        # First wins: the queryset is newest-first, so this keeps the most recent confirmation.
        out.setdefault(key, answer.normalised_answer or answer.raw_answer)

    for question in AIQuestion.objects.filter(
            tenant=getattr(lead, "tenant", None)).only("internal_key"):
        key = question.internal_key
        if key in out:
            continue
        fact = facts.get(fact_key_for(question))
        if fact is not None:
            out[key] = fact.normalised_value or fact.fact_value

    return out


def refused_keys(lead) -> set:
    """Questions this lead has explicitly refused. Asking again is the fastest way to sour a
    relationship, so refusal is permanent until a human clears it."""
    return set(
        CallQuestionAnswer.objects
        .filter(lead=lead, answer_status=AnswerStatus.REFUSED)
        .values_list("question__internal_key", flat=True)
    )


def build_context(lead, *, direction: str = "outbound", call_type: str = "",
                  appointment_type: str = "", stage: str = "", answers: dict | None = None) -> dict:
    """The context `conditions.evaluate` runs against."""
    return {
        "answers": dict(answers or {}),
        "lead": {
            "status": getattr(lead, "status", ""),
            "urgency_score": getattr(lead, "urgency_score", ""),
            "service_interest": getattr(lead, "service_interest", ""),
            "timeline": getattr(lead, "timeline", ""),
            "disposition": getattr(lead, "disposition", ""),
            "budget_min": getattr(lead, "budget_min", None),
            "budget_max": getattr(lead, "budget_max", None),
        },
        "call": {"direction": direction, "call_type": call_type},
        "campaign": getattr(getattr(lead, "campaign", None), "name", "") or "",
        "service": getattr(lead, "service_interest", "") or "",
        "appointment_type": appointment_type,
        "stage": stage,
    }


# ─────────────────────────── the plan ───────────────────────────

def build_plan(lead, *, tenant=None, direction: str = "outbound", call_type: str = "",
               question_set=None) -> dict:
    """The question plan for one call, snapshotted onto `CallLog.script` at dial time.

    Shape (merged into the existing script dict by voice.script):
        {"question_set_id", "question_set_name", "question_set_version",
         "to_ask":  [{question_id, key, text, required, answer_type, options}],
         "skipped": [{question_id, key, reason, known_value}],
         "required_count", "optional_count"}
    """
    question_set = question_set or active_set_for(
        lead, tenant=tenant, direction=direction, call_type=call_type)
    if question_set is None:
        return {}

    known = known_answers(lead)
    refused = refused_keys(lead)
    stale = stale_keys(lead)
    context = build_context(lead, direction=direction, call_type=call_type, answers=known)

    to_ask, skipped = [], []
    for item in _items_for(question_set):
        question = item.question
        decision, reason = _decide(question, item, known, refused, context, direction,
                                   stale=stale)
        if decision:
            to_ask.append({
                "question_id": question.id,
                "key": question.internal_key,
                "text": question.question_text,
                "required": item.is_required,
                "answer_type": question.answer_type,
                "options": question.answer_options or [],
                "version": question.version,
                # P4-12 "rephrase when the caller does not understand": the alternatives
                # travel WITH the plan, so the agent can be handed a genuinely different
                # sentence on a failed attempt rather than repeating itself louder.
                "variations": [str(v) for v in (question.spoken_variations or []) if str(v).strip()],
            })
        else:
            skipped.append({
                "question_id": question.id,
                "key": question.internal_key,
                "reason": reason,
                "known_value": known.get(question.internal_key, ""),
            })

    # Required questions first so a truncated plan never drops a required one.
    to_ask.sort(key=lambda q: not q["required"])
    if len(to_ask) > MAX_PLANNED_QUESTIONS:
        for dropped in to_ask[MAX_PLANNED_QUESTIONS:]:
            skipped.append({"question_id": dropped["question_id"], "key": dropped["key"],
                            "reason": "plan_limit", "known_value": ""})
        logger.info("question plan for lead %s truncated to %d (set %s)",
                    getattr(lead, "pk", "?"), MAX_PLANNED_QUESTIONS, question_set.id)
        to_ask = to_ask[:MAX_PLANNED_QUESTIONS]

    return {
        "question_set_id": question_set.id,
        "question_set_name": question_set.name,
        "question_set_version": question_set.version,
        "to_ask": to_ask,
        "skipped": skipped,
        "required_count": sum(1 for q in to_ask if q["required"]),
        "optional_count": sum(1 for q in to_ask if not q["required"]),
    }


def _decide(question, item, known: dict, refused: set, context: dict,
            direction: str, *, stale: set | None = None) -> tuple[bool, str]:
    """(ask?, reason-if-not). Reasons are stored and shown in the call record (P4-16)."""
    stale = stale or set()
    if direction == "inbound" and not question.ask_on_inbound:
        return False, "not_for_inbound"
    if direction == "outbound" and not question.ask_on_outbound:
        return False, "not_for_outbound"
    if question.internal_key in refused:
        return False, "previously_refused"
    # A STALE answer is re-asked even though we "know" it — checked before the known-answer
    # skip, or an aged value would silently win (P4-10).
    if question.internal_key in stale:
        return True, ""
    if str(known.get(question.internal_key) or "").strip():
        return False, "already_known"
    if not conditions.evaluate(question.condition_rules, context):
        return False, "condition_not_met"
    return True, ""


# ─────────────────────────── mid-call selection ───────────────────────────

def next_question(plan: dict, *, asked_keys, hesitation_count: int = 0,
                  ready_to_book: bool = False) -> dict | None:
    """The next question to ask, or None when questioning should stop.

    P4-12/P4-20: once the caller shows impatience, or is ready to book, ONLY required
    questions remain. Optional discovery is never worth costing a booking.
    """
    asked = set(asked_keys or ())
    remaining = [q for q in (plan or {}).get("to_ask", []) if q["key"] not in asked]
    if not remaining:
        return None

    impatient = hesitation_count >= 1 or ready_to_book
    if impatient:
        remaining = [q for q in remaining if q["required"]]
        if not remaining:
            return None
    return remaining[0]


def outstanding_required(plan: dict, *, asked_keys) -> list[dict]:
    """Required questions still unanswered — used by the closing check and P4-20's booking
    policy, and shown on the appointment prep brief."""
    asked = set(asked_keys or ())
    return [q for q in (plan or {}).get("to_ask", [])
            if q["required"] and q["key"] not in asked]


__all__ = ["MAX_PLANNED_QUESTIONS", "FACT_KEY_FOR_QUESTION", "fact_key_for",
           "active_set_for", "known_answers", "refused_keys", "build_context",
           "build_plan", "next_question", "outstanding_required"]
