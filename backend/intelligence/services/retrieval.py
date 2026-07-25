"""
Objective-aware lead-memory retrieval (roadmap P4-06).

The agent's prompt is a scarce resource: every character spent on stale history is a
character not spent on the current objective, and a long prompt measurably degrades
instruction-following. So this module does NOT dump a lead's memory into the prompt. It
answers a narrower question — *what does the agent need to know to make THIS call go well?*
— and returns a bounded, prioritised, cited block.

Priority order is fixed by P4-06 and encoded in `_COLLECTORS`:

    1. open commitments        — we promised something; breaking it is the worst outcome
    2. latest confirmed facts  — what we know for certain, most recently confirmed first
    3. upcoming appointment    — the caller may be ringing about exactly this
    4. latest interaction      — where the relationship stood at the last contact
    5. first interaction       — why the relationship started at all
    6. relevant objections     — what they pushed back on before

Everything is emitted with a CITATION (`[call 41]`, `[form]`) so a factual claim in the
transcript can be traced to the record that justified it — which is what makes the Phase 6
grounded hallucination check possible later.

Scoping: every read goes through the lead, and the lead carries the tenant. There is no
cross-lead or cross-tenant query in this module, and `memory_for_call` refuses a lead whose
tenant does not match an explicitly supplied one.
"""
import logging

from django.utils import timezone

from intelligence.models import (
    FactCategory,
    KnowledgeState,
    LeadFirstInteraction,
    LeadLatestInteraction,
)

logger = logging.getLogger(__name__)

#: Total budget for the rendered memory block. Sized against the existing prompt: the
#: bundled system prompt is ~19 KB and the KB facts block is capped at 3200, so ~1800 keeps
#: memory a clearly-secondary section rather than something that crowds out the call plan.
MAX_BLOCK_CHARS = 1800
#: Per-line cap — matches the 400 used by the `_history_context` block this replaces.
MAX_LINE_CHARS = 400
#: Never emit more than this many lines even if they fit; a wall of bullets reads as noise.
MAX_LINES = 14


class MemoryItem:
    """One retrieved line plus the record that justifies it."""

    __slots__ = ("text", "citation", "priority", "confirmed")

    def __init__(self, text: str, *, citation: str = "", priority: int = 99,
                 confirmed: bool = False):
        self.text = (text or "").strip()[:MAX_LINE_CHARS]
        self.citation = citation
        self.priority = priority
        self.confirmed = confirmed

    def render(self) -> str:
        suffix = f" [{self.citation}]" if self.citation else ""
        return f"- {self.text}{suffix}"

    def as_dict(self) -> dict:
        return {"text": self.text, "citation": self.citation,
                "priority": self.priority, "confirmed": self.confirmed}


class MemoryBundle:
    """The retrieval result: structured items plus the prompt rendering of them."""

    def __init__(self, items: list[MemoryItem]):
        self.items = items

    def __bool__(self) -> bool:
        return bool(self.items)

    def to_prompt(self) -> str:
        """The block injected into the system prompt. Empty string when there is nothing
        worth saying — an empty "known history" heading actively misleads the model into
        thinking it has already checked."""
        if not self.items:
            return ""
        lines, used = [], 0
        for item in self.items[:MAX_LINES]:
            rendered = item.render()
            if used + len(rendered) > MAX_BLOCK_CHARS:
                break
            lines.append(rendered)
            used += len(rendered)
        if not lines:
            return ""
        return (
            "## What we already know about this caller\n"
            "Greet them by name and use this naturally — do NOT re-qualify from scratch, and "
            "do NOT read this list aloud. Items marked (confirmed) they told us directly and "
            "confirmed; treat anything else as unverified and worth checking gently. The "
            "bracketed reference is our internal source — never say it out loud.\n"
            + "\n".join(lines)
        )

    def as_dicts(self) -> list[dict]:
        return [i.as_dict() for i in self.items]


# ─────────────────────────── collectors ───────────────────────────

def _cite_call(call_id) -> str:
    return f"call {call_id}" if call_id else "earlier contact"


#: Spoken-friendly labels. The raw key's last segment is useless in a prompt ("budget.max"
#: → "max"), and the model reads these lines to decide what it already knows, so they have
#: to be unambiguous on their own.
_FACT_LABELS = {
    "need.service_interest": "looking to",
    "need.property_type": "property type",
    "budget.min": "budget from",
    "budget.max": "budget up to",
    "location.target": "area",
    "timeline": "timeline",
    "financing": "financing",
    "decision_maker": "decision maker",
    "identity.email": "email",
    "identity.phone": "phone",
    "communication.preferred_channel": "prefers to be contacted by",
    "communication.best_time": "best time to reach them",
}


def _fact_label(fact_key: str) -> str:
    return _FACT_LABELS.get(fact_key) or fact_key.replace(".", " ").replace("_", " ")


def _commitments(lead, _objective) -> list[MemoryItem]:
    """Priority 1 — what we promised. An unkept promise is the fastest way to lose a lead,
    so this outranks even confirmed qualification data."""
    from intelligence.services.facts import active_facts

    out = []
    for f in active_facts(lead, categories=[FactCategory.COMMITMENT])[:3]:
        out.append(MemoryItem(
            f"WE PROMISED: {f.fact_value or f.normalised_value}",
            citation=_cite_call(f.source_call_id), priority=1,
            confirmed=f.explicitly_confirmed,
        ))
    return out


def _confirmed_facts(lead, _objective) -> list[MemoryItem]:
    """Priority 2 — the qualification set, confirmed values only.

    Unconfirmed guesses are deliberately excluded: the agent restating an unverified budget
    as fact is precisely the failure mode P4-01 exists to prevent.
    """
    from intelligence.services.facts import active_facts

    out = []
    rows = active_facts(
        lead,
        categories=[FactCategory.NEED, FactCategory.BUDGET, FactCategory.LOCATION,
                    FactCategory.TIMELINE, FactCategory.FINANCING,
                    FactCategory.DECISION_MAKER, FactCategory.COMMUNICATION],
        confirmed_only=True,
    )[:6]
    for f in rows:
        label = _fact_label(f.fact_key)
        if f.knowledge_state == KnowledgeState.REFUSED:
            # Worth carrying: it stops the agent asking again and annoying them.
            out.append(MemoryItem(f"{label}: declined to say — do NOT ask again",
                                  citation=_cite_call(f.source_call_id), priority=2,
                                  confirmed=True))
        elif f.knowledge_state == KnowledgeState.KNOWN:
            out.append(MemoryItem(
                f"{label}: {f.fact_value or f.normalised_value} (confirmed)",
                citation=_cite_call(f.source_call_id), priority=2, confirmed=True))
    return out


def _appointment(lead, _objective) -> list[MemoryItem]:
    """Priority 3 — an upcoming booking. Often the actual reason for an inbound call."""
    from zoneinfo import ZoneInfo

    appt = (lead.appointments.filter(status="booked", start_time__gte=timezone.now())
            .order_by("start_time").first())
    if appt is None:
        return []
    try:
        local = appt.start_time.astimezone(ZoneInfo(appt.timezone or "America/New_York"))
        when = local.strftime("%A %B %d at %I:%M %p").replace(" 0", " ")
    except Exception:
        when = str(appt.start_time)
    return [MemoryItem(
        f"UPCOMING APPOINTMENT: {appt.get_event_type_display()} on {when} — they can "
        f"reschedule it with the reschedule_appointment tool",
        citation=f"appointment {appt.id}", priority=3, confirmed=True)]


def _latest(lead, _objective) -> list[MemoryItem]:
    """Priority 4 — where things stood last time."""
    snap = LeadLatestInteraction.objects.filter(lead=lead).first()
    if snap is None:
        return _last_call_fallback(lead)

    out = []
    if snap.latest_outcome:
        cite = _cite_call(snap.latest_call_id)
        out.append(MemoryItem(f"Last contact outcome: {snap.latest_outcome}",
                              citation=cite, priority=4))
    if snap.current_objection:
        out.append(MemoryItem(
            f"Their current hesitation: {snap.current_objection} — acknowledge it early "
            f"rather than waiting for them to raise it again",
            citation=_cite_call(snap.latest_call_id), priority=4))
    if snap.promised_followup:
        out.append(MemoryItem(f"Outstanding follow-up: {snap.promised_followup}",
                              citation=_cite_call(snap.latest_call_id), priority=4))
    for q in (snap.unresolved_questions or [])[:2]:
        question = q.get("question") if isinstance(q, dict) else str(q)
        if question:
            out.append(MemoryItem(
                f"They asked something we never answered: {question}",
                citation=_cite_call((q or {}).get("asked_on_call_id")
                                    if isinstance(q, dict) else None),
                priority=4))
    if snap.contact_preference:
        out.append(MemoryItem(f"Contact preference: {snap.contact_preference}",
                              citation=_cite_call(snap.latest_call_id), priority=4))
    return out or _last_call_fallback(lead)


def _last_call_fallback(lead) -> list[MemoryItem]:
    """Leads that predate the snapshot table still deserve returning-caller context. This is
    the behaviour of the old `voice/agent._history_context`, kept as the floor."""
    last = (lead.calls.exclude(summary="").order_by("-created_at").first()
            or lead.calls.order_by("-created_at").first())
    if last is None:
        return []
    text = last.summary or (last.get_disposition_display() if last.disposition else "")
    if not text:
        return []
    when = last.created_at.strftime("%b %d") if last.created_at else "previously"
    return [MemoryItem(f"Last call ({when}): {text}",
                       citation=_cite_call(last.id), priority=4)]


def _first(lead, _objective) -> list[MemoryItem]:
    """Priority 5 — why this relationship started. Cheap, and it is what makes an opening
    feel like a continuation rather than a cold call."""
    snap = LeadFirstInteraction.objects.filter(lead=lead).first()
    if snap is None:
        if lead.message:
            return [MemoryItem(f"Original enquiry: {lead.message}",
                               citation="intake form", priority=5)]
        return []
    out = []
    if snap.original_message:
        out.append(MemoryItem(f"Original enquiry: {snap.original_message}",
                              citation="intake form", priority=5))
    if snap.original_service_interest:
        out.append(MemoryItem(
            f"They first came to us about: {snap.original_service_interest}",
            citation="intake form", priority=5))
    return out


def _objections(lead, _objective) -> list[MemoryItem]:
    """Priority 6 — older pushback, so the agent doesn't walk into the same wall twice."""
    from intelligence.services.facts import active_facts

    return [
        MemoryItem(f"Previously objected: {f.fact_value or f.normalised_value}",
                   citation=_cite_call(f.source_call_id), priority=6,
                   confirmed=f.explicitly_confirmed)
        for f in active_facts(lead, categories=[FactCategory.OBJECTION])[:2]
    ]


#: Ordered by the P4-06 priority list. Each returns a list of MemoryItem and must never raise.
_COLLECTORS = (_commitments, _confirmed_facts, _appointment, _latest, _first, _objections)


# ─────────────────────────── entry point ───────────────────────────

def memory_for_call(lead, *, objective: str = "", tenant=None) -> MemoryBundle:
    """The bounded, prioritised, cited memory block for one call.

    `tenant`, when supplied, is a scoping ASSERTION, not a filter: a mismatch means the
    caller resolved the lead through some path that crossed a tenant boundary, so we return
    nothing and log it rather than leaking another tenant's relationship history into a
    live prompt.
    """
    if lead is None or not getattr(lead, "pk", None):
        return MemoryBundle([])

    if tenant is not None:
        lead_tenant_id = getattr(lead, "tenant_id", None)
        tenant_id = getattr(tenant, "id", tenant)
        if lead_tenant_id is not None and lead_tenant_id != tenant_id:
            logger.error(
                "MEMORY SCOPE VIOLATION: lead %s (tenant %s) requested under tenant %s — "
                "returning no memory", lead.pk, lead_tenant_id, tenant_id)
            return MemoryBundle([])

    items: list[MemoryItem] = []
    seen: set[str] = set()
    for collect in _COLLECTORS:
        try:
            produced = collect(lead, objective) or []
        except Exception:
            # One failing collector must not cost the agent all its memory.
            logger.exception("memory collector %s failed for lead %s",
                             getattr(collect, "__name__", "?"), lead.pk)
            continue
        for item in produced:
            key = item.text.lower()
            if not item.text or key in seen:
                continue
            seen.add(key)
            items.append(item)

    items.sort(key=lambda i: (i.priority, not i.confirmed))
    return MemoryBundle(items)


def memory_block(lead, *, objective: str = "", tenant=None) -> str:
    """Convenience wrapper for prompt assembly — the rendered string, or ""."""
    return memory_for_call(lead, objective=objective, tenant=tenant).to_prompt()


__all__ = ["MemoryItem", "MemoryBundle", "memory_for_call", "memory_block",
           "MAX_BLOCK_CHARS", "MAX_LINE_CHARS", "MAX_LINES"]
