"""
Post-call structured extraction (roadmap P4-08).

After every completed call, read the transcript and pull out the relationship intelligence
that the mid-call tools missed — the agent only records what it thinks to record, and a
caller who mentions their budget in passing while the agent is mid-booking gets nothing
written at all.

The governing constraint is Appendix A's: **no AI-generated assumption may be saved as a
confirmed lead fact.** So this module is deliberately not allowed to write confirmed facts.
Everything it produces takes one of two routes:

  * high confidence, no disagreement → a LeadFact recorded as `source_type=AI_INFERENCE`,
    which the DB's `ck_ai_inference_never_confirmed` constraint makes permanently
    unconfirmable until a human or the caller says otherwise;
  * low confidence, or a clash with something already confirmed → a `MemoryReviewItem`,
    written to the lead record only once a human accepts it.

The output schema is exactly the one the roadmap specifies, so the stored blob is directly
comparable across prompt and model versions later (Phase 6).

NAME COLLISION WARNING: `voice/extract.py` is unrelated — that one turns PDFs and web pages
into knowledge-base text.
"""
import json
import logging

from intelligence.models import (
    FactCategory,
    FactSource,
    KnowledgeState,
    ReviewKind,
    make_fact_key,
)

logger = logging.getLogger(__name__)

#: An extracted item must clear this to be written as an (unconfirmed) fact at all.
#: Below it, the item goes to the review queue instead — a model that is unsure about a
#: caller's budget should produce a question for a human, not a number on the record.
MIN_AUTO_CONFIDENCE = 0.75

#: Transcript budget. Matches the existing `_llm_qa` cap so extraction and QA see the same
#: slice of a long call rather than disagreeing about what was said.
MAX_TRANSCRIPT_CHARS = 8000

#: The exact P4-08 shape. Kept as a constant so an empty result and a real one are the same
#: shape — downstream code (call notes, the dashboard) never has to guard on missing keys.
EMPTY_EXTRACTION = {
    "identity_updates": [],
    "verified_facts": [],
    "preferences": [],
    "motivations": [],
    "pain_points": [],
    "objections": [],
    "lead_commitments": [],
    "business_commitments": [],
    "unanswered_questions": [],
    "next_best_action": {},
    "relationship_summary": "",
    "opening_analysis": {},
    "closing_analysis": {},
    "evidence_spans": [],
}

_SYS = (
    "You extract structured relationship intelligence from a sales call transcript for a "
    "real-estate team's CRM. You are a RECORDER, not a salesperson: report only what is "
    "actually supported by the transcript.\n"
    "\n"
    "Rules that matter more than completeness:\n"
    "1. Never invent a value. If the caller did not say it, leave it out entirely.\n"
    "2. Every item MUST carry `evidence`: a short VERBATIM quote from the transcript. An "
    "item without a real quote is worthless — omit it instead.\n"
    "3. `confidence` is 0.0-1.0 and must reflect genuine certainty. Use <0.75 whenever the "
    "caller was vague, hedged, or you are inferring rather than quoting.\n"
    "4. `speaker` is \"caller\" or \"agent\" — who said the thing your evidence quotes.\n"
    "5. Distinguish a COMMITMENT BY THE LEAD (they will do something) from a COMMITMENT BY "
    "THE BUSINESS (we will do something). Getting these backwards breaks follow-ups.\n"
    "6. `unanswered_questions` = things the CALLER asked that were never actually answered.\n"
    "\n"
    "Output STRICT JSON with exactly these keys:\n"
    "identity_updates, verified_facts, preferences, motivations, pain_points, objections, "
    "lead_commitments, business_commitments, unanswered_questions (arrays of "
    "{key, value, evidence, confidence, speaker}), next_best_action "
    "({action, reason, confidence}), relationship_summary (2-3 sentences), "
    "opening_analysis ({correct_person_confirmed, permission_asked, reason_given, notes}), "
    "closing_analysis ({next_step_agreed, contact_confirmed, recap_given, notes}), "
    "evidence_spans (array of {claim, quote})."
)

#: Extraction bucket → (FactCategory, is-multi-valued). Buckets not listed here are stored
#: in the raw blob for the call note but are not turned into facts: motivations and pain
#: points are interpretation, and writing an LLM's read of someone's motivation onto their
#: permanent record is exactly the "AI assumption as fact" failure the roadmap forbids.
_FACT_BUCKETS = {
    "verified_facts": (FactCategory.NEED, False),
    "preferences": (FactCategory.PREFERENCE, True),
    "objections": (FactCategory.OBJECTION, True),
    "lead_commitments": (FactCategory.COMMITMENT, True),
    "business_commitments": (FactCategory.COMMITMENT, True),
    "unanswered_questions": (FactCategory.FOLLOW_UP, True),
}

#: Identity keys the model may propose. Anything else it invents is dropped — an
#: `identity_updates` entry keyed "ssn" or "password" must never reach a write path.
_IDENTITY_KEYS = {"first_name", "last_name", "full_name", "email", "phone", "address"}


def extract_for_call(call_log) -> dict:
    """Run extraction for one call and apply the results. Returns the raw extraction dict.

    Idempotent: re-running overwrites `CallLog.collected_fields` with the same shape, and
    every fact write goes through `facts.record_fact`, which reconfirms rather than
    duplicating when the value is unchanged. Safe under Celery retry.
    """
    if call_log is None:
        return dict(EMPTY_EXTRACTION)
    lead = getattr(call_log, "lead", None)
    if lead is None:
        return dict(EMPTY_EXTRACTION)

    data = _call_llm(call_log)
    if not data:
        # P4-03/P4-04: the snapshot refresh and the first-interaction seal are derived from
        # rows we already hold — they are not extraction output. They used to live only
        # inside _apply(), which this early return skips, so a tenant with no OpenAI key, a
        # transcript under the length floor, or a single API failure silently lost BOTH the
        # "latest interaction" update and the first-contact result, permanently.
        _refresh_snapshots(call_log, lead)
        return dict(EMPTY_EXTRACTION)

    result = _coerce(data)
    _apply(call_log, lead, result)

    # Persist the raw structured output. `collected_fields` already exists for exactly this
    # (the legacy Retell webhook wrote it); Phase 4 makes it the self-hosted path's home too,
    # which is what the Tranche C call note and the P4-16 per-call view read from.
    try:
        call_log.collected_fields = result
        call_log.save(update_fields=["collected_fields"])
    except Exception:
        logger.exception("storing extraction failed for call %s", call_log.pk)
    return result


# ─────────────────────────── llm ───────────────────────────

def _call_llm(call_log) -> dict:
    """Ask the model for the structured blob. Returns {} when unconfigured or too short."""
    from voice import tenancy

    transcript = (call_log.transcript or "").strip()
    if len(transcript) < 80:
        return {}
    key = tenancy.openai_key()
    if not key:
        logger.info("extraction skipped for call %s: no OpenAI key", call_log.pk)
        return {}
    try:
        from openai import OpenAI

        resp = OpenAI(api_key=key).chat.completions.create(
            model=tenancy.openai_model(),
            messages=[
                {"role": "system", "content": _SYS},
                {"role": "user", "content": f"CALL TRANSCRIPT:\n{transcript[:MAX_TRANSCRIPT_CHARS]}"},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
            timeout=45,
        )
        return json.loads(resp.choices[0].message.content or "{}")
    except Exception:
        logger.exception("extraction LLM call failed for call %s", call_log.pk)
        return {}


# ─────────────────────────── coercion ───────────────────────────

def _coerce(data: dict) -> dict:
    """Force the model's output into the canonical shape, dropping anything malformed.

    Defensive on purpose: this blob is written to the database and read by the dashboard, so
    a model that returns a string where an array belongs must not propagate that shape.
    """
    out = dict(EMPTY_EXTRACTION)
    for bucket in ("identity_updates", "verified_facts", "preferences", "motivations",
                   "pain_points", "objections", "lead_commitments", "business_commitments",
                   "unanswered_questions"):
        out[bucket] = [_coerce_item(x) for x in _as_list(data.get(bucket))
                       if _coerce_item(x) is not None]
    nba = data.get("next_best_action")
    if isinstance(nba, dict):
        out["next_best_action"] = {
            "action": str(nba.get("action") or "")[:120],
            "reason": str(nba.get("reason") or "")[:500],
            "confidence": _clamp(nba.get("confidence")),
        }
    out["relationship_summary"] = str(data.get("relationship_summary") or "")[:2000]
    for key in ("opening_analysis", "closing_analysis"):
        value = data.get(key)
        out[key] = value if isinstance(value, dict) else {}
    out["evidence_spans"] = [
        {"claim": str(s.get("claim") or "")[:300], "quote": str(s.get("quote") or "")[:500]}
        for s in _as_list(data.get("evidence_spans")) if isinstance(s, dict)
    ][:40]
    return out


def _coerce_item(raw):
    """One extracted item → the canonical dict, or None if it is unusable.

    An item with no evidence quote is DROPPED, not stored with empty evidence: the whole
    contract of this layer is that every claim can be traced back to something the caller
    actually said.
    """
    if not isinstance(raw, dict):
        return None
    evidence = str(raw.get("evidence") or "").strip()
    value = raw.get("value")
    if not evidence or value in (None, ""):
        return None
    return {
        "key": str(raw.get("key") or "").strip().lower()[:60],
        "value": str(value)[:2000],
        "evidence": evidence[:1000],
        "confidence": _clamp(raw.get("confidence")),
        "speaker": "agent" if str(raw.get("speaker") or "").lower() == "agent" else "caller",
    }


def _as_list(value) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def _clamp(value) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


# ─────────────────────────── application ───────────────────────────

def _apply(call_log, lead, result: dict) -> None:
    """Turn extracted items into facts or review items. Never raises."""
    from intelligence.services import facts, snapshots

    tenant = getattr(call_log, "tenant", None) or getattr(lead, "tenant", None)

    for item in result.get("identity_updates", []):
        _apply_identity(facts, call_log, lead, tenant, item)

    for bucket, (category, multi) in _FACT_BUCKETS.items():
        for item in result.get(bucket, []):
            _apply_item(facts, call_log, lead, tenant, item, category, multi, bucket)

    # The relationship snapshot is derived from the facts that just landed, so it runs after
    # them — and BEFORE the next-best-action write, which claims a field on the snapshot
    # that refresh_latest also fills from the rule-based scorer. Extraction is the richer
    # source (it carries a reason and a confidence), so it writes last and wins.
    _refresh_snapshots(call_log, lead, tenant=tenant)

    _apply_next_action(lead, result.get("next_best_action") or {})


def _refresh_snapshots(call_log, lead, *, tenant=None) -> None:
    """Recompute the latest-interaction snapshot and seal the first interaction (P4-03/P4-04).

    Split out of _apply() so it can also run on the no-extraction path: neither output
    depends on the LLM, so neither may be gated on it. Never raises.
    """
    from intelligence.services import snapshots

    tenant = tenant or getattr(call_log, "tenant", None) or getattr(lead, "tenant", None)
    try:
        snapshots.refresh_latest(lead, call=call_log, channel="call", tenant=tenant)
        snapshots.seal_first_interaction(
            lead, result=getattr(call_log, "disposition", "") or "", call=call_log)
    except Exception:
        logger.exception("snapshot refresh failed after extraction for call %s", call_log.pk)


def _apply_identity(facts, call_log, lead, tenant, item) -> None:
    """Identity changes are the highest-stakes extraction — a wrong email means the
    confirmation never arrives — so they NEVER auto-apply. They always become a review item
    unless the caller was explicitly read back to, which only the mid-call tool can know."""
    key = item.get("key", "")
    if key not in _IDENTITY_KEYS:
        return
    try:
        facts.open_review(
            lead=lead, tenant=tenant, kind=ReviewKind.UNVERIFIED_IDENTITY,
            proposed={
                "fact_key": make_fact_key(FactCategory.IDENTITY, key),
                "value": item["value"], "category": FactCategory.IDENTITY,
                "knowledge_state": KnowledgeState.KNOWN,
                "source_type": FactSource.AI_INFERENCE,
                "evidence_text": item["evidence"], "confidence": item["confidence"],
                "explicitly_confirmed": False,
            },
            source_call=call_log, evidence_text=item["evidence"],
            confidence=item["confidence"],
        )
    except Exception:
        logger.exception("identity review creation failed for call %s", call_log.pk)


def _apply_item(facts, call_log, lead, tenant, item, category, multi, bucket) -> None:
    try:
        name = item.get("key") or _slug(item["value"])
        fact_key = make_fact_key(category, name) if multi else make_fact_key(category, item.get("key", ""))
    except ValueError:
        # A multi-valued category with no usable discriminator — skip rather than let it
        # supersede an unrelated sibling fact.
        return

    if item["confidence"] < MIN_AUTO_CONFIDENCE:
        try:
            facts.open_review(
                lead=lead, tenant=tenant, kind=ReviewKind.LOW_CONFIDENCE,
                proposed={
                    "fact_key": fact_key, "value": item["value"], "category": category,
                    "knowledge_state": KnowledgeState.KNOWN,
                    "source_type": FactSource.AI_INFERENCE,
                    "evidence_text": item["evidence"], "confidence": item["confidence"],
                    "explicitly_confirmed": False,
                },
                source_call=call_log, evidence_text=item["evidence"],
                confidence=item["confidence"],
            )
        except Exception:
            logger.exception("low-confidence review creation failed for call %s", call_log.pk)
        return

    try:
        facts.record_fact(
            lead=lead, tenant=tenant, fact_key=fact_key, value=item["value"],
            category=category,
            # AI_INFERENCE is load-bearing: the DB check constraint makes this row
            # permanently unconfirmable until a human or the caller says otherwise.
            source_type=FactSource.AI_INFERENCE, source_call=call_log,
            evidence_text=item["evidence"], confidence=item["confidence"],
            explicitly_confirmed=False,
        )
    except Exception:
        logger.exception("extracted fact write failed (%s) for call %s", bucket, call_log.pk)


def _apply_next_action(lead, nba: dict) -> None:
    """Record the recommendation on the latest-interaction snapshot only.

    Deliberately does NOT touch `Lead.next_action`: that column is owned by the rule-based
    scorer in `crm.services.lead_score`, and having two writers disagree about the next step
    is worse than having one imperfect one. The real Next Best Action engine is P7-06.
    """
    from intelligence.models import LeadLatestInteraction

    action = (nba.get("action") or "").strip()
    if not action:
        return
    try:
        snap, _ = LeadLatestInteraction.objects.get_or_create(
            lead=lead, defaults={"tenant": getattr(lead, "tenant", None)})
        snap.next_best_action = action[:120]
        snap.next_best_action_reason = (nba.get("reason") or "")[:2000]
        snap.next_best_action_confidence = _clamp(nba.get("confidence"))
        snap.save(update_fields=["next_best_action", "next_best_action_reason",
                                 "next_best_action_confidence", "updated_at"])
    except Exception:
        logger.exception("next-best-action write failed for lead %s", getattr(lead, "pk", "?"))


def _slug(value) -> str:
    return "_".join(str(value).lower().split())[:40] or "item"


__all__ = ["extract_for_call", "EMPTY_EXTRACTION", "MIN_AUTO_CONFIDENCE",
           "MAX_TRANSCRIPT_CHARS"]
