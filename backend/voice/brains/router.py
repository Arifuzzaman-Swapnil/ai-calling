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


def run_turn(session, user_text: str, on_tool_start=None, on_token=None) -> str:
    """Run one conversational turn through the session's selected brain. Never raises out of the turn:
    a brain-layer failure degrades to the same controlled fallback line the agents use, so a call is
    never dropped by a provider error. `on_token(chunk)` streams the reply where the brain supports it
    (Gemini); brains that don't stream simply ignore it and the reply is returned whole."""
    provider = getattr(session, "brain_provider", "openai") or "openai"
    try:
        return get_brain(provider).run_turn(session, user_text, on_tool_start, on_token)
    except Exception:
        logger.exception("brain %s failed on a turn", provider)
        return "Sorry — I'm having a little trouble on my end. Could you say that again?"
