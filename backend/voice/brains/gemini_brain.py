"""
GeminiBrainProvider (Phase 1.5) — Google Gemini as the reasoning brain.

The ONLY new brain implementation. It reuses everything shared: the same system prompt
(`agent.init_session`), the same tools (`tools.OPENAI_TOOLS` → Gemini functionDeclarations, executed
through the one authorized `tools.run_tool`), the same transcript (`agent._append_turn`), the same
name-scrub, and the same provider-neutral safety-nets (DNC / confusion→simplify / language). It never
books or touches the CRM directly — a Gemini functionCall is normalized to the identical `run_tool`
call an OpenAI tool_call makes, with the same tenant/DNC/consent/idempotency checks.

Message model: `session.messages` stays the canonical (OpenAI-shaped) record so recording/QA/postcall
keep working. Per turn we translate the FULL record to Gemini `contents` — including prior tool
turns (functionCall/functionResponse) — so Gemini has the same scheduling-state visibility OpenAI
does and can progress hold → finalize instead of re-holding every turn. The current turn's tool loop
is handled live via functionCall/functionResponse on top of that translated history.
"""
import hashlib
import json
import logging
import time

from google import genai
from google.genai import types

from voice import agent, languages, tenancy, tools

logger = logging.getLogger(__name__)

# Gemini calls one tool per hop (unlike OpenAI's parallel tool calls in a single hop), so a
# multi-step qualify → probe availability → hold → finalize turn needs more hops. The fallback
# still backstops a true runaway loop.
_MAX_TOOL_HOPS = 10

# Gemini-only delivery profile (Phase 1.6) — makes the Gemini brain sound human on a phone call.
# The OpenAI path and the shared prompt file are untouched; this addendum is appended to the Gemini
# system_instruction only. gemini-3.5-flash is more verbose and less concise than gpt-4o-mini, so we
# re-state the shared prompt's brevity rules in a form Gemini reliably obeys.
_GEMINI_DELIVERY = (
    "\n\n[VOICE DELIVERY — this is a live spoken phone call, not a chat]\n"
    "Reply in ONE short sentence: a single idea, about fifteen words, then stop. "
    "Never list more than two options at once. "
    "Do NOT restate or re-confirm anything you already said earlier in this call. "
    "No preamble such as 'let me check' or 'sure, I can help with that' — just say the answer. "
    "Talk like a real person on the phone, warm and natural, never like a script."
)

# Hard safety-net on reply length so a run-on can't happen even if the instruction is ignored. With
# thinking disabled these tokens are all output (no thoughts), so ~120 comfortably fits one short
# sentence with margin and only ever trims a true ramble.
_GEMINI_MAX_OUTPUT_TOKENS = 120


def _gemini_config(system_instruction):
    """Gemini generation config tuned for a low-latency, human-sounding call: thinking disabled
    (halves per-hop latency — measured), a short-output cap, a slightly lower temperature to reduce
    restating, and the brevity/anti-repetition delivery addendum. Gemini-only; OpenAI is unaffected."""
    si = (system_instruction or "") + _GEMINI_DELIVERY
    return types.GenerateContentConfig(
        system_instruction=si,
        tools=_gemini_tools(),
        temperature=0.4,
        max_output_tokens=_GEMINI_MAX_OUTPUT_TOKENS,
        # thinking_budget=0 turns off the Gemini-3.x pre-reply reasoning that adds ~1s/hop of silence.
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )


def _convert_schema(schema):
    """OpenAI JSON-schema dict -> Gemini-compatible dict (uppercase types, recursive)."""
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.upper()
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _convert_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            out[k] = _convert_schema(v)
        else:
            out[k] = v
    return out


def _gemini_tools():
    decls = []
    for t in tools.OPENAI_TOOLS:
        f = t["function"]
        raw = f.get("parameters") or {}
        # A no-argument tool (e.g. note_hesitation, transfer_call) declares an OBJECT with empty
        # `properties`. Gemini rejects an OBJECT parameter schema with no properties, so pass
        # parameters=None for those — matching the google-genai SDK's own convention for no-arg fns.
        params = _convert_schema(raw) if raw.get("properties") else None
        decls.append(types.FunctionDeclaration(
            name=f["name"], description=f.get("description", ""), parameters=params))
    return [types.Tool(function_declarations=decls)]


def _translate(messages):
    """Canonical (OpenAI-shaped) messages -> (system_instruction, Gemini contents).

    System messages fold into the instruction. User/assistant text and the FULL tool history are
    preserved so Gemini has the same state visibility OpenAI does: an assistant tool_call turn becomes
    a model turn of functionCall parts, and the matching tool results become a user turn of
    functionResponse parts (grouped, as Gemini pairs responses to the preceding call turn). Without
    this, Gemini forgets it already holds a slot and loops hold→read-back instead of finalizing.
    """
    sys_parts, contents = [], []
    i, n = 0, len(messages)
    while i < n:
        m = messages[i]
        role = m.get("role")
        content = (m.get("content") or "").strip()

        if role == "system":
            if content:
                sys_parts.append(content)
            i += 1
        elif role == "user":
            if content:
                contents.append(types.Content(role="user", parts=[types.Part(text=content)]))
            i += 1
        elif role == "assistant":
            parts = []
            if content:
                parts.append(types.Part(text=content))
            for tc in (m.get("tool_calls") or []):
                fn = tc.get("function") or {}
                name = fn.get("name")
                if not name:
                    continue
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                parts.append(types.Part.from_function_call(
                    name=name, args=args if isinstance(args, dict) else {}))
            if parts:
                contents.append(types.Content(role="model", parts=parts))
            i += 1
        elif role == "tool":
            # Group this and any consecutive tool results into one functionResponse turn.
            fr_parts = []
            while i < n and messages[i].get("role") == "tool":
                tm = messages[i]
                name = tm.get("tool_call_id") or tm.get("name") or ""
                raw = tm.get("content") or ""
                try:
                    response = json.loads(raw) if raw else {}
                except Exception:
                    response = {"result": raw}
                if not isinstance(response, dict):
                    response = {"result": response}
                fr_parts.append(types.Part.from_function_response(name=name, response=response))
                i += 1
            if fr_parts:
                contents.append(types.Content(role="user", parts=fr_parts))
        else:
            i += 1
    return "\n\n".join(sys_parts), contents


def _pre_turn_signals(session, user_text):
    """The same provider-neutral safety-nets voice.agent.respond runs (kept here so the Gemini path is
    self-contained and the OpenAI path is untouched): DNC, confusion→simplify, language directive."""
    try:
        tools.maybe_honor_dnc(session, user_text)
    except Exception:
        logger.exception("DNC safety-net failed (gemini)")
    try:
        tools.note_confusion(session, user_text)
        if (getattr(session, "confusion_count", 0) >= 2
                and not getattr(session, "delivery_simplified", False)):
            session.delivery_simplified = True
            session.messages.append({"role": "system", "content": agent._DELIVERY_SIMPLIFY})
    except Exception:
        logger.exception("confusion-adaptation failed (gemini)")
    try:
        active = getattr(session, "language", "en")
        if active != getattr(session, "lang_directive_for", "en"):
            session.lang_directive_for = active
            if active != "en":
                session.messages.append({"role": "system", "content":
                    f"[LANGUAGE] Speak ONLY in {languages.label_for(active)} from now on."})
            else:
                session.messages.append({"role": "system", "content": "[LANGUAGE] Speak in English from now on."})
    except Exception:
        logger.exception("language-directive failed (gemini)")


def _meter_gemini(session, resp):
    """Best-effort LLM token metering for the Gemini path — parity with agent._meter_tokens so
    Gemini calls accrue usage the same way OpenAI calls do. Skips test/no-tenant sessions."""
    if getattr(session, "is_test", False) or not getattr(session, "tenant_id", None):
        return
    try:
        um = getattr(resp, "usage_metadata", None)
        total = getattr(um, "total_token_count", 0) or 0
        if not total:
            return
        from tenants import usage

        tenant = tenancy.resolve_tenant(session.tenant_id)
        if tenant:
            usage.record(tenant, "llm_tokens", total)
    except Exception:
        pass


class GeminiBrainProvider:
    provider = "gemini"

    def run_turn(self, session, user_text: str, on_tool_start=None, on_token=None) -> str:
        """Run one Gemini turn. `on_token(chunk)`, when provided, is called with each text chunk of the
        FINAL reply as it streams, so the relay can start speaking at the first word; the full reply is
        still returned (for the transcript). `on_tool_start(names)` fires once when a tool hop begins."""
        if not session.messages:
            agent.init_session(session)

        session.messages.append({"role": "user", "content": user_text})
        agent._append_turn(session, "user", user_text)
        _pre_turn_signals(session, user_text)

        key = tenancy.gemini_key()
        if not key:
            logger.warning("Gemini brain selected but no API key configured")
            return "Sorry, I'm not able to continue right now — let me have the team follow up."
        client = genai.Client(api_key=key)
        model = getattr(session, "brain_model", "") or tenancy.gemini_model()
        system_instruction, contents = _translate(session.messages)
        config = _gemini_config(system_instruction)

        # Decision-trace metadata, parity with agent.respond (persisted into CallLog.trace['llm']).
        meta = getattr(session, "llm_meta", None)
        if isinstance(meta, dict):
            meta["model"] = model

        for _ in range(_MAX_TOOL_HOPS):
            _t0 = time.monotonic()
            # Stream so the relay speaks the reply as it's produced. A tool hop's parts are function
            # calls (streamed too); we forward only TEXT, and only until a function_call appears, so a
            # tool hop never speaks over the real reply.
            raw_parts, text_parts, fc_list, streamed_text, last_chunk = [], [], [], False, None
            for chunk in client.models.generate_content_stream(
                    model=model, contents=contents, config=config):
                last_chunk = chunk
                cand = (chunk.candidates or [None])[0]
                for p in (cand.content.parts if cand and cand.content else []) or []:
                    raw_parts.append(p)  # keep raw: functionCall parts carry a thought_signature that
                    fc = getattr(p, "function_call", None)  # Gemini 3.x requires back on the next hop
                    if fc:
                        fc_list.append(fc)
                        continue
                    txt = getattr(p, "text", "") or ""
                    if txt:
                        text_parts.append(txt)
                        if on_token and not fc_list:
                            try:
                                on_token(txt)
                                streamed_text = True
                            except Exception:
                                logger.exception("on_token failed (gemini)")
            if isinstance(meta, dict):
                meta["turns"] = meta.get("turns", 0) + 1
                meta["llm_latency_ms_total"] = meta.get("llm_latency_ms_total", 0) + int(
                    (time.monotonic() - _t0) * 1000)
            _meter_gemini(session, last_chunk)  # usage_metadata rides the final streamed chunk

            if fc_list:
                if on_tool_start:
                    try:
                        on_tool_start([fc.name for fc in fc_list])
                    except Exception:
                        logger.exception("on_tool_start failed (gemini)")
                    on_tool_start = None  # at most one filler per turn (mirrors agent.respond)
                # Preserve the model's RAW turn (its functionCall parts carry a thought_signature that
                # Gemini 3.x requires back on the next hop) rather than rebuilding it.
                preamble = "".join(text_parts).strip()
                contents.append(types.Content(role="model", parts=raw_parts))
                session.messages.append({"role": "assistant", "content": preamble, "tool_calls": [
                    {"id": fc.name, "type": "function",
                     "function": {"name": fc.name, "arguments": json.dumps(dict(fc.args or {}))}}
                    for fc in fc_list]})
                fr_parts = []
                for fc in fc_list:
                    args = dict(fc.args or {})
                    # Gemini function calls carry no id of their own (unlike OpenAI's
                    # tool_call.id), so derive a deterministic one from name+args — which is
                    # exactly the replay identity we want: same tool + same arguments is a
                    # repeat, a different argument set is a genuinely new call. Without an id
                    # run_tool's session-level idempotency cache was never written OR read on
                    # this path, so the whole Gemini brain was opted out of tool idempotency
                    # (P4-07). It also replaces the old per-turn `seen_calls` set: the session
                    # cache spans turns, and it replays the real prior result rather than a
                    # bare "already done" the model has to interpret.
                    canonical = json.dumps(args, sort_keys=True, default=str)
                    call_id = "gemini:%s:%s" % (
                        fc.name, hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16])
                    result = tools.run_tool(session, fc.name, args, tool_call_id=call_id)
                    session.messages.append({"role": "tool", "tool_call_id": fc.name, "content": result})
                    try:
                        response = json.loads(result)
                    except Exception:
                        response = {"result": result}
                    fr_parts.append(types.Part.from_function_response(name=fc.name, response=response))
                contents.append(types.Content(role="user", parts=fr_parts))
                continue

            text = "".join(text_parts).strip()
            if not streamed_text:
                # Nothing was spoken to the caller yet — safe to post-process, then the relay speaks the
                # returned value as one message. (When streamed, the raw chunks were already spoken.)
                lead = tools.get_lead(session)
                if lead and getattr(lead, "first_name", ""):
                    text = agent._scrub_name_tic(text, lead.first_name)
                if not text:
                    text = "Sorry, I didn't catch that — could you say that again?"
            session.messages.append({"role": "assistant", "content": text})
            agent._append_turn(session, "assistant", text)
            return text

        fallback = "Let me have someone from the team follow up with you. Thanks for your time!"
        agent._append_turn(session, "assistant", fallback)
        return fallback
