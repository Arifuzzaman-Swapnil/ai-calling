"""
Post-call AI analysis (Quality Center).
Runs asynchronously via Celery after a call completes, extracting QA scores and hallucinations.
"""
import json
import logging
from celery import shared_task

from crm.models import CallLog, CallAnalysis
from voice.tenancy import openai_key, openai_model, config_for

logger = logging.getLogger(__name__)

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
        return "Success"
        
    except CallLog.DoesNotExist:
        return "CallLog not found"
    except Exception as exc:
        logger.exception("AI Call Scoring failed for call %s", call_log_id)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 10)
