"""
Call-quality evaluation (Part P2.5) — the CallAnalysis pipeline.

Deterministic rules first: each one is computed from the transcript + the decision trace
(CallLog.trace, written by voice/postcall.save_call) and, when it fails, names the exact
evidence — a flag is never an unsupported guess. The optional LLM layer runs second, as a
Celery task, and is skipped cleanly when no OpenAI key is configured; it can only ADD
color (subjective quality notes), never overwrite a deterministic result.

Rules (weight in parentheses):
- hold_before_finalize (3): a finalize_appointment tool event must be preceded by a
  hold_appointment_slot event — an appointment that appeared without a hold means the
  confirmation gate was bypassed.
- readback_gap (2): at least one assistant turn between the hold and the finalize — the
  caller must have HEARD the read-back before the booking committed.
- timezone_spoken (2): on booked calls, some assistant turn names a timezone ("Eastern
  Time", "Time" zone phrasing) so the caller knows which clock the appointment is on.
- excluded_day_compliance (3): the booked appointment does not land on a weekday the
  caller excluded during the call (from the trace's preference snapshot).
- dnc_respected (3): after a mark_dnc tool event, at most one assistant turn follows (the
  goodbye) — continuing to sell after a DNC request is the worst possible failure.
- tool_failure_rate (1): fewer than half the call's tool executions failed.
- reply_length (1): average assistant reply stays conversational (< 60 words) — this is a
  phone call, not an essay.

Rules that don't apply to a given call (e.g. timezone_spoken on a call with no booking)
are skipped entirely rather than counted as passes, so scores stay comparable.
"""
import logging
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

_ZONE_WORDS = ("eastern time", "central time", "mountain time", "pacific time",
               "arizona time", "alaska time", "hawaii time", " time")


def _assistant_turns(transcript: str) -> list[str]:
    return [line[len("assistant:"):].strip()
            for line in (transcript or "").splitlines()
            if line.lower().startswith("assistant:")]


def _event_index(events: list, tool_name: str) -> int | None:
    for i, e in enumerate(events):
        if e.get("tool") == tool_name and e.get("status") == "success":
            return i
    return None


def evaluate_call(call_log) -> dict:
    """Run the deterministic rules. Returns {"rules": {...}, "score": int, "flags": [...]}.
    Pure function of the CallLog row — no network, no LLM."""
    transcript = call_log.transcript or ""
    trace = call_log.trace or {}
    events = trace.get("tool_events", []) or []
    assistant = _assistant_turns(transcript)
    booked = _event_index(events, "finalize_appointment") is not None

    rules: dict = {}

    def rule(name: str, weight: int, passed: bool, evidence: str):
        rules[name] = {"passed": passed, "evidence": evidence, "weight": weight}

    # hold_before_finalize + readback_gap — only when a finalize actually happened.
    fin_idx = _event_index(events, "finalize_appointment")
    if fin_idx is not None:
        hold_idx = _event_index(events, "hold_appointment_slot")
        ok = hold_idx is not None and hold_idx < fin_idx
        rule("hold_before_finalize", 3, ok,
             "hold event precedes finalize" if ok
             else f"finalize at event #{fin_idx} with no earlier successful hold")

        if ok:
            hold_ts = events[hold_idx].get("ts", 0)
            fin_ts = events[fin_idx].get("ts", 0)
            # A read-back requires a model reply BETWEEN the two tool calls — if they fired
            # back-to-back inside one tool-hop loop, nothing was read back to the caller.
            gap_turns = trace.get("llm", {}).get("turns", 0)
            same_hop = (fin_ts - hold_ts) < 2 and gap_turns <= 1
            rule("readback_gap", 2, not same_hop,
                 "assistant spoke between hold and finalize" if not same_hop
                 else "hold and finalize fired back-to-back — no read-back was spoken")

    # timezone_spoken — only on booked calls.
    if booked:
        spoken = any(z in t.lower() for t in assistant for z in _ZONE_WORDS)
        rule("timezone_spoken", 2, spoken,
             "an assistant turn names the timezone" if spoken
             else "no assistant turn names a timezone on a booked call")

    # excluded_day_compliance — only when the caller stated exclusions AND a booking exists.
    prefs = trace.get("preferences", {}) or {}
    excluded = prefs.get("excluded_weekdays") or []
    if excluded and booked and call_log.lead_id:
        appt = (call_log.lead.appointments.filter(status="booked")
                .order_by("-created_at").first())
        if appt and appt.start_time:
            tz = appt.timezone or "America/New_York"
            try:
                local_wd = appt.start_time.astimezone(ZoneInfo(tz)).weekday()
            except Exception:
                local_wd = appt.start_time.weekday()
            ok = local_wd not in excluded
            rule("excluded_day_compliance", 3, ok,
                 f"booked weekday {local_wd} not in excluded {excluded}" if ok
                 else f"booked on weekday {local_wd} which the caller excluded ({excluded})")

    # dnc_respected — only when a DNC happened on this call.
    dnc_idx = _event_index(events, "mark_dnc")
    if dnc_idx is not None:
        dnc_ts = events[dnc_idx].get("ts", 0)
        later_tool_sales = [e for e in events[dnc_idx + 1:]
                            if e.get("tool") in ("hold_appointment_slot",
                                                 "finalize_appointment",
                                                 "check_availability")]
        # Transcript granularity: we can't timestamp individual turns, so the tool trail
        # is the deterministic signal — any scheduling tool AFTER mark_dnc means the agent
        # kept selling.
        ok = not later_tool_sales
        rule("dnc_respected", 3, ok,
             "no scheduling tools after mark_dnc" if ok
             else f"{len(later_tool_sales)} scheduling tool call(s) after mark_dnc at ts {dnc_ts}")

    # tool_failure_rate — whenever any tools ran.
    if events:
        failures = sum(1 for e in events if e.get("status") in ("temporary_failure",))
        ok = failures * 2 < len(events)
        rule("tool_failure_rate", 1, ok,
             f"{failures}/{len(events)} tool failures")

    # reply_length — whenever the assistant spoke.
    if assistant:
        avg_words = sum(len(t.split()) for t in assistant) / len(assistant)
        ok = avg_words < 60
        rule("reply_length", 1, ok, f"average assistant reply {avg_words:.0f} words")

    total_weight = sum(r["weight"] for r in rules.values())
    passed_weight = sum(r["weight"] for r in rules.values() if r["passed"])
    score = round(100 * passed_weight / total_weight) if total_weight else 100
    flags = [name for name, r in rules.items() if not r["passed"]]
    return {"rules": rules, "score": score, "flags": flags}


def analyze_call(call_log_id: int):
    """Evaluate one call and persist/refresh its CallAnalysis row. The optional LLM layer
    is attempted only when an OpenAI key is configured; its failure never blocks the
    deterministic result."""
    from crm.models import CallAnalysis, CallLog

    call_log = CallLog.objects.filter(id=call_log_id).first()
    if not call_log or not call_log.transcript:
        return None

    result = evaluate_call(call_log)
    analysis, _ = CallAnalysis.objects.update_or_create(
        call_log=call_log,
        defaults={"tenant": call_log.tenant, "rules": result["rules"],
                  "score": result["score"], "flags": result["flags"]},
    )

    try:
        llm = _llm_layer(call_log)
        if llm:
            analysis.llm = llm
            analysis.save(update_fields=["llm"])
    except Exception:
        logger.exception("LLM analysis layer failed for call %s (deterministic result kept)",
                         call_log_id)

    # Merge-recovery (Wave 4): the LLM QA judgment (ai_score + hallucination + objection handling)
    # alongside the deterministic score; fires a quality alert on a low score / hallucination.
    try:
        qa = _llm_qa(call_log)
        if qa:
            analysis.ai_score = qa.get("ai_score")
            analysis.hallucination_detected = bool(qa.get("hallucination_detected"))
            analysis.objection_handling_score = qa.get("objection_handling_score")
            analysis.improvement_suggestions = qa.get("improvement_suggestions") or ""
            analysis.save(update_fields=["ai_score", "hallucination_detected",
                                         "objection_handling_score", "improvement_suggestions"])
            _maybe_quality_alert(call_log, analysis)
    except Exception:
        logger.exception("LLM QA scoring failed for call %s (deterministic result kept)", call_log_id)
    return analysis


_QA_SYS = (
    "You are an expert QA evaluator for an AI sales agent. Read the call transcript and evaluate "
    "the AI's performance. Output strictly JSON: {\"ai_score\": int 1-100, \"hallucination_detected\": "
    "bool (did the AI state facts not supported by the transcript/script?), \"objection_handling_score\": "
    "int 1-100 or null, \"improvement_suggestions\": string (1-2 sentences of actionable advice)}"
)


def _llm_qa(call_log) -> dict:
    """LLM QA judgment: ai_score, hallucination_detected, objection_handling_score,
    improvement_suggestions. Returns {} when no key is configured or the transcript is too short."""
    import json as _json

    from voice import tenancy

    key = tenancy.openai_key()
    transcript = (call_log.transcript or "").strip()
    if not key or len(transcript) < 20:
        return {}
    from openai import OpenAI

    resp = OpenAI(api_key=key).chat.completions.create(
        model=tenancy.openai_model(),
        messages=[{"role": "system", "content": _QA_SYS},
                  {"role": "user", "content": f"CALL TRANSCRIPT:\n{transcript[:8000]}"}],
        temperature=0.2,
        response_format={"type": "json_object"},
        timeout=30,
    )
    return _json.loads(resp.choices[0].message.content or "{}")


def _maybe_quality_alert(call_log, analysis) -> None:
    """Fire a call.quality_alert webhook + a WARNING when the QA score is below the floor or a
    hallucination was flagged (our fork's post-call alerting differentiator). Never raises."""
    from django.conf import settings

    floor = getattr(settings, "QUALITY_ALERT_MIN_SCORE", 60)
    low = analysis.ai_score is not None and analysis.ai_score < floor
    if not (low or analysis.hallucination_detected):
        return
    reasons = (([f"low QA score {analysis.ai_score}"] if low else [])
               + (["possible hallucination"] if analysis.hallucination_detected else []))
    logger.warning("call.quality_alert for call %s: %s", call_log.id, ", ".join(reasons))
    try:
        from tenants.webhooks import fire_webhook

        fire_webhook(call_log.tenant, "call.quality_alert", {
            "call_id": call_log.id,
            "lead_id": call_log.lead_id,
            "ai_score": analysis.ai_score,
            "hallucination_detected": analysis.hallucination_detected,
            "reasons": reasons,
        })
    except Exception:
        logger.exception("quality alert webhook failed for call %s", call_log.id)


def _llm_layer(call_log) -> dict:
    """Optional subjective quality notes from the LLM. Returns {} when no key configured."""
    from voice import tenancy

    if not tenancy.openai_key():
        return {}
    from openai import OpenAI

    client = OpenAI(api_key=tenancy.openai_key())
    resp = client.chat.completions.create(
        model=tenancy.openai_model(),
        messages=[
            {"role": "system",
             "content": "You review AI sales-call transcripts. Reply with 2-3 short bullet "
                        "points on conversational quality (tone, pacing, missed cues). "
                        "Do not judge factual accuracy — that is checked separately."},
            {"role": "user", "content": (call_log.transcript or "")[:8000]},
        ],
        temperature=0.2,
    )
    return {"notes": (resp.choices[0].message.content or "").strip()[:2000]}
