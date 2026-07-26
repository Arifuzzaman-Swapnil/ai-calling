"""
The voice agent "brain": OpenAI chat-completions with tool-calling, driven by our
real-estate system prompt. Sync (run from the async WS server via a threadpool).
"""
import json
import logging
import re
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


def select_active_prompt(tenant):
    """Weighted A/B selection across a tenant's active AgentPrompt versions — returns the chosen
    AgentPrompt object (so the call can be attributed to it), or None if the tenant has none."""
    if tenant is None:
        return None
    try:
        from crm.models import AgentPrompt

        actives = list(AgentPrompt.objects.filter(tenant=tenant, is_active=True))
        if not actives:
            return None
        import random

        weights = [max(1, p.weight) for p in actives]
        return random.choices(actives, weights=weights, k=1)[0]
    except Exception:
        logger.exception("active-prompt selection failed for tenant %s", getattr(tenant, "id", "?"))
        return None


def _base_prompt(tenant=None, override_content=None) -> str:
    """Live agent prompt, most-specific first: an already-selected AgentPrompt (override_content,
    so a call's prompt is chosen once and attributable) → the tenant's A/B-selected active
    AgentPrompt → TenantConfig.agent_prompt → the bundled default."""
    if override_content:
        return override_content
    ap = select_active_prompt(tenant)
    if ap:
        return ap.content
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
    plan_block = _question_plan_context(script.get("question_plan"))
    if plan_block:
        lines.append("")
        lines.append(plan_block)
    return "\n".join(lines)


def _question_plan_context(plan: dict | None, asked_keys=None) -> str:
    """Render the tenant's custom question plan (Phase 4, P4-12).

    Distinct from the free-text `questions` list above, which is advisory prose the model may
    weave in as it likes. These are the tenant's OWN questions: each has a key the model must
    quote back through `record_question_answer`, a type that decides what counts as a valid
    answer, and a required flag that decides whether the call can close without it.

    Already-known questions are listed as explicitly skipped rather than omitted — telling the
    model "you already know their budget" is what stops it asking anyway out of habit, and it
    reads far better to a caller than silence on a topic they raised last week.
    """
    if not plan or not plan.get("to_ask"):
        return ""
    asked = set(asked_keys or ())
    remaining = [q for q in plan["to_ask"] if q.get("key") not in asked]
    if not remaining:
        return ("## Your questions — ALL DONE\n"
                "You've collected everything on the list. Do not ask any more of them; "
                "move the conversation towards the next step.")

    lines = [
        "## Questions you must work into this call",
        "Ask these ONE AT A TIME and only when the conversation makes room — never rattle "
        "through them as a list. The moment they answer one, call `record_question_answer` "
        "with that question's `key` and a verbatim quote of what they said.",
    ]
    for q in remaining:
        bits = [f"  - key `{q.get('key')}`: \"{q.get('text')}\""]
        marks = []
        if q.get("required"):
            marks.append("REQUIRED — don't finish the call without it if you reasonably can")
        answer_type = q.get("answer_type") or ""
        if answer_type not in ("", "short_text", "long_text"):
            marks.append(f"expects a {answer_type.replace('_', ' ')}")
        options = q.get("options") or []
        if options:
            labels = [str(o.get("label") or o.get("value") or o) for o in options[:6]]
            marks.append("options: " + ", ".join(labels))
        if marks:
            bits.append(f"    ({'; '.join(marks)})")
        lines.append("\n".join(bits))

    skipped = [s for s in (plan.get("skipped") or []) if s.get("reason") == "already_known"]
    if skipped:
        lines.append("")
        lines.append("Already answered previously — do NOT ask these again:")
        for s in skipped[:8]:
            value = str(s.get("known_value") or "").strip()
            lines.append(f"  - {s.get('key')}" + (f": {value}" if value else ""))

    lines.append("")
    lines.append("If they'd rather not answer one, save it with status 'refused' and never "
                 "raise it again. If they genuinely don't know, use 'unknown'. Never invent "
                 "an answer, and never push an optional question on someone who sounds busy.")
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


def _history_context(lead, tenant=None, objective: str = "") -> str:
    """Returning-caller memory (roadmap P4-06).

    Delegates to `intelligence.services.retrieval`, which returns a BOUNDED, PRIORITISED,
    CITED block — open commitments first, then confirmed facts, upcoming appointment, the
    last interaction, the original enquiry, and prior objections. Previously this function
    injected only the most recent call summary plus any upcoming appointment, so confirmed
    qualification data (budget, timeline, locations) never reached the live prompt at all
    and the agent re-qualified callers it had already qualified.

    Falls back to the old summary-only behaviour if retrieval fails for any reason —
    degraded memory is recoverable, a failed call is not.
    """
    if lead is None or not lead.pk:
        return ""
    try:
        from intelligence.services import retrieval

        block = retrieval.memory_block(lead, objective=objective, tenant=tenant)
        if block:
            return block
    except Exception:
        logger.exception("memory retrieval failed for lead %s — falling back", lead.pk)
        return _history_context_fallback(lead)
    return ""


def _history_context_fallback(lead) -> str:
    """Pre-Phase-4 behaviour: last call summary + upcoming appointment. Retained purely as
    the degraded path so a retrieval bug can never leave a returning caller unrecognised."""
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
        logger.exception("history context fallback failed")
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
                  direction: str = "outbound", override_content: str | None = None,
                  likely_language: str = "en") -> str:
    """Rendered prompt: placeholders substituted + concrete date context + caller context."""
    subs = _substitutions(lead, tenant)
    base = _render(_base_prompt(tenant, override_content), subs)

    _cfg = tenancy.config_for(tenant)
    _facts = (getattr(_cfg, "business_facts", "") or "").strip() if _cfg else ""

    ctx = ["", _direction_context(direction), "", _date_context(lead, tenant), ""]
    if _facts:
        ctx += ["## Business facts (authoritative — use these; never contradict them)", _facts, ""]
    ctx += ["## Known caller context (use naturally; phone is the identifier)"]
    if lead:
        ctx.append(f"- name: {lead.full_name or '(unknown — ask for it)'}")
        ctx.append(f"- phone: {lead.phone or '(unknown)'}")
        ctx.append(f"- email: {lead.email or '(unknown)'}")
        ctx.append(f"- service interest: {lead.get_service_interest_display() if lead.service_interest else '(unknown — ask)'}")
    else:
        ctx.append("- (no caller record yet — greet warmly and ask for their name and what they need)")
    # Tenant is passed as a scoping assertion — retrieval refuses (and logs) if the lead
    # it was handed belongs to a different tenant, so a mis-resolved lead can never leak
    # another tenant's relationship history into a live prompt.
    history_block = _history_context(lead, tenant=tenant, objective=direction)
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
    if likely_language and likely_language != "en":
        from voice import languages as _langs

        _label = _langs.label_for(likely_language)
        ctx.append("")
        if _langs.is_supported(likely_language):
            ctx.append(f"## Language\nThis caller is likely a {_label} speaker (from their phone "
                       f"country). Start in English, but if they seem more comfortable in {_label} or "
                       f"answer in it, warmly OFFER to continue in {_label}. If they agree, call "
                       f"`switch_language('{likely_language}')`, then speak ONLY in {_label}.")
        else:
            ctx.append(f"## Language\nThis caller is likely a {_label} speaker (from their phone "
                       f"country) — a language we can't speak on the call. If they struggle in "
                       f"English, warmly offer a callback from a {_label}-speaking team member "
                       f"(`create_human_followup`). Do NOT attempt {_label} yourself.")
    return base + "\n" + "\n".join(ctx)


def _resolve_call_script(session, lead, tenant=None) -> dict:
    """The Q&A script to drive this call: the snapshot on the active CallLog (set at dial
    time), else the lead's editable draft, else none. Never raises."""
    script: dict = {}
    try:
        prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
        sid = getattr(session, "call_sid", "")
        if prefix and sid:
            from crm.models import CallLog
            cl = (CallLog.objects
                  .filter(retell_call_id=f"{prefix}:{sid}")
                  .only("script").first())
            if cl and cl.script:
                script = dict(cl.script)
        if not script and lead and getattr(lead, "call_script", None):
            script = dict(lead.call_script)
    except Exception:
        logger.exception("call-script resolution failed")
        return {}

    # P4-12: only the three OUTBOUND dial paths call script.script_for_dial, so an inbound
    # call has no dial-time snapshot and the lead's saved draft never carries a plan (it is
    # persisted before the plan is attached). Without this, `ask_on_inbound` and every
    # direction="inbound" question set are configuration that can never fire. Built here
    # rather than at dial time because inbound has no dial time.
    if lead is not None and not script.get("question_plan"):
        try:
            from voice import script as _script

            plan = _script.question_plan_for(
                lead, tenant=tenant,
                direction=getattr(session, "direction", "") or "outbound")
            if plan:
                script["question_plan"] = plan
        except Exception:
            logger.exception("inbound question plan build failed for lead %s",
                             getattr(lead, "id", "?"))
    return script


def _append_turn(session, role, text):
    """Append a transcript turn + its seconds-since-call-start timestamp (for click-to-seek in the
    recording UI). Fully defensive — a timing hiccup must never break the live call."""
    session.transcript.append((role, text))
    try:
        import time as _t

        base = getattr(session, "started_at", 0) or 0
        session.transcript_ts.append(round(_t.time() - base, 1) if base else 0.0)
    except Exception:
        pass


def init_session(session):
    """Seed the OpenAI message list with the system prompt for this call's lead."""
    import hashlib
    import time as _t

    if not getattr(session, "started_at", 0):
        try:
            session.started_at = _t.time()
        except Exception:
            pass
    tenant = tenancy.resolve_tenant(getattr(session, "tenant_id", None))
    lead = tools.get_lead(session)
    script = _resolve_call_script(session, lead, tenant)
    if hasattr(session, "script"):
        session.script = script
    # P4-13: answers and facts need a CallLog to point at, and inbound calls had none until
    # hangup — so every inbound answer was collected and then dropped on the floor. No-ops when
    # a dial-time row already exists, so outbound keeps its row, usage record and call_type.
    tools.ensure_session_call_log(session, lead, tenant, script)
    # A/B attribution: pick the tenant's active prompt ONCE so this call is attributable to that
    # exact version (postcall stamps it onto the CallLog). None → TenantConfig/bundled prompt.
    ap = select_active_prompt(tenant)
    try:
        session.agent_prompt_id = ap.id if ap else None
    except Exception:
        pass
    prompt = system_prompt(lead, tenant, script=script,
                           direction=getattr(session, "direction", "") or "outbound",
                           override_content=(ap.content if ap else None),
                           likely_language=getattr(session, "likely_language", "en") or "en")
    session.messages = [{"role": "system", "content": prompt}]
    # Decision trace (Part P2.4): tie the call to the exact prompt text that was live, and to
    # the AgentPrompt version id (stamped onto CallLog.prompt by postcall.save_call → the
    # per-version live report in tenants.prompt_views.prompt_report).
    if hasattr(session, "llm_meta"):
        session.llm_meta["prompt_version"] = hashlib.sha256(prompt.encode()).hexdigest()[:12]
        # Stamp the A/B version id into the trace too (belt-and-suspenders alongside
        # session.agent_prompt_id, which postcall reads to attribute CallLog.prompt).
        session.llm_meta["agent_prompt_id"] = getattr(session, "agent_prompt_id", None)
    # The carrier speaks the welcome greeting (welcomeGreeting, from tenancy.greeting) BEFORE the
    # model's first turn. Seed it as the assistant's opening turn so the model knows it already greeted
    # (and disclosed) — otherwise it re-greets ("Hi, am I speaking with X?"), which sounds like a second
    # person. Also completes the transcript. Covers BOTH brains (they share init_session); the eval
    # runner already expects transcript[0]=('assistant', greeting) and won't double-append.
    try:
        _greeting = tenancy.greeting(tenant, lead, getattr(session, "direction", "") or "outbound")
        if _greeting:
            session.messages.append({"role": "assistant", "content": _greeting})
            _append_turn(session, "assistant", _greeting)
    except Exception:
        logger.exception("welcome-greeting seed failed")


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


# NAME GUARDRAIL as a code guarantee (not just a prompt request): a small model still occasionally
# tacks the caller's name on as an address tag ("Thanks, Lena." / "Great question, John!"), which
# sounds robotic. Strip the "<comma> <FirstName>" address form when it sits at a clause boundary.
# Greeting/identify uses put the name BEFORE the comma ("Hi Lena,") or with no comma, so are kept.
def _scrub_name_tic(text: str, first_name: str) -> str:
    if not first_name or not text:
        return text
    name = re.escape(first_name)
    pat = re.compile(rf",\s+{name}\b(?=\s*(?:[.!?,;:]|[—–-]|$))", re.I)
    return pat.sub("", text)


_DELIVERY_SIMPLIFY = (
    "[DELIVERY] The caller has signalled more than once that they didn't catch something. Slow the "
    "conversation right down from here: use very short sentences (about eight words), ONE idea per "
    "turn, and plain, simple words. Say dates, times and numbers slowly and clearly, one piece at a "
    "time (\"that's one, P M\", \"July twenty-first\"). Confirm each small step before moving on, and "
    "offer to repeat anything. Never bundle several points into one reply."
)

_FILLER_BY_TOOL = {
    "lookup_info": "Sure, let me look that up for you.",
    "lookup_current_info": "Let me find the latest on that for you.",
    "check_availability": "Let me check the calendar for you.",
    "hold_appointment_slot": "Great — let me get that set up for you.",
    "finalize_appointment": "Perfect, let me lock that in.",
    "reschedule_appointment": "No problem, let me move that for you.",
    "cancel_appointment": "Okay, let me take care of that for you.",
    "schedule_callback": "Sure, let me get that scheduled.",
}
_FILLER_DEFAULT = "One moment while I check that for you."


def filler_for_tools(names) -> str:
    """A short, natural line to speak while a tool round-trip runs, so the caller doesn't hear
    dead air. Prefers a tool-specific line; falls back to a generic one."""
    for n in (names or []):
        if n in _FILLER_BY_TOOL:
            return _FILLER_BY_TOOL[n]
    return _FILLER_DEFAULT


# ── Streaming (Phase 2 T2.1) — duck-typed message so the tool-loop stays byte-identical ────────────
class _StreamFn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _StreamToolCall:
    """Quacks like an OpenAI ChatCompletionMessageToolCall (.id/.type/.function + .model_dump)."""
    def __init__(self, id, name, arguments):
        self.id = id
        self.type = "function"
        self.function = _StreamFn(name, arguments)

    def model_dump(self):
        return {"id": self.id, "type": "function",
                "function": {"name": self.function.name, "arguments": self.function.arguments}}


class _StreamMsg:
    def __init__(self, content, tool_calls):
        self.content = content
        self.tool_calls = tool_calls or None


def _stream_completion(client, model, messages, on_token):
    """Stream one chat completion: emit text via on_token(chunk) as it arrives (only until a tool_call
    appears, so a tool hop never speaks), reassemble tool_call deltas by index, and capture usage.
    Returns (message-like, streamed_bool, usage). Used only when the relay supplies on_token; the
    non-streaming path (eval/tests) is untouched."""
    stream = client.chat.completions.create(
        model=model, messages=messages, tools=tools.OPENAI_TOOLS, temperature=0.5,
        stream=True, stream_options={"include_usage": True},
    )
    parts, tcs, streamed, usage = [], {}, False, None
    for chunk in stream:
        if getattr(chunk, "usage", None):
            usage = chunk.usage
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        for tcd in (getattr(delta, "tool_calls", None) or []):
            slot = tcs.setdefault(tcd.index, {"id": "", "name": "", "arguments": ""})
            if tcd.id:
                slot["id"] = tcd.id
            fn = getattr(tcd, "function", None)
            if fn:
                if fn.name:
                    slot["name"] += fn.name
                if fn.arguments:
                    slot["arguments"] += fn.arguments
        txt = getattr(delta, "content", None)
        if txt:
            parts.append(txt)
            if not tcs:  # emit text only before any tool_call — a tool hop must not speak
                try:
                    on_token(txt)
                    streamed = True
                except Exception:
                    logger.exception("on_token callback failed (streaming)")
    tool_calls = [_StreamToolCall(tcs[i]["id"], tcs[i]["name"], tcs[i]["arguments"]) for i in sorted(tcs)]
    return _StreamMsg("".join(parts) or None, tool_calls), streamed, usage


def respond(session, user_text: str, on_tool_start=None, on_token=None) -> str:
    """One conversational turn: feed user text, run any tool calls, return assistant speech.

    `on_tool_start(names)` — optional callback fired the first time the model decides to call a
    tool, BEFORE the (potentially slow) tool + follow-up LLM hop runs. The relay uses it to speak
    an instant filler line so a tool round-trip isn't dead air. Never allowed to break the turn.
    `on_token(chunk)` — optional; when supplied (T2.1) the FINAL reply is streamed chunk-by-chunk so
    the agent starts speaking at the first word. Without it, behavior is byte-identical to before."""
    if not session.messages:
        init_session(session)

    session.messages.append({"role": "user", "content": user_text})
    _append_turn(session, "user", user_text)

    # DNC safety net — honor a do-not-call at the CODE level the moment they say it, so compliance
    # never depends on the small model choosing to call the mark_dnc tool.
    try:
        tools.maybe_honor_dnc(session, user_text)
    except Exception:
        logger.exception("DNC safety-net check failed")

    # Adaptive delivery — Telnyx TTS speed can't change, so when the caller signals confusion more
    # than once we tell the model to simplify: short, one-idea-at-a-time, spelled-out replies. That
    # phrasing shift IS the "slow down". Injected once, then it steers every later turn.
    try:
        tools.note_confusion(session, user_text)
        if (getattr(session, "confusion_count", 0) >= 2
                and not getattr(session, "delivery_simplified", False)):
            session.delivery_simplified = True
            session.messages.append({"role": "system", "content": _DELIVERY_SIMPLIFY})
    except Exception:
        logger.exception("confusion-adaptation check failed")

    # Multilingual: once switch_language changed the active language, keep the model speaking it on
    # every subsequent turn (injected once per change; the switch turn itself is steered by the
    # tool result + prompt). System messages may sit anywhere, so this never breaks tool ordering.
    try:
        _active = getattr(session, "language", "en")
        if _active != getattr(session, "lang_directive_for", "en"):
            session.lang_directive_for = _active
            from voice import languages as _langs
            if _active != "en":
                session.messages.append({"role": "system", "content":
                    f"[LANGUAGE] Speak ONLY in {_langs.label_for(_active)} from now on — every reply, "
                    f"including numbers, dates and confirmations — until told otherwise."})
            else:
                session.messages.append({"role": "system",
                                         "content": "[LANGUAGE] Speak in English from now on."})
    except Exception:
        logger.exception("language-directive injection failed")

    client = _client()
    model = tenancy.openai_model()
    meta = getattr(session, "llm_meta", None)
    if meta is not None:
        meta["model"] = model

    for _ in range(_MAX_TOOL_HOPS):
        import time as _time

        _t0 = _time.monotonic()
        if on_token is not None:
            # T2.1: stream the reply so the caller hears it as it's generated.
            msg, streamed, _usage = _stream_completion(client, model, session.messages, on_token)
            if meta is not None:
                meta["turns"] = meta.get("turns", 0) + 1
                meta["llm_latency_ms_total"] = (meta.get("llm_latency_ms_total", 0)
                                                + int((_time.monotonic() - _t0) * 1000))
            if _usage is not None:
                import types as _types
                _meter_tokens(session, _types.SimpleNamespace(usage=_usage))
        else:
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
            streamed = False

        if msg.tool_calls:
            # Fire the filler hook ONCE, the moment we know a tool round-trip is coming — before
            # the tool + follow-up LLM call (the dead-air window the caller was hearing).
            if on_tool_start is not None:
                try:
                    on_tool_start([tc.function.name for tc in msg.tool_calls])
                except Exception:
                    logger.exception("on_tool_start callback failed")
                on_tool_start = None  # at most one filler per turn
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
        # NAME GUARDRAIL: strip a robotic "…, <FirstName>." address-tag before it reaches TTS.
        # When streamed, the raw chunks were already spoken, so this only cleans the transcript copy;
        # skip it so the recorded transcript matches what the caller actually heard.
        if not streamed:
            _lead = tools.get_lead(session)
            if _lead and _lead.first_name:
                text = _scrub_name_tic(text, _lead.first_name)
        if not text:
            # No speakable content (e.g. whitespace-only / a dropped tool result). Re-prompt
            # briefly rather than send an empty token to TTS (which dead-airs the call).
            text = "Sorry, I didn't catch that — could you say that again?"
        session.messages.append({"role": "assistant", "content": text})
        _append_turn(session, "assistant", text)
        return text

    fallback = "Let me have someone from Jahid's team follow up with you. Thanks for your time!"
    _append_turn(session, "assistant", fallback)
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
