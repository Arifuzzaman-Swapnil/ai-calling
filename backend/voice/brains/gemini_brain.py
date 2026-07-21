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

    def run_turn(self, session, user_text: str, on_tool_start=None) -> str:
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
        config = types.GenerateContentConfig(
            system_instruction=system_instruction or None,
            tools=_gemini_tools(),
            temperature=0.5,
        )

        # Decision-trace metadata, parity with agent.respond (persisted into CallLog.trace['llm']).
        meta = getattr(session, "llm_meta", None)
        if isinstance(meta, dict):
            meta["model"] = model

        for _ in range(_MAX_TOOL_HOPS):
            _t0 = time.monotonic()
            resp = client.models.generate_content(model=model, contents=contents, config=config)
            if isinstance(meta, dict):
                meta["turns"] = meta.get("turns", 0) + 1
                meta["llm_latency_ms_total"] = meta.get("llm_latency_ms_total", 0) + int(
                    (time.monotonic() - _t0) * 1000)
            _meter_gemini(session, resp)  # each hop is a distinct billable request
            cand = (resp.candidates or [None])[0]
            parts = (cand.content.parts if cand and cand.content else []) or []
            fcs = [p.function_call for p in parts if getattr(p, "function_call", None)]

            if fcs:
                if on_tool_start:
                    try:
                        on_tool_start([fc.name for fc in fcs])
                    except Exception:
                        logger.exception("on_tool_start failed (gemini)")
                    on_tool_start = None  # at most one filler per turn (mirrors agent.respond)
                contents.append(cand.content)  # preserve the model's functionCall turn
                # Keep any assistant preamble text emitted alongside the tool call, so the next turn's
                # re-translation retains it (cross-turn context parity with the OpenAI path).
                preamble = "".join((getattr(p, "text", "") or "") for p in parts).strip()
                session.messages.append({"role": "assistant", "content": preamble, "tool_calls": [
                    {"id": fc.name, "type": "function",
                     "function": {"name": fc.name, "arguments": json.dumps(dict(fc.args or {}))}}
                    for fc in fcs]})
                fr_parts = []
                for fc in fcs:
                    result = tools.run_tool(session, fc.name, dict(fc.args or {}))
                    session.messages.append({"role": "tool", "tool_call_id": fc.name, "content": result})
                    try:
                        response = json.loads(result)
                    except Exception:
                        response = {"result": result}
                    fr_parts.append(types.Part.from_function_response(name=fc.name, response=response))
                contents.append(types.Content(role="user", parts=fr_parts))
                continue

            text = "".join((getattr(p, "text", "") or "") for p in parts).strip()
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
