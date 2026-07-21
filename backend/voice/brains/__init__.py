"""
Multi-brain calling runtime (Phase 1.5) — swappable reasoning brains (OpenAI / Gemini) that share the
exact same tool + business layer (voice.tools.run_tool). Purely additive: the existing OpenAI path is
unchanged and remains the default; this layer is engaged only when a non-default brain is selected.
"""
from .registry import BRAINS, DEFAULT_PROVIDER, is_known_provider
from .resolve import is_available, resolve_brain
from .router import get_brain, run_turn

__all__ = [
    "BRAINS", "DEFAULT_PROVIDER", "is_known_provider",
    "is_available", "resolve_brain",
    "get_brain", "run_turn",
]
