"""
OpenAIBrainProvider — a thin adapter over the EXISTING, unchanged voice.agent.respond().

No OpenAI logic is moved or copied here. The current respond() stays the single source of truth for
the OpenAI brain; this just presents it through the BrainProvider interface so the router can treat
both brains uniformly. (In practice the relay still calls agent.respond directly for the default
path — this adapter exists for the registry/router and future symmetry.)
"""
from .base import BrainProvider


class OpenAIBrainProvider(BrainProvider):
    provider = "openai"

    def run_turn(self, session, user_text: str, on_tool_start=None, on_token=None) -> str:
        from voice import agent  # local import to avoid any import cycle at module load

        # on_token is accepted for interface symmetry but ignored: the OpenAI path (agent.respond)
        # returns the whole reply and the relay speaks it as one message (streaming is Gemini-only).
        return agent.respond(session, user_text, on_tool_start)
