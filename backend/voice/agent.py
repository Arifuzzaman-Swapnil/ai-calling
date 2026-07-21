"""
The voice agent "brain": OpenAI chat-completions with tool-calling, driven by our
real-estate system prompt. Sync (run from the async WS server via a threadpool).
"""
import json
import logging
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone as djtz

from crm.models import Lead
from voice import tenancy, tools

logger = logging.getLogger(__name__)

_PROMPT_PATH = Path(settings.BASE_DIR) / "knowledge" / "agent_prompt_realestate.md"
_MAX_TOOL_HOPS = 5


@lru_cache(maxsize=1)
def _default_prompt() -> str:
    try:
        return _PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return "You are Hailey, a friendly real estate scheduling assistant for Jahid Khan."


def _base_prompt(tenant=None, prompt_obj=None) -> str:
    """Base agent prompt. Precedence: an explicit AgentPrompt version (prompt A/B, chosen by
    voice.tenancy.active_prompt), else the tenant's TenantConfig.agent_prompt, else the bundled
    default. `prompt_obj` is passed by the caller (system_prompt for live calls, the eval
    harness for a pinned run) so this stays a pure resolver."""
    if prompt_obj is not None and getattr(prompt_obj, "content", ""):
        return prompt_obj.content
    cfg = tenancy.config_for(tenant)
    if cfg and cfg.agent_prompt:
        return cfg.agent_prompt
    return _default_prompt()


def _client():
    from django.conf import settings
    from openai import OpenAI

    key = tenancy.openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not configured")
    # Explicit dependency timeout/retry strategy (Phase 2, 2K): a live-call turn must fail
    # fast and recover conversationally, not hang the websocket on a wedged upstream.
    return OpenAI(api_key=key,
                  timeout=settings.VOICE.get("OPENAI_TIMEOUT", 30),
                  max_retries=settings.VOICE.get("OPENAI_MAX_RETRIES", 1))


def _tz_for(tenant) -> str:
    cfg = tenancy.config_for(tenant)
    return (cfg.timezone if cfg and cfg.timezone else settings.TIME_ZONE) or "America/New_York"


def _substitutions(lead: Lead | None, tenant) -> dict:
    """Concrete values for the {{...}} placeholders in the prompt template."""
    cfg = tenancy.config_for(tenant)
    transfer_default = (cfg.transfer_number if cfg and cfg.transfer_number
                        else settings.TRANSFER_NUMBER_DEFAULT)
    return {
        "name": (lead.first_name if lead and lead.first_name else "there"),
        "first_name": (lead.first_name if lead and lead.first_name else "there"),
        "service_interest": (lead.get_service_interest_display()
                             if lead and lead.service_interest else "your inquiry"),
        "email": (lead.email if lead and lead.email else "your email on file"),
        "phone": (lead.phone if lead and lead.phone else "your number"),
        "business_name": (cfg.business_name if cfg and cfg.business_name else "our team"),
        "agent_name": (cfg.agent_name if cfg and cfg.agent_name else "Hailey"),
        "transfer_number_default": transfer_default,
        "transfer_number_fallback": settings.TRANSFER_NUMBER_FALLBACK,
    }


def _render(template: str, subs: dict) -> str:
    """Replace {{key}} placeholders; leave unknown ones blank rather than literal."""
    import re

    return re.sub(r"\{\{\s*([a-z_]+)\s*\}\}", lambda m: str(subs.get(m.group(1), "")), template)


def _next_slots_line(lead, tenant, tz) -> str:
    """Real upcoming openings (business hours + buffer aware) for the agent to offer."""
    try:
        from api.views import _event_type_for_lead
        from crm.services import scheduling

        event_type = _event_type_for_lead(lead)
        now = djtz.now()
        slots = scheduling.get_slots(event_type, tz, now, now + timedelta(days=14), limit=3,
                                     tenant=tenant)
        if slots:
            pretty = ", ".join(f"{s.strftime('%a %b %d at %I:%M %p').replace(' 0', ' ')} {s.strftime('%Z')}"
                               for s in slots)
            return f"- The next real openings are: {pretty}. Offer these (or call check_availability for more)."
    except Exception:
        logger.exception("next-slot injection failed")
    return "- Call check_availability to find real openings before proposing a time."


def _date_context(lead, tenant) -> str:
    """Inject a real dated calendar + openings so the model never miscomputes a weekday.
    The calendar is in the BUSINESS timezone (all appointments are booked in it); when the
    caller's own timezone differs, their local 'now' is stated too so 'today'/'tomorrow'
    from the caller's mouth is not resolved a day off."""
    tz = _tz_for(tenant)
    now = djtz.now().astimezone(ZoneInfo(tz))
    rows = []
    for i in range(14):
        d = now + timedelta(days=i)
        tag = " (today)" if i == 0 else " (tomorrow)" if i == 1 else ""
        rows.append(f"  - {d.strftime('%A %Y-%m-%d')}{tag}")  # e.g. "Thursday 2026-06-25"
    calendar = "\n".join(rows)

    caller_line = ""
    lead_tz = (getattr(lead, "timezone", "") or "") if lead is not None else ""
    if lead_tz and lead_tz != tz:
        try:
            caller_now = djtz.now().astimezone(ZoneInfo(lead_tz))
            caller_line = (
                f"- The CALLER is in {lead_tz}: for them it is currently "
                f"{caller_now.strftime('%A, %B %d, %I:%M %p')}. Their \"today\"/\"tomorrow\" may be a "
                f"DIFFERENT date than the business calendar below — always confirm the concrete "
                f"date, and state appointment times in {tz} plus their local equivalent.\n"
            )
        except Exception:
            caller_line = ""

    return (
        f"## Date & time reference — business timezone: {tz} (all appointments are in this zone)\n"
        f"- Right now it is {now.strftime('%A, %B %d, %Y, %I:%M %p')} ({tz}).\n"
        f"{caller_line}"
        f"- Use ONLY these exact weekday↔date pairs. NEVER work out a day of the week yourself:\n"
        f"{calendar}\n"
        f"{_next_slots_line(lead, tenant, tz)}\n"
        f"- \"next <weekday>\" means that weekday of NEXT week — the SECOND matching row in the list "
        f"(e.g. if today is Wednesday and Friday appears twice, \"next Friday\" is the later one). "
        f"ALWAYS repeat the full date back to confirm: \"that's Friday, July 17th — is that right?\"\n"
        f"- When the caller says \"today\", \"tomorrow\", or a weekday, look it up in the list above to "
        f"get the concrete YYYY-MM-DD and always state the matching day name from the list (do not "
        f"guess). NEVER output a literal placeholder like {{{{tomorrow_date}}}}. Always call "
        f"check_availability to confirm a real opening before booking."
    )


def _script_context(script: dict | None) -> str:
    """Render the pre-call AI Q&A script (voice/script.py) into prompt guidance, if present."""
    if not script:
        return ""
    lines = ["## Call plan for this lead (generated for this call — follow it, but adapt naturally)"]
    if script.get("opening"):
        lines.append(f"- Opening idea: {script['opening']}")
    for g in (script.get("goals") or [])[:6]:
        lines.append(f"- Goal: {g}")
    questions = [q for q in (script.get("questions") or []) if q][:8]
    if questions:
        lines.append("- Work these questions in as the conversation allows:")
        lines.extend(f"  - {q}" for q in questions)
    objections = (script.get("objections") or [])[:6]
    if objections:
        lines.append("- If the caller pushes back, respond to the point (still NO legal/tax/financial advice):")
        for o in objections:
            if isinstance(o, dict):
                lines.append(f"  - If they say \"{o.get('trigger', '')}\": {o.get('response', '')}")
            elif o:
                lines.append(f"  - {o}")
    for tp in (script.get("talking_points") or [])[:6]:
        lines.append(f"- Talking point: {tp}")
    return "\n".join(lines)


def _kb_facts(tenant, limit_chars: int = 3200) -> str:
    """Approved KB facts to inline in the prompt. Bypasses similarity scoring (a broad query can fall
    below min_score) — for a small KB we just include the curated FAQ/compliance chunks directly so
    the agent can always answer service-area / services / contact questions."""
    if tenant is None:
        return ""
    try:
        from crm.models import KnowledgeChunk

        # Only the curated FAQ chunks — NOT compliance guardrails, and NOT noisy website crawl text
        # (SPA sites yield near-empty chunks). Core facts also live in the prompt's "About" block.
        qs = KnowledgeChunk.objects.filter(tenant=tenant)
        rows = list(qs.filter(source="faq.md").values_list("text", flat=True))
        out, total = [], 0
        for txt in rows:
            t = (txt or "").strip()
            if not t:
                continue
            out.append(t)
            total += len(t)
            if total >= limit_chars:
                break
        return "\n\n".join(out)[:limit_chars]
    except Exception:
        logger.exception("kb facts injection failed")
        return ""


def _history_context(lead) -> str:
    """Returning-caller memory: last call summary + upcoming appointment, so the agent
    recognizes the caller by name and can reference / reschedule their booking."""
    if lead is None or not lead.pk:
        return ""
    lines = []
    try:
        from django.utils import timezone as _tz

        last = (lead.calls.exclude(transcript="").order_by("-created_at").first()
                or lead.calls.order_by("-created_at").first())
        if last is not None and (last.summary or last.disposition):
            when = last.created_at.strftime("%b %d") if last.created_at else ""
            lines.append(f"- Last call ({when}): {last.summary or last.get_disposition_display()}"[:400])
        appt = (lead.appointments.filter(status="booked", start_time__gte=_tz.now())
                .order_by("start_time").first())
        if appt is not None:
            tz = ZoneInfo(appt.timezone or "America/New_York")
            local = appt.start_time.astimezone(tz)
            lines.append(
                f"- UPCOMING appointment: {appt.get_event_type_display()} on "
                f"{local.strftime('%A %B %d at %I:%M %p').replace(' 0', ' ')} "
                f"(they can reschedule it — use the reschedule_appointment tool)."
            )
    except Exception:
        logger.exception("history context failed")
    if not lines:
        return ""
    return ("## Returning caller — known history (greet them warmly BY NAME; reference this "
            "naturally, don't re-qualify from scratch)\n" + "\n".join(lines))


def _direction_context(direction: str) -> str:
    """Who called whom — decides the conversation flow. Without this the model can slip
    into receptionist mode ('how can I help you today?') on a call WE placed."""
    if direction == "inbound":
        return (
            "## THIS IS AN INBOUND CALL — the customer called US.\n"
            "Follow the INCOMING CALL FLOW: greet warmly, find out what they need, and help."
        )
    return (
        "## THIS IS AN OUTBOUND CALL — YOU placed this call; the customer did NOT call you.\n"
        "- NEVER ask \"how can I help you?\" / \"how can I assist you today?\" — that is for "
        "inbound calls only. YOU know exactly why you're calling.\n"
        "- YOU lead the conversation: state why you're calling (their real estate inquiry), "
        "confirm their interest, and steer every turn toward booking the consultation "
        "(follow the OUTGOING CALL FLOW).\n"
        "- If the caller says something generic (\"hello\", \"yeah\", \"okay\"), do not stall — "
        "restate your purpose in one short sentence and ask ONE concrete scheduling question, "
        "e.g. \"I'm calling to set up your free consultation with Jahid — would later this week "
        "or early next week suit you better?\""
    )


def system_prompt(lead: Lead | None, tenant=None, script: dict | None = None,
                  direction: str = "outbound", prompt_obj=None) -> str:
    """Rendered prompt: placeholders substituted + concrete date context + caller context.

    `prompt_obj` is the AgentPrompt version chosen for this call (prompt A/B); when None the
    base falls back to TenantConfig.agent_prompt then the bundled default."""
    subs = _substitutions(lead, tenant)
    base = _render(_base_prompt(tenant, prompt_obj), subs)

    ctx = ["", _direction_context(direction), "", _date_context(lead, tenant), "",
           "## Known caller context (use naturally; phone is the identifier)"]
    if lead:
        ctx.append(f"- name: {lead.full_name or '(unknown — ask for it)'}")
        ctx.append(f"- phone: {lead.phone or '(unknown)'}")
        ctx.append(f"- email: {lead.email or '(unknown)'}")
        ctx.append(f"- service interest: {lead.get_service_interest_display() if lead.service_interest else '(unknown — ask)'}")
    else:
        ctx.append("- (no caller record yet — greet warmly and ask for their name and what they need)")
    history_block = _history_context(lead)
    if history_block:
        ctx.append("")
        ctx.append(history_block)
    script_block = _script_context(script)
    if script_block:
        ctx.append("")
        ctx.append(script_block)
    ctx.append("")
    # Inline the approved KB facts so the agent answers common questions DIRECTLY — gpt-4o-mini is
    # unreliable at proactively calling lookup_info, and a broad RAG query can fall below min-score.
    facts = _kb_facts(tenant)
    if facts:
        ctx.append("## Approved facts about the business — state these DIRECTLY and warmly when asked "
                   "(do NOT say you don't know if the answer is here):")
        ctx.append(facts)
        ctx.append("")
    ctx.append("Speak in short, clear, natural spoken sentences — one idea per sentence (this is a "
               "phone call). Never invent availability; use the scheduling tools.")
    ctx.append("For factual questions, answer from the Approved facts above. If something isn't "
               "covered there, call `lookup_info` and answer only from what it returns. Give NO "
               "legal, tax, mortgage, valuation, or price advice; offer to have the team confirm.")
    return base + "\n" + "\n".join(ctx)


def _resolve_call_script(session, lead) -> dict:
    """The Q&A script to drive this call: the snapshot on the active CallLog (set at dial
    time), else the lead's editable draft, else none. Never raises."""
    try:
        prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
        sid = getattr(session, "call_sid", "")
        if prefix and sid:
            from crm.models import CallLog
            cl = (CallLog.objects
                  .filter(retell_call_id=f"{prefix}:{sid}")
                  .only("script").first())
            if cl and cl.script:
                return cl.script
        if lead and getattr(lead, "call_script", None):
            return lead.call_script
    except Exception:
        logger.exception("call-script resolution failed")
    return {}


def init_session(session):
    """Seed the OpenAI message list with the system prompt for this call's lead."""
    import hashlib

    tenant = tenancy.resolve_tenant(getattr(session, "tenant_id", None))
    lead = tools.get_lead(session)
    script = _resolve_call_script(session, lead)
    if hasattr(session, "script"):
        session.script = script
    # Prompt A/B: pick the tenant's live AgentPrompt version for THIS call (weighted among the
    # active pool, or None to fall back). Selected once here so the rendered prompt and the
    # stamped version can't disagree.
    prompt_obj = tenancy.active_prompt(tenant)
    prompt = system_prompt(lead, tenant, script=script,
                           direction=getattr(session, "direction", "") or "outbound",
                           prompt_obj=prompt_obj)
    session.messages = [{"role": "system", "content": prompt}]
    # Decision trace (Part P2.4): tie the call to the exact prompt text that was live, and to
    # the AgentPrompt version id (stamped onto CallLog.prompt by postcall.save_call → the
    # per-version live report in tenants.prompt_views.prompt_report).
    if hasattr(session, "llm_meta"):
        session.llm_meta["prompt_version"] = hashlib.sha256(prompt.encode()).hexdigest()[:12]
        session.llm_meta["agent_prompt_id"] = prompt_obj.id if prompt_obj else None


def _meter_tokens(session, resp):
    """Best-effort LLM token metering (Part P4). Skips test sessions and errors."""
    if getattr(session, "is_test", False) or not getattr(session, "tenant_id", None):
        return
    try:
        total = getattr(getattr(resp, "usage", None), "total_tokens", 0) or 0
        if not total:
            return
        from tenants import usage
        from voice import tenancy

        tenant = tenancy.resolve_tenant(session.tenant_id)
        if tenant:
            usage.record(tenant, "llm_tokens", total)
    except Exception:
        pass


def respond(session, user_text: str) -> str:
    """One conversational turn: feed user text, run any tool calls, return assistant speech."""
    if not session.messages:
        init_session(session)

    session.messages.append({"role": "user", "content": user_text})
    session.transcript.append(("user", user_text))

    client = _client()
    model = tenancy.openai_model()
    meta = getattr(session, "llm_meta", None)
    if meta is not None:
        meta["model"] = model

    for _ in range(_MAX_TOOL_HOPS):
        import time as _time

        _t0 = _time.monotonic()
        resp = client.chat.completions.create(
            model=model,
            messages=session.messages,
            tools=tools.OPENAI_TOOLS,
            temperature=0.5,
        )
        if meta is not None:
            meta["turns"] = meta.get("turns", 0) + 1
            meta["llm_latency_ms_total"] = (meta.get("llm_latency_ms_total", 0)
                                            + int((_time.monotonic() - _t0) * 1000))
        _meter_tokens(session, resp)
        msg = resp.choices[0].message

        if msg.tool_calls:
            # Record the assistant's tool-call turn, then run each tool.
            session.messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = tools.run_tool(session, tc.function.name, args, tool_call_id=tc.id)
                session.messages.append({
                    "role": "tool", "tool_call_id": tc.id, "content": result,
                })
            continue  # let the model speak using the tool results

        text = (msg.content or "").strip()
        if not text:
            # No speakable content (e.g. whitespace-only / a dropped tool result). Re-prompt
            # briefly rather than send an empty token to TTS (which dead-airs the call).
            text = "Sorry, I didn't catch that — could you say that again?"
        session.messages.append({"role": "assistant", "content": text})
        session.transcript.append(("assistant", text))
        return text

    fallback = "Let me have someone from Jahid's team follow up with you. Thanks for your time!"
    session.transcript.append(("assistant", fallback))
    return fallback


def apply_interrupt(session, utterance_until_interrupt: str) -> None:
    """Caller talked over the agent: Twilio already stopped the TTS. Rewrite the last
    assistant turn to only what was actually heard (`utteranceUntilInterrupt`) so the model
    doesn't believe it finished a sentence the caller never received. No-op if the last turn
    isn't a plain assistant reply (e.g. the caller cut in during the welcome greeting, which
    is TwiML-driven and not part of session.messages)."""
    spoken = (utterance_until_interrupt or "").strip()
    meta = getattr(session, "llm_meta", None)
    if meta is not None:
        meta["interruptions"] = meta.get("interruptions", 0) + 1

    # Find the last assistant message that carries spoken content (skip tool-call turns).
    idx = None
    for i in range(len(session.messages) - 1, -1, -1):
        m = session.messages[i]
        if m.get("role") == "assistant" and not m.get("tool_calls"):
            idx = i
            break
    if idx is None:
        return

    full = (session.messages[idx].get("content") or "").strip()
    if spoken == full:
        return  # caller barged in after the agent had finished — nothing was cut off
    session.messages[idx]["content"] = spoken

    # Keep the saved transcript faithful too: the trailing assistant line is this same turn.
    if session.transcript and session.transcript[-1][0] == "assistant":
        session.transcript[-1] = ("assistant", spoken)
