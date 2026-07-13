"""
Post-call AI analysis (Quality Center).
Runs after a call completes, extracting QA scores + hallucinations and the structured lead fields.
Dispatched via `run_call_analysis()` — a Celery task when a worker is running, otherwise a daemon
thread (so it never blocks the call-teardown path) since Celery is optional in this deployment.
"""
import json
import logging
from celery import shared_task

from crm.models import CallLog, CallAnalysis
from voice.tenancy import openai_key, openai_model, config_for

logger = logging.getLogger(__name__)


def run_call_analysis(call_log_id: int, *, extract: bool = False) -> None:
    """Fire post-call scoring (+ optional deep lead extraction) OFF the critical path.

    With Celery disabled (CELERY_TASK_ALWAYS_EAGER=True), `.delay()` would run the OpenAI calls
    SYNCHRONOUSLY inside `postcall.save_call`, adding ~4-6s to the WebSocket teardown. So we run
    them in a daemon thread instead — same pattern as `crm.tasks.notify_booking`. With a real
    worker, we enqueue normally. The per-tenant `enable_ai_scoring` gate lives inside each task."""
    from django.conf import settings

    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        import threading
        threading.Thread(target=_analysis_worker, args=(call_log_id, extract),
                         name=f"call-analysis-{call_log_id}", daemon=True).start()
    else:
        analyze_call_quality.delay(call_log_id)
        if extract:
            extract_lead_fields.delay(call_log_id)


def _maybe_quality_alert(call_log, data: dict) -> None:
    """Proactively flag a bad call so the team doesn't have to open every lead: fire a
    `call.quality_alert` webhook + a tenant-tagged WARNING (surfaced on the Logs page) when the QA
    score is below the threshold or a hallucination was detected. Never raises."""
    from django.conf import settings

    score = data.get("ai_score")
    hallucination = bool(data.get("hallucination_detected"))
    min_score = getattr(settings, "QUALITY_ALERT_MIN_SCORE", 50)
    low = isinstance(score, (int, float)) and score < min_score
    if not (low or hallucination):
        return

    tenant = call_log.tenant
    reasons = ([f"low QA score {score}"] if low else []) + (["possible hallucination"] if hallucination else [])
    reason = " + ".join(reasons)
    try:
        from tenants.logctx import set_current_tenant_id
        if tenant is not None:
            set_current_tenant_id(tenant.id)  # so this warning is attributed on the Logs page
        logger.warning("Call quality alert — call %s (lead %s): %s. %s",
                       call_log.id, call_log.lead_id, reason,
                       data.get("improvement_suggestions") or "")
    except Exception:
        pass
    try:
        from tenants.webhooks import fire_webhook
        if tenant is not None:
            fire_webhook(tenant, "call.quality_alert", {
                "call_id": call_log.id,
                "lead_id": call_log.lead_id,
                "ai_score": score,
                "hallucination_detected": hallucination,
                "reason": reason,
                "improvement_suggestions": data.get("improvement_suggestions") or "",
            })
    except Exception:
        logger.exception("quality-alert webhook failed for call %s", call_log.id)


def _analysis_worker(call_log_id: int, extract: bool) -> None:
    from django.db import connection
    try:
        analyze_call_quality.apply(args=[call_log_id])
        if extract:
            extract_lead_fields.apply(args=[call_log_id])
    except Exception:
        logger.exception("call-analysis worker failed for call %s", call_log_id)
    finally:
        connection.close()  # release this thread's DB connection so it isn't leaked

_EVAL_SYS = (
    "You are an expert QA evaluator for an AI sales agent. "
    "Read the call transcript and evaluate the AI's performance. "
    "Output strictly JSON matching this schema: "
    "{"
    " 'ai_score': int (1-100), "
    " 'hallucination_detected': bool (did the AI make up facts not in the transcript/script?), "
    " 'objection_handling_score': int (1-100, if applicable, else null), "
    " 'improvement_suggestions': string (1-2 sentences of actionable advice)"
    "}"
)

@shared_task(bind=True, max_retries=3)
def analyze_call_quality(self, call_log_id: int):
    try:
        call_log = CallLog.objects.select_related('tenant').get(id=call_log_id)
        
        # Check if already analyzed
        if hasattr(call_log, 'analysis') and call_log.analysis:
            return "Already analyzed"
            
        tenant = call_log.tenant
        cfg = config_for(tenant)
        if cfg and not getattr(cfg, 'enable_ai_scoring', False):
            return "AI scoring disabled for tenant"
            
        transcript = call_log.transcript
        if not transcript or len(transcript.strip()) < 20:
            return "Transcript too short"
            
        from openai import OpenAI
        key = openai_key()
        if not key:
            logger.warning("OPENAI_API_KEY not configured, skipping AI scoring.")
            return "No OpenAI key"
            
        client = OpenAI(api_key=key)
        
        user_prompt = f"CALL TRANSCRIPT:\n{transcript}"
        
        resp = client.chat.completions.create(
            model=openai_model(),
            messages=[{"role": "system", "content": _EVAL_SYS}, {"role": "user", "content": user_prompt}],
            temperature=0.2,
            response_format={"type": "json_object"},
            timeout=30,
        )
        data = json.loads(resp.choices[0].message.content or "{}")
        
        CallAnalysis.objects.create(
            call_log=call_log,
            ai_score=data.get("ai_score"),
            hallucination_detected=bool(data.get("hallucination_detected")),
            objection_handling_score=data.get("objection_handling_score"),
            improvement_suggestions=str(data.get("improvement_suggestions") or "")
        )
        _maybe_quality_alert(call_log, data)
        return "Success"
        
    except CallLog.DoesNotExist:
        return "CallLog not found"
    except Exception as exc:
        logger.exception("AI Call Scoring failed for call %s", call_log_id)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 10)


# ─────────────────────── deep lead extraction (Phase 5) ───────────────────────
# Reads the finished transcript and pulls the STRUCTURED business fields (budget,
# timeline, property type, financing/pre-approval) that the rule-based path can't.
# Fills the Lead qualification panel and feeds score_lead the `collected` dict that
# the realtime/relay flow otherwise never produces (fixes postcall.py score_lead({})).
_EXTRACT_SYS = (
    "You extract structured real-estate lead-qualification data from a phone-call transcript "
    "between an AI assistant and a prospective buyer/seller. "
    "Output STRICTLY JSON matching this schema; use null (numbers) or \"\" (strings) when the "
    "caller did not clearly state a value — never guess: "
    "{"
    " \"target_locations\": string (areas/neighborhoods/cities they want, comma-separated), "
    " \"property_type\": string (e.g. 'single-family', '3-bed condo', 'multi-family'), "
    " \"budget_min\": integer|null (USD), "
    " \"budget_max\": integer|null (USD), "
    " \"timeline\": string (when they want to move/buy, e.g. 'ASAP', '3-6 months', 'this year'), "
    " \"financing_status\": string (pre-approval/financing, e.g. 'pre-approved', 'needs lender', 'cash'), "
    " \"appointment_interest\": string ('yes'/'no'/'')"
    "}"
)


@shared_task(bind=True, max_retries=3)
def extract_lead_fields(self, call_log_id: int):
    """Extract structured qualification fields from the transcript, write them to the Lead,
    and re-run scoring with the real signals. Gated on the same enable_ai_scoring flag as QA."""
    try:
        call_log = CallLog.objects.select_related("tenant", "lead").get(id=call_log_id)
        lead = call_log.lead
        if not lead:
            return "No lead on call"

        cfg = config_for(call_log.tenant)
        if cfg and not getattr(cfg, "enable_ai_scoring", False):
            return "AI extraction disabled for tenant"

        transcript = call_log.transcript
        if not transcript or len(transcript.strip()) < 40:
            return "Transcript too short"

        from openai import OpenAI
        key = openai_key()
        if not key:
            logger.warning("OPENAI_API_KEY not configured, skipping lead extraction.")
            return "No OpenAI key"

        client = OpenAI(api_key=key)
        resp = client.chat.completions.create(
            model=openai_model(),
            messages=[
                {"role": "system", "content": _EXTRACT_SYS},
                {"role": "user", "content": f"CALL TRANSCRIPT:\n{transcript[:12000]}"},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
            timeout=30,
        )
        data = json.loads(resp.choices[0].message.content or "{}")

        # Merge non-empty extracted values into the call's raw structured store.
        clean = {k: v for k, v in data.items() if v not in (None, "")}
        call_log.collected_fields = {**(call_log.collected_fields or {}), **clean}
        call_log.save(update_fields=["collected_fields"])

        # Apply to the Lead (non-empty only) and re-score with the real signals — this is what
        # corrects the empty-collected scoring the realtime/relay post-call path produced.
        # Re-read + lock the row inside a transaction so this write (issued seconds after the
        # LLM call) can't clobber a concurrent human edit, and scope the UPDATE to owned fields.
        from django.db import transaction

        from crm.models import Lead
        from crm.services.extract import apply_collected_to_lead
        from crm.services.lead_score import score_lead

        with transaction.atomic():
            lead = Lead.objects.select_for_update().get(id=lead.id)
            apply_collected_to_lead(lead, data)
            scored = score_lead(disposition=call_log.disposition or "", collected=data)
            lead.urgency_score = scored["urgency_score"]
            lead.status = scored["status"]
            lead.next_action = scored["next_action"]
            lead.save(update_fields=[
                "urgency_score", "status", "next_action",
                "target_locations", "property_type", "timeline",
                "financing_status", "budget_min", "budget_max", "updated_at",
            ])
        return "Success"

    except CallLog.DoesNotExist:
        return "CallLog not found"
    except Exception as exc:
        logger.exception("Lead field extraction failed for call %s", call_log_id)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 10)
