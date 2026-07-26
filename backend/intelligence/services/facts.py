"""
The single write path for lead memory (roadmap P4-01, P4-02, P4-05).

Every fact about a lead — from a voice tool, post-call extraction, the intake form or a
dashboard edit — goes through `record_fact`, `confirm_fact` or `correct_fact`. Nothing else
may write LeadFact rows. That is what makes the Phase 4 guarantees checkable in one place:

  * the old value is preserved and marked SUPERSEDED, never overwritten (P4-02);
  * every change emits a LeadMemoryEvent and an AuditLog entry carrying OLD and NEW (P4-07);
  * an explicit caller correction outranks an existing value, while a low-confidence
    disagreement opens a MemoryReviewItem + Task instead of silently winning (P4-05);
  * critical values (email, phone, address, appointment time, budget) cannot be marked
    confirmed without read-back evidence (P4-05, P4-14);
  * an AI inference can never land as a confirmed fact (Appendix A).

`crm.Lead`'s own qualification columns are kept in step as a DERIVED CACHE via
`LEAD_COLUMN_FOR_KEY` — the dashboard's existing filters and the legacy prompt blocks keep
working, but the fact rows are the source of truth.
"""
import logging

from django.db import transaction
from django.utils import timezone

from crm.utils.validate import normalize_email, normalize_phone
from intelligence.models import (
    FactCategory,
    FactSource,
    FactStatus,
    KnowledgeState,
    LeadFact,
    LeadMemoryEvent,
    MemoryEventType,
    MemoryReviewItem,
    ReviewKind,
    ReviewStatus,
    make_fact_key,
)
from tenants import audit

logger = logging.getLogger(__name__)

#: Below this, an extraction or a disagreement goes to the review queue rather than to the
#: lead record. Tuned to be permissive for corroborating writes and strict for conflicts —
#: see `_confidence_wins`.
LOW_CONFIDENCE = 0.6

#: Values whose mis-capture has real consequences (a booking nobody attends, an email that
#: bounces, a DNC that doesn't stick). P4-05/P4-14: these may only be marked
#: `explicitly_confirmed` when the agent read the value back and the caller agreed, which the
#: tool layer signals by passing evidence + confirmed=True together.
READBACK_REQUIRED_KEYS = frozenset({
    "identity.email", "identity.phone", "identity.address", "identity.full_name",
    "identity.first_name", "identity.last_name",
    "budget", "budget.min", "budget.max",
    "timeline.appointment",
    # Consent and do-not-contact are the highest-stakes values on the record: getting either
    # wrong is a compliance failure, not an inconvenience. P4-14 names them explicitly.
    "communication.consent", "communication.dnc",
})

#: fact_key → the Lead column it mirrors. One-way: facts write the column, never the reverse.
LEAD_COLUMN_FOR_KEY = {
    "identity.first_name": "first_name",
    "identity.last_name": "last_name",
    "identity.email": "email",
    "need.service_interest": "service_interest",
    "location.target": "target_locations",
    "need.property_type": "property_type",
    "budget.min": "budget_min",
    "budget.max": "budget_max",
    "timeline": "timeline",
    "financing": "financing_status",
}


class FactWriteError(ValueError):
    """A fact write that must not be silently swallowed (bad key, unconfirmable claim)."""


# ─────────────────────────── normalisation ───────────────────────────

def normalise(fact_key: str, value) -> str:
    """The machine-comparable form of a value.

    Conflict detection compares NORMALISED values, so "500k" and "$500,000" are one answer
    and "Bob" and "bob " are one name. Comparing raw spoken text would manufacture conflicts
    on every restatement and bury the real contradictions in noise.
    """
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if fact_key.endswith(".email"):
        return normalize_email(text)[:255]
    if fact_key.endswith(".phone"):
        return (normalize_phone(text) or text.lower())[:255]
    if fact_key.startswith("budget"):
        from voice.tools import _parse_money  # reuse the spoken-money parser the agent uses

        parsed = _parse_money(text)
        return str(parsed) if parsed is not None else text.lower()[:255]
    return " ".join(text.lower().split())[:255]


def _confidence_wins(new_confidence: float, new_confirmed: bool, existing: LeadFact) -> bool:
    """Does the incoming value replace `existing`, or go to review?

    P4-05's rule in one function: an EXPLICIT caller correction always wins, even over a
    previously confirmed value — the caller is the authority on their own details. An
    unconfirmed value may only supersede another unconfirmed value, and then only if it is
    more confident. Anything else is a genuine disagreement a human should see.
    """
    if new_confirmed:
        return True
    if existing.explicitly_confirmed:
        return False
    return new_confidence >= max(existing.confidence, LOW_CONFIDENCE)


# ─────────────────────────── the write paths ───────────────────────────

@transaction.atomic
def record_fact(*, lead, fact_key: str, value=None, category: str = FactCategory.OTHER,
                knowledge_state: str = KnowledgeState.KNOWN,
                source_type: str = FactSource.CALL, source_call=None,
                evidence_text: str = "", evidence_turn_id: str = "",
                confidence: float = 0.0, explicitly_confirmed: bool = False,
                actor=None, request=None, tenant=None) -> tuple[LeadFact | None, str]:
    """Record one fact. Returns (fact, outcome) where outcome is one of
    "created" | "reconfirmed" | "superseded" | "review" | "noop".

    "review" means nothing was written to LeadFact — a MemoryReviewItem was opened instead
    and the caller should treat the value as NOT saved.
    """
    tenant = tenant if tenant is not None else getattr(lead, "tenant", None)

    if not fact_key:
        raise FactWriteError("fact_key is required")

    # Invariant: a model's own inference is never a confirmed fact, no matter what the
    # caller passes. Mirrors the DB CheckConstraint so the failure is a clear no rather
    # than an IntegrityError from deep inside a transaction.
    if source_type == FactSource.AI_INFERENCE and explicitly_confirmed:
        raise FactWriteError(
            "an AI inference may never be recorded as explicitly_confirmed "
            f"(fact_key={fact_key})"
        )

    # Critical values need the caller to have HEARD the value back. Without evidence we
    # still store the fact — losing it would be worse — but not as confirmed.
    #
    # MANUAL is exempt: that source means an authorised human asserted the value in the
    # dashboard while looking at it, and THEY are the confirming authority. Applying the
    # read-back rule there would make the review queue unable to resolve anything — an
    # accepted item would bounce straight back into review.
    if (explicitly_confirmed and source_type != FactSource.MANUAL
            and fact_key in READBACK_REQUIRED_KEYS and not evidence_text.strip()):
        logger.warning("readback evidence missing for %s on lead %s - storing unconfirmed",
                       fact_key, getattr(lead, "id", "?"))
        explicitly_confirmed = False

    normalised = normalise(fact_key, value)
    existing = (LeadFact.objects.filter(lead=lead, fact_key=fact_key,
                                        status=FactStatus.ACTIVE).first())

    # ── nothing on file: straight insert ──
    if existing is None:
        fact = _insert(
            lead=lead, tenant=tenant, fact_key=fact_key, category=category, value=value,
            normalised=normalised, knowledge_state=knowledge_state, source_type=source_type,
            source_call=source_call, evidence_text=evidence_text,
            evidence_turn_id=evidence_turn_id, confidence=confidence,
            explicitly_confirmed=explicitly_confirmed, actor=actor,
        )
        _event(lead=lead, tenant=tenant, event_type=_event_type_for(category, MemoryEventType.FACT_ADDED),
               fact=fact, call=source_call, actor=actor, source_type=source_type,
               summary=f"{_label(fact_key)} recorded: {_display(fact)}",
               payload={"old": None, "new": normalised, "evidence": evidence_text[:500],
                        "confidence": confidence, "confirmed": explicitly_confirmed})
        _audit("lead.fact_added", request, tenant, actor, lead, fact_key,
               old=None, new=normalised, confirmed=explicitly_confirmed)
        _sync_lead_column(lead, fact_key, value, explicitly_confirmed)
        return fact, "created"

    # ── same value again: a re-confirmation, not a change ──
    if normalised and normalised == existing.normalised_value:
        changed = ["last_confirmed_at"]
        existing.last_confirmed_at = timezone.now()
        if explicitly_confirmed and not existing.explicitly_confirmed:
            existing.explicitly_confirmed = True
            changed.append("explicitly_confirmed")
        if confidence > existing.confidence:
            existing.confidence = confidence
            changed.append("confidence")
        if evidence_text and not existing.evidence_text:
            existing.evidence_text = evidence_text
            changed.append("evidence_text")
        existing.save(update_fields=changed + ["updated_at"])
        if explicitly_confirmed:
            _event(lead=lead, tenant=tenant, event_type=MemoryEventType.FACT_CONFIRMED,
                   fact=existing, call=source_call, actor=actor, source_type=source_type,
                   summary=f"{_label(fact_key)} confirmed: {_display(existing)}",
                   payload={"old": normalised, "new": normalised,
                            "evidence": evidence_text[:500]})
            _audit("lead.fact_confirmed", request, tenant, actor, lead, fact_key,
                   old=normalised, new=normalised, confirmed=True)
        return existing, "reconfirmed"

    # ── a genuinely different value: supersede, or escalate ──
    if not _confidence_wins(confidence, explicitly_confirmed, existing):
        item = open_review(
            lead=lead, tenant=tenant, kind=ReviewKind.CONFLICT,
            proposed={
                "fact_key": fact_key, "value": value, "category": category,
                "knowledge_state": knowledge_state, "source_type": source_type,
                "evidence_text": evidence_text, "evidence_turn_id": evidence_turn_id,
                "confidence": confidence, "explicitly_confirmed": explicitly_confirmed,
            },
            conflicting_fact=existing, source_call=source_call,
            evidence_text=evidence_text, confidence=confidence,
        )
        _event(lead=lead, tenant=tenant, event_type=MemoryEventType.FACT_DISPUTED,
               fact=existing, call=source_call, actor=actor, source_type=source_type,
               summary=f"{_label(fact_key)} disputed: {existing.normalised_value} vs {normalised}",
               payload={"old": existing.normalised_value, "new": normalised,
                        "evidence": evidence_text[:500], "review_item_id": item.id})
        _audit("lead.fact_disputed", request, tenant, actor, lead, fact_key,
               old=existing.normalised_value, new=normalised, review_item_id=item.id)
        return None, "review"

    fact = _supersede(
        existing, lead=lead, tenant=tenant, fact_key=fact_key, category=category, value=value,
        normalised=normalised, knowledge_state=knowledge_state, source_type=source_type,
        source_call=source_call, evidence_text=evidence_text,
        evidence_turn_id=evidence_turn_id, confidence=confidence,
        explicitly_confirmed=explicitly_confirmed, actor=actor,
    )
    _event(lead=lead, tenant=tenant, event_type=_correction_event_type(fact_key),
           fact=fact, call=source_call, actor=actor, source_type=source_type,
           summary=f"{_label(fact_key)} corrected: {existing.normalised_value or '—'} → {normalised}",
           payload={"old": existing.normalised_value, "new": normalised,
                    "fact_key": fact_key,
                    "evidence": evidence_text[:500], "superseded_fact_id": existing.id})
    _audit("lead.fact_corrected", request, tenant, actor, lead, fact_key,
           old=existing.normalised_value, new=normalised, confirmed=explicitly_confirmed)
    _sync_lead_column(lead, fact_key, value, explicitly_confirmed)
    return fact, "superseded"


def confirm_fact(*, fact: LeadFact, evidence_text: str = "", source_call=None, actor=None,
                 request=None) -> LeadFact:
    """Mark an existing fact as heard-and-agreed by the caller (or edited by a human)."""
    if fact.source_type == FactSource.AI_INFERENCE:
        raise FactWriteError(
            f"fact {fact.pk} came from AI inference and cannot be confirmed without a "
            "caller statement — record it again with a real source instead."
        )
    fact.explicitly_confirmed = True
    fact.last_confirmed_at = timezone.now()
    if evidence_text:
        fact.evidence_text = evidence_text
    fact.save(update_fields=["explicitly_confirmed", "last_confirmed_at", "evidence_text",
                             "updated_at"])
    _event(lead=fact.lead, tenant=fact.tenant, event_type=MemoryEventType.FACT_CONFIRMED,
           fact=fact, call=source_call, actor=actor, source_type=fact.source_type,
           summary=f"{_label(fact.fact_key)} confirmed: {_display(fact)}",
           payload={"old": fact.normalised_value, "new": fact.normalised_value,
                    "evidence": evidence_text[:500]})
    _audit("lead.fact_confirmed", request, fact.tenant, actor, fact.lead, fact.fact_key,
           old=fact.normalised_value, new=fact.normalised_value, confirmed=True)
    return fact


def correct_fact(*, lead, fact_key: str, value, evidence_text: str, source_call=None,
                 actor=None, request=None, confidence: float = 0.95, **kw):
    """An explicit caller correction ("no, it's actually…").

    Distinct from `record_fact` only in intent and defaults: a correction is confirmed by
    definition (the caller just stated it about themselves), so it always outranks whatever
    was on file rather than routing to review.
    """
    return record_fact(lead=lead, fact_key=fact_key, value=value,
                       evidence_text=evidence_text, source_call=source_call,
                       confidence=confidence, explicitly_confirmed=True, actor=actor,
                       request=request, **kw)


def retract_fact(*, fact: LeadFact, reason: str = "", actor=None, request=None) -> LeadFact:
    """Withdraw a fact without deleting it (a wrong-person call, a bad import)."""
    fact.status = FactStatus.RETRACTED
    fact.save(update_fields=["status", "updated_at"])
    _event(lead=fact.lead, tenant=fact.tenant, event_type=MemoryEventType.FACT_CORRECTED,
           fact=fact, actor=actor, source_type=FactSource.MANUAL,
           summary=f"{_label(fact.fact_key)} retracted: {reason or 'no reason given'}",
           payload={"old": fact.normalised_value, "new": None, "reason": reason[:300]})
    _audit("lead.fact_retracted", request, fact.tenant, actor, fact.lead, fact.fact_key,
           old=fact.normalised_value, new=None, reason=reason[:300])
    return fact


# ─────────────────────────── review queue ───────────────────────────

def open_review(*, lead, kind: str, proposed: dict, tenant=None, conflicting_fact=None,
                source_call=None, evidence_text: str = "",
                confidence: float = 0.0) -> MemoryReviewItem:
    """Queue a proposed change for a human, and raise a Task so it is actually seen.

    Deduped on (lead, kind, fact_key, open): a lead who repeats the same disputed answer on
    three calls should produce one review item, not three.
    """
    tenant = tenant if tenant is not None else getattr(lead, "tenant", None)
    fact_key = (proposed or {}).get("fact_key", "")
    existing = MemoryReviewItem.objects.filter(
        lead=lead, kind=kind, status=ReviewStatus.OPEN,
        proposed__fact_key=fact_key,
    ).first()
    if existing is not None:
        existing.proposed = proposed
        existing.confidence = max(existing.confidence, confidence)
        existing.evidence_text = evidence_text or existing.evidence_text
        existing.save(update_fields=["proposed", "confidence", "evidence_text"])
        return existing

    item = MemoryReviewItem.objects.create(
        tenant=tenant, lead=lead, kind=kind, proposed=proposed,
        conflicting_fact=conflicting_fact, source_call=source_call,
        evidence_text=evidence_text[:2000], confidence=confidence,
    )
    item.task = _review_task(item)
    if item.task is not None:
        item.save(update_fields=["task"])
    return item


def _review_task(item: MemoryReviewItem):
    """Mirror a review item onto the existing Task board — same pattern the mid-call
    `create_human_followup` tool uses, so ops has one place to look. Best-effort."""
    try:
        from crm.models import Task

        lead = item.lead
        # Every Task endpoint filters `user=request.user` (api/views.py), so a task with no
        # owner is invisible to everyone forever — which is worse than no task at all,
        # because the review item then claims a mirror that nobody can see. Assign it to the
        # tenant owner, exactly as create_human_followup does; skip when there is none.
        owner = getattr(item.tenant, "owner", None)
        if owner is None:
            logger.info("review item %s not mirrored to the task board: tenant has no owner",
                        item.pk)
            return None
        return Task.objects.create(
            tenant=item.tenant,
            user=owner,
            title=f"Confirm {_label((item.proposed or {}).get('fact_key', ''))} for "
                  f"{lead.full_name or lead.phone}",
            notes=(f"The AI recorded a value that conflicts with what we already had, or was "
                   f"not confident enough to save it.\n\n"
                   f"Proposed: {(item.proposed or {}).get('value')!r}\n"
                   f"Evidence: {item.evidence_text[:500]}\n"
                   f"Confidence: {item.confidence:.2f}"),
        )
    except Exception:
        logger.exception("review task creation failed for review item %s", item.pk)
        return None


@transaction.atomic
def resolve_review(*, item: MemoryReviewItem, accept: bool, actor=None, request=None,
                   note: str = "", value_override=None):
    """Apply or discard a queued change. Accepting is what finally writes the LeadFact —
    which is how an uncertain extraction can never become a confirmed fact on its own."""
    if item.status != ReviewStatus.OPEN:
        return item, None

    fact = None
    original_source = ""
    if accept:
        proposed = dict(item.proposed or {})
        if value_override is not None:
            proposed["value"] = value_override
        # A human accepting the value IS the assertion, so the source becomes MANUAL
        # regardless of which channel originally proposed it. That is what lets an accepted
        # item outrank an already-confirmed fact and satisfy the read-back exemption — and
        # it keeps `ck_ai_inference_never_confirmed` intact, since an accepted AI proposal
        # is no longer an AI inference: a person vouched for it.
        # Provenance is not lost: `source_call` still points at the originating call, and
        # the original channel is preserved on the review item's `proposed` payload.
        original_source = proposed.get("source_type") or FactSource.CALL
        fact, _ = record_fact(
            lead=item.lead, tenant=item.tenant,
            fact_key=proposed.get("fact_key", ""),
            value=proposed.get("value"),
            category=proposed.get("category", FactCategory.OTHER),
            knowledge_state=proposed.get("knowledge_state", KnowledgeState.KNOWN),
            source_type=FactSource.MANUAL,
            source_call=item.source_call,
            evidence_text=proposed.get("evidence_text", "") or item.evidence_text,
            evidence_turn_id=proposed.get("evidence_turn_id", ""),
            confidence=max(float(proposed.get("confidence") or 0.0), 0.95),
            explicitly_confirmed=True, actor=actor, request=request,
        )

    item.status = ReviewStatus.ACCEPTED if accept else ReviewStatus.REJECTED
    item.resolution_note = note[:300]
    item.resolved_by = actor
    item.resolved_at = timezone.now()
    item.save(update_fields=["status", "resolution_note", "resolved_by", "resolved_at"])
    if item.task_id:
        try:
            item.task.is_done = True
            item.task.save(update_fields=["is_done", "updated_at"])
        except Exception:
            logger.exception("closing review task failed for item %s", item.pk)
    _audit("lead.fact_review_resolved", request, item.tenant, actor, item.lead,
           (item.proposed or {}).get("fact_key", ""),
           accepted=accept, review_item_id=item.id, note=note[:300],
           original_source=original_source if accept else "")
    return item, fact


# ─────────────────────────── reads ───────────────────────────

def active_facts(lead, *, categories=None, confirmed_only: bool = False):
    """Current facts for a lead, best-evidence first. The one read helper other services use."""
    qs = LeadFact.objects.filter(lead=lead, status=FactStatus.ACTIVE)
    if categories:
        qs = qs.filter(category__in=list(categories))
    if confirmed_only:
        qs = qs.filter(explicitly_confirmed=True)
    return qs.order_by("-explicitly_confirmed", "-confidence", "-last_confirmed_at", "-id")


def fact_map(lead, *, confirmed_only: bool = False) -> dict:
    """{fact_key: LeadFact} for the lead's current facts — the shape question-skipping and
    prompt assembly want."""
    return {f.fact_key: f for f in active_facts(lead, confirmed_only=confirmed_only)}


def history_for(lead, fact_key: str):
    """The full supersede chain for one key, newest first — what the dashboard shows when a
    user expands "previous answers"."""
    return LeadFact.objects.filter(lead=lead, fact_key=fact_key).order_by("-first_seen_at", "-id")


# ─────────────────────────── internals ───────────────────────────

def _insert(*, lead, tenant, fact_key, category, value, normalised, knowledge_state,
            source_type, source_call, evidence_text, evidence_turn_id, confidence,
            explicitly_confirmed, actor) -> LeadFact:
    now = timezone.now()
    return LeadFact.objects.create(
        tenant=tenant, lead=lead, fact_key=fact_key, category=category,
        fact_value="" if value is None else str(value)[:5000],
        normalised_value=normalised, knowledge_state=knowledge_state,
        source_type=source_type, source_call=source_call,
        evidence_text=evidence_text[:5000], evidence_turn_id=evidence_turn_id[:40],
        confidence=max(0.0, min(1.0, float(confidence or 0.0))),
        explicitly_confirmed=explicitly_confirmed,
        first_seen_at=now, last_confirmed_at=now if explicitly_confirmed else None,
        created_by=actor,
    )


def _supersede(existing: LeadFact, **kw) -> LeadFact:
    """Retire the old row, insert the new one, and link them.

    Order matters: the old row must leave ACTIVE *before* the insert, or the partial unique
    constraint `uniq_active_fact_per_lead_key` rejects the write. Both statements run inside
    `record_fact`'s atomic block, so a failure leaves neither.
    """
    existing.status = FactStatus.SUPERSEDED
    existing.save(update_fields=["status", "updated_at"])
    # The original first_seen_at carries forward: "we have known this since" should survive a
    # correction, otherwise every fix makes the relationship look brand new.
    fact = _insert(**kw)
    if existing.first_seen_at and existing.first_seen_at < fact.first_seen_at:
        fact.first_seen_at = existing.first_seen_at
        fact.save(update_fields=["first_seen_at"])
    existing.superseded_by = fact
    existing.save(update_fields=["superseded_by", "updated_at"])
    return fact


def _event(**kw) -> LeadMemoryEvent | None:
    """Write a timeline row. Never raises — a failed timeline write must not roll back the
    fact it describes, and the AuditLog entry is the independent backstop."""
    try:
        kw["summary"] = (kw.get("summary") or "")[:300]
        return LeadMemoryEvent.objects.create(**kw)
    except Exception:
        logger.exception("memory event write failed (%s)", kw.get("event_type"))
        return None


#: Categories whose own event type is more informative than the generic fact_* one.
_CATEGORY_EVENT = {
    FactCategory.PREFERENCE: MemoryEventType.PREFERENCE_RECORDED,
    FactCategory.OBJECTION: MemoryEventType.OBJECTION_RECORDED,
    FactCategory.COMMITMENT: MemoryEventType.COMMITMENT_RECORDED,
    FactCategory.FOLLOW_UP: MemoryEventType.FOLLOWUP_REQUESTED,
}

#: Identity facts whose CHANGE is a contact correction (P4-02), not a generic fact edit.
#: A changed email or phone is operationally different from a changed budget — it can break
#: every future confirmation — so it gets its own timeline event and reads distinctly.
_CONTACT_KEYS = frozenset({"identity.email", "identity.phone", "identity.address"})


def _event_type_for(category: str, default: str) -> str:
    return _CATEGORY_EVENT.get(category, default)


def _correction_event_type(fact_key: str) -> str:
    return (MemoryEventType.CONTACT_CORRECTED if fact_key in _CONTACT_KEYS
            else MemoryEventType.FACT_CORRECTED)


def _audit(action, request, tenant, actor, lead, fact_key, **metadata):
    audit.log(action, request=request, tenant=tenant, actor=actor,
              target_type="lead", target_id=getattr(lead, "id", ""),
              fact_key=fact_key, **metadata)


def _label(fact_key: str) -> str:
    return (fact_key or "fact").split(".")[-1].replace("_", " ").capitalize()


def _display(fact: LeadFact) -> str:
    if fact.knowledge_state != KnowledgeState.KNOWN:
        return fact.get_knowledge_state_display()
    return (fact.fact_value or fact.normalised_value or "—")[:120]


def _sync_lead_column(lead, fact_key: str, value, confirmed: bool) -> None:
    """Mirror a fact onto its legacy Lead column so existing filters/prompts keep working.

    One-way and best-effort. Unconfirmed values are still mirrored (the column has always
    held unconfirmed data and the dashboard would otherwise look empty), but the fact row
    keeps the provenance the column cannot express.
    """
    column = LEAD_COLUMN_FOR_KEY.get(fact_key)
    if not column or value in (None, ""):
        return
    try:
        if column in ("budget_min", "budget_max"):
            from voice.tools import _parse_money

            parsed = _parse_money(value)
            if parsed is None:
                return
            value = parsed
        else:
            field = lead._meta.get_field(column)
            value = str(value)[: getattr(field, "max_length", None) or 5000]
        if getattr(lead, column) == value:
            return
        setattr(lead, column, value)
        lead.save(update_fields=[column, "updated_at"])
    except Exception:
        logger.exception("lead column sync failed for %s → %s", fact_key, column)


__all__ = [
    "FactWriteError", "LOW_CONFIDENCE", "READBACK_REQUIRED_KEYS", "LEAD_COLUMN_FOR_KEY",
    "normalise", "record_fact", "confirm_fact", "correct_fact", "retract_fact",
    "open_review", "resolve_review", "active_facts", "fact_map", "history_for",
    "make_fact_key",
]
