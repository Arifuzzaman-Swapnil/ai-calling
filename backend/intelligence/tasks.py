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
    from intelligence.services.extraction import extract_for_call

    call_log = CallLog.objects.filter(id=call_log_id).select_related("lead", "tenant").first()
    if call_log is None:
        logger.warning("extract_call_intelligence_task: call %s not found", call_log_id)
        return None
    result = extract_for_call(call_log)
    return {
        "call_id": call_log_id,
        "facts": sum(len(result.get(k) or []) for k in
                     ("verified_facts", "preferences", "objections",
                      "lead_commitments", "business_commitments")),
    }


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
