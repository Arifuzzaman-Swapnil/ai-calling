"""
Async lead-intelligence work (roadmap P4-08).

Everything here runs on a worker, never on the call teardown path. A caller has already hung
up by the time these run, so latency is free — but a failure must not cost the call record,
which is why `voice/postcall.save_call` dispatches them with `transaction.on_commit` and
swallows dispatch errors.

All tasks are idempotent: `extract_call_intelligence_task` re-runs produce the same facts
(record_fact reconfirms rather than duplicates) and overwrite the same
`CallLog.collected_fields`, so Celery's backoff-retry is duplicate-safe.
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def extract_call_intelligence_task(call_log_id: int):
    """Post-call structured extraction → LeadFacts / review items / snapshots (P4-08).

    Runs alongside `crm.tasks.analyze_call_task` rather than inside it: quality scoring and
    relationship extraction fail independently, and a flaky extraction should not cost the
    call its QA score.
    """
    from crm.models import CallLog
    from crm.services import idempotency
    from intelligence.services.extraction import extract_for_call

    call_log = CallLog.objects.filter(id=call_log_id).select_related("lead", "tenant").first()
    if call_log is None:
        logger.warning("extract_call_intelligence_task: call %s not found", call_log_id)
        return None

    # P4-08 replay safety, on the shared ledger rather than on emergent behaviour. Before
    # this, `autoretry_for=(Exception,)` meant a transient failure re-billed a whole LLM
    # completion, and any item the model happened to phrase differently on the retry landed
    # as a NEW superseding fact instead of a no-op. No req_hash: the key IS the call, so
    # there is no second payload the same key could disagree with. fail_open=True — an
    # unreachable ledger must not cost the call its intelligence.
    acq = idempotency.acquire(
        "extract:call", f"cl{call_log_id}", tenant=getattr(call_log, "tenant", None),
        lease_seconds=300, ttl_days=7, fail_open=True)
    if acq.replay or acq.in_progress or acq.failed_final:
        logger.info("extract:call cl%s already handled — skipping", call_log_id)
        return acq.response or {"call_id": call_log_id, "skipped": "duplicate"}

    try:
        result = extract_for_call(call_log)
    except Exception:
        # Release the claim so Celery's retry can re-enter. Safe to re-execute: every fact
        # write goes through record_fact, which reconfirms an unchanged value rather than
        # duplicating it — the "known not to have executed" bar the contract sets.
        idempotency.mark_failed(acq.record, error_code="EXTRACTION_ERROR", retryable=True)
        raise

    # The note is built AFTER extraction, in the same task, because it reads what extraction
    # just wrote. Separate task would race; a failure here must not lose the extraction, so
    # it is caught rather than retried.
    try:
        from intelligence.services.notes import build_note

        build_note(call_log)
    except Exception:
        logger.exception("call note generation failed for call %s", call_log_id)

    payload = {
        "call_id": call_log_id,
        "facts": sum(len(result.get(k) or []) for k in
                     ("verified_facts", "preferences", "objections",
                      "lead_commitments", "business_commitments")),
    }
    if any(result.get(k) for k in result):
        idempotency.mark_succeeded(acq.record, payload=payload,
                                   result_type="call_log", result_id=call_log_id)
    else:
        # Extraction produced nothing — no OpenAI key, transcript under the length floor, or
        # the API failed (_call_llm swallows and returns {}). Nothing was written, so leave
        # the claim re-enterable: sealing an empty result would make a later legitimate
        # re-run replay the emptiness instead of doing the work.
        idempotency.mark_failed(acq.record, error_code="EXTRACTION_EMPTY", retryable=True)
    return payload


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def rollup_question_stats_task(day: str = ""):
    """Nightly question-analytics rollup (P4-21). Idempotent — safe to re-run for a day."""
    from datetime import date

    from intelligence.services.analytics import rollup_day

    target = date.fromisoformat(day) if day else None
    written = rollup_day(target)
    return {"day": str(target or "yesterday"), "questions": written}


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def refresh_appointment_brief_task(appointment_id: int):
    """Rebuild an appointment's preparation brief (P4-19).

    Dispatched when appointment-relevant data changes — a corrected fact, a new answer, a
    reschedule — so the rep never opens a brief built from information we have since replaced.
    """
    from crm.models import Appointment
    from intelligence.services.briefs import build_brief

    appointment = (Appointment.objects.filter(id=appointment_id)
                   .select_related("lead", "tenant", "source_call").first())
    if appointment is None:
        return None
    build_brief(appointment)
    return {"appointment_id": appointment_id}


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def refresh_latest_interaction_task(lead_id: int, *, call_log_id: int | None = None,
                                    channel: str = ""):
    """Recompute a lead's current-state snapshot (P4-04).

    Dispatched on the events that can change it but do not go through post-call extraction:
    an appointment booked/rescheduled/cancelled, a message sent, a dashboard edit.
    """
    from crm.models import CallLog, Lead
    from intelligence.services import snapshots

    lead = Lead.objects.filter(id=lead_id).select_related("tenant").first()
    if lead is None:
        logger.warning("refresh_latest_interaction_task: lead %s not found", lead_id)
        return None
    call = CallLog.objects.filter(id=call_log_id).first() if call_log_id else None
    snapshots.refresh_latest(lead, call=call, channel=channel,
                            tenant=getattr(lead, "tenant", None))
    # P4-03: seal the original enquiry with how the first contact actually went. Only when a
    # call drove this refresh — an appointment or message change carries no call disposition
    # to seal WITH, and seal() is first-write-wins, so a blank one would poison the record.
    # Idempotent: later calls no-op against an already-sealed snapshot.
    if call is not None:
        snapshots.seal_first_interaction(
            lead, result=getattr(call, "disposition", "") or "", call=call)
    return {"lead_id": lead_id}


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def capture_first_interaction_task(lead_id: int):
    """Freeze a lead's original enquiry (P4-03). Idempotent — the first capture wins."""
    from crm.models import Lead
    from intelligence.services import snapshots

    lead = Lead.objects.filter(id=lead_id).select_related("tenant").first()
    if lead is None:
        return None
    snapshots.capture_first_interaction(lead, tenant=getattr(lead, "tenant", None))
    return {"lead_id": lead_id}
