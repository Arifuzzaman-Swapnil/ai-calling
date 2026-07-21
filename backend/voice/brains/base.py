"""
BrainProvider — the reasoning "brain" behind a call, made swappable (Phase 1.5).

Both providers run ONE conversational turn and MUST route every side effect through the shared
`voice.tools.run_tool` (the one authorized tool/business layer) — there is no provider-specific
booking/DNC/etc. The OpenAI provider simply delegates to the existing, unchanged
`voice.agent.respond`; the Gemini provider is the new implementation. The current carrier-text runtime
is request/response (final transcript in -> reply text out), so `run_turn` is the whole contract; the
finer start/send/interrupt/end interface is only needed for the streaming Live runtime (reserved).
"""
from abc import ABC, abstractmethod


class BrainProvider(ABC):
    #: registry key, e.g. "openai" / "gemini"
    provider: str = ""

    @abstractmethod
    def run_turn(self, session, user_text: str, on_tool_start=None) -> str:
        """Feed the caller's utterance, run any tool calls (via voice.tools.run_tool), and return the
        assistant's spoken reply text. Must keep `session.messages` + transcript in the canonical
        shape so recording / QA / postcall keep working regardless of which brain ran."""
        raise NotImplementedError
