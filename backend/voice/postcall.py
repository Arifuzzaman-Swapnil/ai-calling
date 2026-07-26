"""Post-call CRM update (Part M-6) — reuses the same scoring/CallLog the webhook used."""
import logging

from django.conf import settings
from django.utils import timezone

from crm.models import CallLog, Disposition, Lead
from crm.services.lead_score import score_lead

logger = logging.getLogger(__name__)


def save_call(session):
    """Write the transcript + disposition + lead score after a voice call ends."""
    lead = None
    if session.lead_id:
        from voice import tenancy

        session_tenant = tenancy.resolve_tenant(getattr(session, "tenant_id", None))
        qs = Lead.objects.filter(id=session.lead_id)
        if session_tenant is not None:
            qs = qs.filter(tenant=session_tenant)
        lead = qs.first()
    if not lead:
        return

    transcript = "\n".join(f"{role}: {text}" for role, text in session.transcript)
    # Timed turns for click-to-seek in the recording UI (defensive: timestamps are best-effort).
    _ts = getattr(session, "transcript_ts", None) or []
    transcript_turns = [
        {"role": "caller" if role == "user" else "agent", "text": text,
         "t": _ts[i] if i < len(_ts) else None}
        for i, (role, text) in enumerate(session.transcript)
    ]
    booked = session.appointment_id is not None
    disposition = _derive_disposition(session, lead, booked)
    tenant = getattr(lead, "tenant", None)

    # Reconcile with the dial-time CallLog row instead of creating a duplicate. The provider is
    # carried on the session from the relay `setup` (customParameters). NOTE: Telnyx exposes TWO
    # ids — the REST dial returns `call_control_id` (v3:…) while the ConversationRelay `setup`
    # gives a different `CallSid` — so an exact id match alone would spawn a duplicate. We match
    # the exact id first, else the most recent still-open row for this lead+provider (the dial-
    # time "ongoing" row, which also carries the pre-call script + the real created_at → duration).
    prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
    key = f"{prefix}:{session.call_sid}"
    summary = _ai_summary(session, transcript)
    # Decision trace (Part P2.4): tool events + LLM metadata + the scheduling-preference
    # snapshot the evaluator needs (e.g. excluded-day compliance) + how the call ended.
    llm_meta = dict(getattr(session, "llm_meta", {}) or {})
    trace = {
        "tool_events": list(getattr(session, "tool_events", []) or []),
        "llm": llm_meta,
        "preferences": {
            "excluded_weekdays": list(getattr(session, "excluded_weekdays", []) or []),
            "excluded_dates": list(getattr(session, "excluded_dates", []) or []),
            "preferred_period": getattr(session, "preferred_period", "") or "",
            "caller_timezone": getattr(session, "caller_timezone", "") or "",
        },
        "pending_end": dict(getattr(session, "pending_end", {}) or {}),
        "direction": getattr(session, "direction", "") or "",
    }
    defaults = {
        "tenant": tenant,
        "lead": lead,
        "provider": prefix,
        "call_type": "qualify",
        "status": "ended",
        "disposition": disposition,
        "transcript": transcript,
        "transcript_turns": transcript_turns,
        "summary": summary,
        "trace": trace,
        "prompt_version": llm_meta.get("prompt_version", ""),
        # A/B attribution: the exact AgentPrompt version this call ran on (set in agent.init_session).
        # Read from session.agent_prompt_id (our live path) OR llm_meta["agent_prompt_id"] (the trace
        # copy) — whichever a caller populated — so attribution never silently drops.
        "prompt_id": getattr(session, "agent_prompt_id", None) or llm_meta.get("agent_prompt_id"),
        # Brain attribution (Phase 2 T1.1): stamp what ACTUALLY ran, from the session. Outbound-Telnyx
        # already snapshots this at dial time, but inbound + Twilio have no dial-time CallLog — without
        # this they'd record no brain, leaving holes in the OpenAI-vs-Gemini comparison.
        # brain_selection_source is intentionally NOT overwritten here (the dial-time "why" is kept).
        "brain_provider": getattr(session, "brain_provider", "") or "openai",
        "brain_model": getattr(session, "brain_model", "") or "",
        "voice_runtime": getattr(session, "voice_runtime", "") or "carrier_text",
    }
    call_log = (
        CallLog.objects.filter(retell_call_id=key).first()
        or CallLog.objects.filter(lead=lead, provider=prefix)
                          .exclude(status__in=["ended", "failed"])
                          .order_by("-created_at").first()
    )
    if call_log is None:
        call_log = CallLog.objects.create(retell_call_id=key, **defaults)
    else:
        call_log.retell_call_id = call_log.retell_call_id or key
        # `call_type` is decided BEFORE the call — the retry scheduler dials "follow-up", the
        # relay records "inbound" — and `defaults` carries the placeholder "qualify". Blindly
        # copying it over erased the real value on every reconciled row, which is why
        # call-type reporting and the question set's own call_type filter only ever saw
        # "qualify". Same first-write-wins reasoning as retell_call_id just above.
        preserved = call_log.call_type
        for field, value in defaults.items():
            setattr(call_log, field, value)
        if preserved:
            call_log.call_type = preserved
        call_log.save()

    # Duration + call-minute metering (Part P4): created_at → now.
    now = timezone.now()
    seconds = max(0, int((now - call_log.created_at).total_seconds())) if call_log.created_at else 0
    call_log.duration_seconds = seconds
    call_log.ended_at = now
    call_log.save(update_fields=["duration_seconds", "ended_at"])
    if tenant is not None:
        from tenants import usage

        usage.record(tenant, "call_minutes", round(seconds / 60.0, 2), call_log=call_log,
                     external_ref=f"call_minutes:{call_log.id}")

    # Score from disposition (booking already handled inline by the tool). Statuses that a
    # TOOL set mid-call as the caller's explicit choice — dnc (mark_dnc) and callback
    # (schedule_callback) — are authoritative and must NOT be stomped by the generic
    # post-call scoring (previously a mid-call "stop calling me" got its status flipped
    # back to a sales status right here).
    scored = score_lead(disposition=disposition, collected={})
    lead.urgency_score = scored["urgency_score"]
    if not booked and lead.status not in ("dnc", "callback"):
        lead.status = scored["status"]
    if lead.status not in ("dnc", "callback"):
        lead.next_action = scored["next_action"]
    lead.disposition = disposition
    lead.next_retry_at = None  # the call connected — cancel any pending no-answer retry
    lead.save(update_fields=["urgency_score", "status", "next_action", "disposition",
                             "next_retry_at", "updated_at"])
    _post_call_sms(lead, session, summary, disposition)
    # Call-quality evaluation (Part P2.5) + lead-intelligence extraction (Phase 4, P4-08) —
    # both on a worker, never blocking the teardown path; skipped for test sessions (a
    # sandbox chat isn't a call worth scoring or mining for facts).
    if not getattr(session, "is_test", False):
        try:
            from django.db import transaction as db_transaction

            from crm.tasks import analyze_call_task
            from intelligence.tasks import (
                extract_call_intelligence_task,
                refresh_latest_interaction_task,
            )
            from voice import tenancy

            # P4-04 "update automatically after every call". UNGATED and dispatched first:
            # the snapshot is an aggregate of rows we already hold — mid-call tool writes,
            # appointments, dispositions — so it is not an AI feature and must not ride on
            # enable_ai_scoring or on the extraction LLM succeeding. Extraction refreshes it
            # again afterwards once its facts have landed; refresh_latest is idempotent.
            db_transaction.on_commit(
                lambda: refresh_latest_interaction_task.delay(
                    lead.id, call_log_id=call_log.id, channel="call"))

            # Gate on the tenant's enable_ai_scoring toggle (default on).
            cfg = tenancy.config_for(getattr(call_log, "tenant", None))
            if cfg is None or getattr(cfg, "enable_ai_scoring", True):
                db_transaction.on_commit(lambda: analyze_call_task.delay(call_log.id))
                # Dispatched separately, NOT chained: quality scoring and relationship
                # extraction fail independently, and a flaky extraction must not cost the
                # call its QA score (or vice versa).
                db_transaction.on_commit(
                    lambda: extract_call_intelligence_task.delay(call_log.id))
        except Exception:
            logger.exception("analysis dispatch failed for call %s", call_log.id)

    # Outbound webhook: notify the tenant's registered endpoints the call finished (best-effort).
    try:
        from tenants.webhooks import fire_webhook

        fire_webhook(getattr(call_log, "tenant", None), "call.completed", {
            "call_id": call_log.id,
            "lead_id": getattr(lead, "id", None),
            "disposition": getattr(call_log, "disposition", "") or "",
            "summary": summary or "",
        })
    except Exception:
        logger.exception("webhook dispatch failed for call %s", call_log.id)
    logger.info("Voice call saved for lead %s (disposition=%s)", lead.id, disposition)


def _derive_disposition(session, lead, booked: bool) -> str:
    """The call's real outcome, from end-of-call state (Part P1.12) — previously hardcoded
    to BOOKED-or-QUALIFIED_MANUAL, which made disposition-based routing impossible and
    mislabeled DNC/callback/transfer calls as qualified follow-ups."""
    if booked:
        return Disposition.BOOKED
    if lead.is_dnc:
        return Disposition.DO_NOT_CONTACT
    if (getattr(session, "pending_end", None) or {}).get("reason") == "transfer":
        return Disposition.TRANSFERRED
    if lead.status == "callback" and lead.callback_datetime:
        return Disposition.CALLBACK
    return Disposition.QUALIFIED_MANUAL


def _short(text: str, limit: int = 240) -> str:
    """Trim to ~limit chars at a sentence boundary so the SMS stays short."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    dot = cut.rfind(". ")
    return (cut[:dot + 1] if dot > 40 else cut.rstrip() + "…")


def _post_call_sms(lead, session, summary: str, disposition: str):
    """Post-call SMS routed by the call's actual outcome (Part P1.12) — no more
    unconditional recap. Consent/quota/quiet-hours/provider fallback handled by
    send_sms_task. Best-effort — never breaks save_call.

    Routing: BOOKED → recap with meeting time; CALLBACK → callback-time confirmation;
    QUALIFIED_MANUAL → the existing follow-up template; everything else (DNC, wrong
    number, spam, transferred, not-ready) → NO message: a wrong number must never get a
    sales recap, and a DNC request gets silence, not a goodbye text."""
    try:
        if getattr(session, "is_test", False):
            return
        if not any(role == "user" for role, _ in session.transcript):
            return  # nobody spoke — the no-answer flow covers this
        from crm.models import Appointment, Message
        from crm.tasks import send_sms_task

        if disposition == Disposition.BOOKED:
            kind = Message.Kind.POST_CALL
        elif disposition == Disposition.CALLBACK:
            kind = Message.Kind.CALLBACK_CONFIRM
        elif disposition == Disposition.QUALIFIED_MANUAL:
            kind = Message.Kind.FOLLOWUP
        else:
            logger.info("No post-call SMS for lead %s (disposition=%s)", lead.id, disposition)
            return

        ctx = {"first_name": lead.first_name, "summary": _short(summary)}
        appt = (Appointment.objects.filter(id=session.appointment_id).first()
                if session.appointment_id else None)
        if appt is not None and appt.start_time:
            try:
                from zoneinfo import ZoneInfo

                local = appt.start_time.astimezone(ZoneInfo(appt.timezone or "America/New_York"))
            except Exception:
                local = appt.start_time
            ctx["when"] = local.strftime("%A %b %d, %I:%M %p").replace(" 0", " ")
            ctx["event_type"] = appt.get_event_type_display()
            ctx["meet_link"] = appt.meet_link or ""
        elif kind == Message.Kind.CALLBACK_CONFIRM and lead.callback_datetime:
            try:
                from zoneinfo import ZoneInfo

                from crm.services import scheduling

                tz = scheduling.business_timezone(getattr(lead, "tenant", None))
                local = lead.callback_datetime.astimezone(ZoneInfo(tz))
            except Exception:
                local = lead.callback_datetime
            ctx["when"] = local.strftime("%A %b %d, %I:%M %p").replace(" 0", " ")
        send_sms_task.delay(lead.id, kind, ctx, session.appointment_id)
    except Exception:
        logger.exception("post-call SMS failed for lead %s", lead.id)


def _summary(session) -> str:
    """First assistant line + last few turns as a quick recap (cheap, no extra LLM call)."""
    lines = [t for r, t in session.transcript if r == "assistant"]
    return (lines[0] if lines else "")[:500]


def _collected_answers_block(session) -> str:
    """The call's confirmed question answers, for the summary prompt (P4-16).

    Only ANSWERED rows: a refusal or an unknown is a real outcome for the record, but stating
    it in a CRM note reads as though we captured something. Never raises — a missing block
    just yields the pre-Phase-4 summary.
    """
    try:
        from django.conf import settings

        from crm.models import CallLog
        from intelligence.models import AnswerStatus, CallQuestionAnswer

        prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
        sid = getattr(session, "call_sid", "")
        if not (prefix and sid):
            return ""
        call_log = CallLog.objects.filter(retell_call_id=f"{prefix}:{sid}").only("id").first()
        if call_log is None:
            return ""
        rows = (CallQuestionAnswer.objects
                .filter(call_log=call_log, answer_status=AnswerStatus.ANSWERED)
                .select_related("question")[:15])
        lines = [f"- {r.question.title}: {r.raw_answer or r.normalised_answer}"
                 for r in rows if (r.raw_answer or r.normalised_answer)]
        if not lines:
            return ""
        return "COLLECTED ANSWERS (captured during the call):\n" + "\n".join(lines) + "\n\n"
    except Exception:
        logger.exception("collected-answers block failed for session %s",
                         getattr(session, "call_sid", "?"))
        return ""


def _ai_summary(session, transcript: str) -> str:
    """A proper post-call summary note: what the caller wanted, key answers, outcome,
    and follow-ups — generated with the LLM. Falls back to the agent's own recap
    (send_notification) and then to the first assistant line. Never raises."""
    if not transcript or len(transcript) < 80:
        return getattr(session, "summary", "") or _summary(session)
    try:
        from openai import OpenAI

        from voice import tenancy

        key = tenancy.openai_key()
        if not key:
            raise RuntimeError("no key")
        # P4-16: the answers actually collected are supplied alongside the transcript, so the
        # summary states them rather than re-deriving them from speech. `CallLog.summary` is
        # what the dashboard row and the follow-up SMS show, so an answer missing from here
        # is invisible everywhere the structured note is not rendered.
        collected = _collected_answers_block(session)
        resp = OpenAI(api_key=key).chat.completions.create(
            model=tenancy.openai_model(),
            temperature=0.2,
            messages=[
                {"role": "system", "content": (
                    "Summarize this phone call between an AI real-estate assistant and a lead "
                    "as a CRM note. 3-5 short sentences covering: (1) what the caller wanted, "
                    "(2) key details/answers collected, (3) the outcome (booked/rescheduled/"
                    "callback/no interest), (4) any follow-ups for the team. Plain text only. "
                    "If a COLLECTED ANSWERS block is supplied, state those values as given — "
                    "they were captured and validated during the call, so do not re-infer or "
                    "contradict them."
                )},
                {"role": "user", "content": f"{collected}CALL TRANSCRIPT:\n{transcript[:12000]}"},
            ],
        )
        text = (resp.choices[0].message.content or "").strip()
        if text:
            return text[:2000]
    except Exception:
        logger.exception("AI call summary failed — falling back")
    return getattr(session, "summary", "") or _summary(session)
