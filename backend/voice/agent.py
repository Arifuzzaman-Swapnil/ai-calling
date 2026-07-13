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
# Cap the tool-call chain per turn. Normal turns use 1–2, but a booking legitimately chains
# check_availability → book_appointment → confirm_booking (3 tool hops) and STILL needs one more
# iteration to speak "you're all set" — at a cap of 3 that turn exhausts the loop and emits the
# canned fallback instead of the confirmation (a real bug the eval harness caught). 5 leaves room
# for that chain plus a lookup, while still stopping a confused model from looping indefinitely.
_MAX_TOOL_HOPS = 5
# Hard backstop on spoken reply length so a turn can't become a rambling paragraph on a phone
# call. Brevity is driven mainly by the prompt; this just prevents runaway output. Generous
# enough not to truncate normal replies or tool-call arguments.
_MAX_REPLY_TOKENS = 300


@lru_cache(maxsize=1)
def _default_prompt() -> str:
    try:
        return _PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        agent = settings.VOICE.get("DEFAULT_AGENT_NAME", "Alex")
        biz = settings.VOICE.get("DEFAULT_BUSINESS_NAME", "our office")
        return f"You are {agent}, a friendly assistant for {biz}."


_UNSET = object()

# NAME GUARDRAIL as a code guarantee (not just a prompt request): a small model still occasionally
# tacks the caller's name on as an address tag ("Thanks, Lena." / "Great question, John!"), which
# sounds robotic. We strip the "<comma> <FirstName>" address form when it sits at a clause boundary.
# A leading greeting/identify use has the name BEFORE the comma ("Hi Lena,", "Lena, can you…") or no
# comma ("speaking with Lena?"), so those are left untouched.
import re as _re


def _scrub_name_tic(text: str, first_name: str) -> str:
    if not first_name or not text:
        return text
    name = _re.escape(first_name)
    # ", <FirstName>" immediately followed by end-of-clause punctuation, a dash, or end of string.
    pat = _re.compile(rf",\s+{name}\b(?=\s*(?:[.!?,;:]|[—–-]|$))", _re.I)
    return pat.sub("", text)


def _base_prompt(tenant=None, prompt_obj=_UNSET) -> str:
    """Base prompt for the LIVE call, most-specific first:
      tenant's active AgentPrompt (A/B-selected)  →  TenantConfig.agent_prompt  →  bundled default.
    Wiring active_prompt() in here is what makes a tenant's own prompt actually reach the
    realtime/relay conversation — previously it was only consulted for provider dial config.
    Pass `prompt_obj` (the ALREADY-selected AgentPrompt, or None) to avoid re-rolling a weighted A/B
    choice — so the version recorded on the CallLog matches the one actually used."""
    if prompt_obj is _UNSET:
        prompt_obj = tenancy.active_prompt(tenant)
    if prompt_obj and getattr(prompt_obj, "content", ""):
        return prompt_obj.content
    cfg = tenancy.config_for(tenant)
    if cfg and cfg.agent_prompt:
        return cfg.agent_prompt
    return _default_prompt()


@lru_cache(maxsize=4)
def _client_for_key(key: str):
    """One reusable OpenAI client per key. Reusing it keeps the HTTPS connection pool warm so we
    do a TLS handshake once (not every turn) — critical on a flaky network where a fresh handshake
    per turn intermittently times out and drops the call. Generous connect/read budgets + extra
    retries ride out transient blips; the SDK is thread-safe so the threadpool can share it."""
    import httpx
    from openai import OpenAI

    return OpenAI(
        api_key=key,
        timeout=httpx.Timeout(25.0, connect=10.0),  # was ~5s connect default → too tight on slow TLS
        max_retries=4,                                # was 2
    )


def _client():
    key = tenancy.openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not configured")
    return _client_for_key(key)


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
        "business_name": (cfg.business_name if cfg and cfg.business_name else settings.VOICE.get("DEFAULT_BUSINESS_NAME", "our office")),
        "agent_name": (cfg.agent_name if cfg and cfg.agent_name else settings.VOICE.get("DEFAULT_AGENT_NAME", "Alex")),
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
        # Never proactively OFFER a slot sooner than the sales floor (day after tomorrow, per the
        # scheduling rules) — otherwise the injected openings contradict the prompt's stated
        # earliest-consultation policy and the agent offers a same-/next-day time it shouldn't.
        floor = (now.astimezone(ZoneInfo(tz)) + timedelta(days=2)).replace(
            hour=0, minute=0, second=0, microsecond=0)
        # tenant= is required — without it the offered openings can leak another tenant's calendar.
        slots = scheduling.get_slots(event_type, tz, floor, now + timedelta(days=14), limit=3, tenant=tenant)
        if slots:
            pretty = ", ".join(s.strftime("%a %b %d at %I:%M %p").replace(" 0", " ") for s in slots)
            return f"- The next real openings are: {pretty}. Offer these (or call check_availability for more)."
    except Exception:
        logger.exception("next-slot injection failed")
    return "- Call check_availability to find real openings before proposing a time."


def _date_context(lead, tenant) -> str:
    """Inject a real dated calendar + openings so the model never miscomputes a weekday."""
    tz = _tz_for(tenant)
    now = djtz.now().astimezone(ZoneInfo(tz))
    rows = []
    for i in range(14):
        d = now + timedelta(days=i)
        tag = " (today)" if i == 0 else " (tomorrow)" if i == 1 else ""
        rows.append(f"  - {d.strftime('%A %Y-%m-%d')}{tag}")  # e.g. "Thursday 2026-06-25"
    calendar = "\n".join(rows)
    return (
        f"## Date & time reference — BUSINESS timezone (every time you offer or book is in THIS "
        f"zone; always say the zone out loud, e.g. \"2 PM Eastern\"): {tz}\n"
        f"- Right now it is {now.strftime('%A, %B %d, %Y, %I:%M %p')} ({tz}).\n"
        f"- Use ONLY these exact weekday↔date pairs. NEVER work out a day of the week yourself:\n"
        f"{calendar}\n"
        f"{_next_slots_line(lead, tenant, tz)}\n"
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
        lines.append("- OBJECTION HANDLING for THIS lead — run each through the reply shape (acknowledge, reflect, one safe next step); these ADD to the baseline playbook. Still NO legal/tax/financial advice, no prices or numbers:")
        for o in objections:
            if isinstance(o, dict):
                lines.append(f"  - If they say \"{o.get('trigger', '')}\": {o.get('response', '')}")
            elif o:
                lines.append(f"  - {o}")
    for tp in (script.get("talking_points") or [])[:6]:
        lines.append(f"- Talking point: {tp}")
    return "\n".join(lines)


def _kb_facts(tenant, limit_chars: int = 3200) -> str:
    """Approved facts to inline directly in the prompt so the agent answers common questions
    WITHOUT a slow lookup_info round-trip. Pulls from ALL of the tenant's good sources — the
    onboarding business facts + curated FAQ first, then uploaded docs / website text — skipping
    bot-check junk and the compliance guardrails (which already live in the prompt), and
    de-duplicating. Bypasses similarity scoring: a broad query can fall below min_score, so for a
    small curated KB we just give the agent the facts up front."""
    if tenant is None:
        return ""
    try:
        from crm.models import KnowledgeChunk
        from voice.rag import is_low_value_text

        # Priority: the tenant's OWN business facts + curated FAQ lead, then everything else.
        priority = {"business_facts": 0, "faq.md": 1}
        rows = list(
            KnowledgeChunk.objects.filter(tenant=tenant)
            .exclude(source="compliance.md")   # guardrails are already in the prompt
            .values_list("source", "text")
        )
        rows.sort(key=lambda r: priority.get(r[0], 5))
        out, total, seen = [], 0, set()
        for _source, txt in rows:
            t = (txt or "").strip()
            if not t or is_low_value_text(t):   # skip empty / bot-check interstitial text
                continue
            key = " ".join(t.split()).lower()
            if key in seen:
                continue
            seen.add(key)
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


def system_prompt(lead: Lead | None, tenant=None, script: dict | None = None, prompt_obj=_UNSET) -> str:
    """Rendered prompt: placeholders substituted + concrete date context + caller context.
    `prompt_obj` is the already-selected AgentPrompt (or None); passing it avoids re-rolling A/B."""
    subs = _substitutions(lead, tenant)
    base = _render(_base_prompt(tenant, prompt_obj), subs)

    ctx = ["", _date_context(lead, tenant), "", "## Known caller context (use naturally; phone is the identifier)"]
    if lead:
        ctx.append(f"- name: {lead.full_name or '(unknown — ask for it)'}")
        ctx.append(f"- phone: {lead.phone or '(unknown)'}")
        ctx.append(f"- email: {lead.email or '(unknown)'}")
        ctx.append(f"- service interest: {lead.get_service_interest_display() if lead.service_interest else '(unknown — ask)'}")
        
        if getattr(lead, "source", "") == "inbound_call" and getattr(lead, "status", "") == "new":
            ctx.append("- 🚨 IMPORTANT: This is a NEW INBOUND CALL. The caller initiated this call to you. Greet them warmly, ask for their name, and find out how you can help them today.")
    else:
        ctx.append("- 🚨 IMPORTANT: This is a NEW INBOUND CALL. (no caller record yet — greet warmly and ask for their name and what they need)")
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
    ctx.append("## How to speak (this is a live phone call — CRITICAL)\n"
               "- Keep EVERY reply to 1–2 short sentences. Aim for under 30 words. Never deliver a "
               "paragraph.\n"
               "- Ask ONE question at a time, then stop and let them answer.\n"
               "- Sound like a warm human on the phone — contractions, plain words, no bullet points "
               "or lists read aloud, no markdown.\n"
               "- If you didn't understand, say a brief natural line like \"Sorry, could you say that "
               "again?\" — don't over-explain.\n"
               "- Never invent availability; use the scheduling tools.")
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
    tenant = tenancy.resolve_tenant(getattr(session, "tenant_id", None))
    lead = tools.get_lead(session)
    script = _resolve_call_script(session, lead)
    if hasattr(session, "script"):
        session.script = script
    if hasattr(session, "first_name"):
        session.first_name = (lead.first_name if lead and lead.first_name else "")
    # Select the A/B prompt ONCE and record which version this call used (for per-version outcome
    # reporting). Passing the object down avoids re-rolling the weighted choice in _base_prompt.
    prompt_obj = tenancy.active_prompt(tenant)
    if hasattr(session, "prompt_id"):
        session.prompt_id = getattr(prompt_obj, "id", None)
    session.messages = [{"role": "system",
                         "content": system_prompt(lead, tenant, script=script, prompt_obj=prompt_obj)}]
    # The caller ALREADY heard the welcome greeting (the provider speaks welcomeGreeting before
    # the WS opens). Seed it as the assistant's first turn so the model KNOWS it has greeted and
    # continues the conversation — instead of opening with a second greeting/introduction, which
    # made the first two lines both greetings. It also keeps the saved transcript complete.
    try:
        greet = tenancy.greeting(tenant, lead)
        if greet:
            session.messages.append({"role": "assistant", "content": greet})
            if hasattr(session, "transcript") and isinstance(session.transcript, list):
                session.transcript.append(("assistant", greet))
    except Exception:
        logger.exception("greeting seed failed")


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

    # DNC safety net — honor a do-not-call at the CODE level, the moment they say it, so compliance
    # never depends on the small model remembering to act (send_notification does not suppress).
    try:
        tools.maybe_honor_dnc(session, user_text)
    except Exception:
        logger.exception("DNC safety-net check failed")

    client = _client()
    model = tenancy.openai_model()

    # Newer OpenAI "reasoning" models (gpt-5.x, o-series) speak a different dialect: they reject
    # `temperature` and `max_tokens`, use `max_completion_tokens`, and take a `reasoning_effort`.
    # Keep reasoning minimal so a live phone call stays responsive (thinking = latency + tokens).
    is_reasoning = model.startswith(("gpt-5", "o1", "o3", "o4"))
    create_kwargs = dict(
        model=model,
        messages=session.messages,  # same list object — tool-hop appends are picked up
        tools=tools.OPENAI_TOOLS,
    )
    if is_reasoning:
        # gpt-5.x uses max_completion_tokens (not max_tokens) and rejects `temperature`. It also
        # rejects `reasoning_effort` alongside function tools in /chat/completions ("use the
        # Responses API"), so we omit it and let the model use its default reasoning.
        create_kwargs["max_completion_tokens"] = _MAX_REPLY_TOKENS
    else:
        create_kwargs["temperature"] = 0.5
        create_kwargs["max_tokens"] = _MAX_REPLY_TOKENS  # concise-reply backstop

    for _ in range(_MAX_TOOL_HOPS):
        resp = client.chat.completions.create(**create_kwargs)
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
                result = tools.run_tool(session, tc.function.name, args)
                session.messages.append({
                    "role": "tool", "tool_call_id": tc.id, "content": result,
                })
            continue  # let the model speak using the tool results

        text = (msg.content or "").strip()
        if not text:
            # No speakable content (e.g. whitespace-only / a dropped tool result). Re-prompt
            # briefly rather than send an empty token to TTS (which dead-airs the call).
            text = "Sorry, I didn't catch that — could you say that again?"
        else:
            text = _scrub_name_tic(text, getattr(session, "first_name", ""))
        session.messages.append({"role": "assistant", "content": text})
        session.transcript.append(("assistant", text))
        return text

    fallback = "Let me have someone from the team follow up with you. Thanks for your time!"
    session.transcript.append(("assistant", fallback))
    return fallback


def apply_interrupt(session, utterance_until_interrupt: str) -> None:
    """Caller talked over the agent: Twilio already stopped the TTS. Rewrite the last
    assistant turn to only what was actually heard (`utteranceUntilInterrupt`) so the model
    doesn't believe it finished a sentence the caller never received. No-op if the last turn
    isn't a plain assistant reply (e.g. the caller cut in during the welcome greeting, which
    is TwiML-driven and not part of session.messages)."""
    spoken = (utterance_until_interrupt or "").strip()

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
    if not spoken or spoken == full:
        return  # caller barged in after the agent had finished — nothing was cut off
    # Only trim if what was heard is an actual PREFIX of this reply (the caller barged in partway
    # through IT). A non-prefix `spoken` came from a different utterance — e.g. an un-interruptible
    # "thinking" filler the provider still reported — and must NEVER overwrite the real reply's
    # content/transcript (that would make the model think it said the filler and repeat the turn).
    if not full.lower().startswith(spoken.lower()):
        return
    session.messages[idx]["content"] = spoken

    # Keep the saved transcript faithful too: the trailing assistant line is this same turn.
    if session.transcript and session.transcript[-1][0] == "assistant":
        session.transcript[-1] = ("assistant", spoken)
