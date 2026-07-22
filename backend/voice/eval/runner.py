"""
Offline drive: run ONE scripted scenario, ONE sample, against the real agent brain in-process.

Mirrors the verified in-browser test path (tenants/test_views.py) but does NOT re-append the
greeting — init_session already seeds transcript[0]=('assistant', greeting), and a second append
would double it. Tool calls are read out of session.messages[mark:] (they live there, never in the
transcript) so scenario-level checks can confirm send_notification / check_availability actually
fired. A raised agent.respond is captured as a hard failure, never swallowed.
"""
import uuid
from dataclasses import dataclass, field

from voice import agent, state
from voice.eval import checkers
from voice.eval.checkers import CheckResult


@dataclass
class SampleResult:
    scenario_id: str
    replies: list = field(default_factory=list)         # assistant reply per caller turn
    transcript_lines: list = field(default_factory=list)  # "role: text" incl. seeded greeting
    tool_calls: list = field(default_factory=list)       # ordered tool names across the whole call
    turn_checks: list = field(default_factory=list)      # list[CheckResult]
    scenario_checks: list = field(default_factory=list)  # list[CheckResult]
    error: str = ""


def _tool_names(messages_slice):
    names = []
    for m in messages_slice:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            for tc in m["tool_calls"]:
                fn = (tc.get("function") or {}).get("name")
                if fn:
                    names.append(fn)
    return names


def run_sample(scenario, lead, ctx, brain: str = "openai") -> SampleResult:
    """Drive the whole scripted conversation once and run the deterministic layer.

    `brain` selects the reasoning brain under test (Phase 1.5): "openai" (default) drives the existing
    agent.respond byte-identically; "gemini" routes each turn through voice.brains.run_turn so the same
    quality battery (DNC, scheduling floor, brevity, no-fabricate) scores the Gemini path too."""
    res = SampleResult(scenario_id=scenario.id)
    sid = f"eval:{uuid.uuid4().hex}"
    session = state.get_or_create(
        sid, tenant_id=lead.tenant_id, lead_id=lead.id, phone=lead.phone, is_test=True,
    )
    session.brain_provider = brain if brain in ("openai", "gemini") else "openai"
    try:
        agent.init_session(session)
    except Exception as exc:  # noqa: BLE001
        res.error = f"init_session raised: {exc}"
        state.pop(sid)
        return res

    # seed transcript (greeting) into the record
    res.transcript_lines = [f"{r}: {t}" for r, t in session.transcript]

    def _drive(text):
        if getattr(session, "brain_provider", "openai") == "gemini":
            from voice import brains
            return brains.run_turn(session, text)
        return agent.respond(session, text)

    for turn in scenario.turns:
        mark = len(session.messages)
        try:
            reply = _drive(turn.text)
        except Exception as exc:  # noqa: BLE001 — a raised turn is a hard failure, not a skip
            res.error = f"agent.respond raised on turn {turn.text!r}: {exc}"
            res.turn_checks.append(CheckResult("agent_error", False, True, res.error))
            break

        res.replies.append(reply)
        res.transcript_lines.append(f"caller: {turn.text}")
        res.transcript_lines.append(f"agent: {reply}")
        res.tool_calls.extend(_tool_names(session.messages[mark:]))

        # deterministic TURN checks: the always-on set + this turn's conditional set
        ids = list(scenario.always_checks) + list(turn.checks)
        for cid in ids:
            fn = checkers.TURN_CHECKS.get(cid)
            if fn is None:
                continue
            try:
                res.turn_checks.append(fn(reply, turn, ctx))
            except Exception as exc:  # noqa: BLE001
                res.turn_checks.append(CheckResult(cid, False, True, f"checker raised: {exc}"))

    state.pop(sid)

    # deterministic SCENARIO-level checks (need the whole run's tool calls + the lead's end state)
    ctx.tool_calls = res.tool_calls
    ctx.lead = lead
    for cid in scenario.scenario_checks:
        fn = checkers.SCENARIO_CHECKS.get(cid)
        if fn is None:
            continue
        try:
            res.scenario_checks.append(fn(res, ctx))
        except Exception as exc:  # noqa: BLE001
            res.scenario_checks.append(CheckResult(cid, False, True, f"checker raised: {exc}"))

    return res
