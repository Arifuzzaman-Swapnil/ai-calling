"""
Brain router (Phase 1.5) — pick the provider for a session and run one turn through it.

The relay only routes here when a NON-default brain is explicitly selected; the default OpenAI path
stays a direct `agent.respond` call (see relay_server). This keeps the existing behavior byte-identical
and makes the new layer purely additive.
"""
import logging

logger = logging.getLogger(__name__)


def get_brain(provider: str):
    """Return a BrainProvider instance for the given provider key."""
    if provider == "gemini":
        from .gemini_brain import GeminiBrainProvider
        return GeminiBrainProvider()
    from .openai_brain import OpenAIBrainProvider
    return OpenAIBrainProvider()


_FALLBACK_LINE = "Sorry — I'm having a little trouble on my end. Could you say that again?"


def run_turn(session, user_text: str, on_tool_start=None, on_token=None) -> str:
    """Run one conversational turn through the session's selected brain. Never raises out of the turn:
    a brain-layer failure degrades to a controlled fallback line, so a call is never dropped by a
    provider error. `on_token(chunk)` streams the reply where the brain supports it (Gemini); brains
    that don't stream ignore it and the reply is returned whole.

    Mid-call fallback (T2.4, opt-in via settings.MIDCALL_BRAIN_FALLBACK): if the selected brain errors
    and the OTHER brain is configured, roll the partial turn back and retry it on the other brain once,
    then stick with it for the rest of the call — a provider outage degrades instead of dropping."""
    provider = getattr(session, "brain_provider", "openai") or "openai"
    checkpoint = len(getattr(session, "messages", []) or [])
    try:
        return get_brain(provider).run_turn(session, user_text, on_tool_start, on_token)
    except Exception:
        logger.exception("brain %s failed on a turn", provider)

    from django.conf import settings

    from .resolve import is_available
    other = "openai" if provider == "gemini" else "gemini"
    if getattr(settings, "MIDCALL_BRAIN_FALLBACK", False) and is_available(other):
        try:
            # Discard the failed turn's partial messages so the other brain re-runs it cleanly (both
            # brains append the user turn themselves — a canonical session.messages checkpoint/resume).
            if isinstance(getattr(session, "messages", None), list):
                del session.messages[checkpoint:]
            logger.warning("mid-call brain fallback %s -> %s", provider, other)
            session.brain_provider = other  # keep the working brain for the remainder of the call
            return get_brain(other).run_turn(session, user_text, on_tool_start, on_token)
        except Exception:
            logger.exception("fallback brain %s also failed", other)
    return _FALLBACK_LINE
