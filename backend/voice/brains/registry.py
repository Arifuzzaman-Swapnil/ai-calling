"""
Model registry (Phase 1.5) — provider/model definitions kept OUT of business logic so availability
and recommended model IDs can change in one place (Gemini in particular ships new IDs often). Stage A
covers text + tool-calling; realtime/native-audio models are reserved for the Live runtime later.
"""

# provider -> {default model, models: {model_id: capabilities}, runtime}
BRAINS = {
    "openai": {
        "label": "OpenAI",
        "runtime": "carrier_text",
        "default_model": "",  # "" -> resolved from PlatformSetting.openai_model (tenancy.openai_model)
        "models": {
            "gpt-4o-mini": {"text": True, "tools": True, "realtime": False},
            "gpt-4o": {"text": True, "tools": True, "realtime": False},
        },
    },
    "gemini": {
        "label": "Gemini",
        "runtime": "carrier_text",
        # Newest GA flash model (verified against the live models.list for this account). Update as
        # Google ships newer GA IDs — see the "prefer latest models" rule. Preview IDs are registered
        # below but never the default.
        "default_model": "gemini-3.5-flash",
        "models": {
            "gemini-3.5-flash": {"text": True, "tools": True, "realtime": False},      # newest GA flash
            "gemini-flash-latest": {"text": True, "tools": True, "realtime": False},    # floating alias → newest flash
            "gemini-3.1-flash-lite": {"text": True, "tools": True, "realtime": False},  # GA, cheapest
            "gemini-3.1-pro-preview": {"text": True, "tools": True, "realtime": False}, # newest pro (preview)
            "gemini-pro-latest": {"text": True, "tools": True, "realtime": False},       # floating alias → newest pro
            "gemini-2.5-flash": {"text": True, "tools": True, "realtime": False},        # stable fallback
            "gemini-2.5-pro": {"text": True, "tools": True, "realtime": False},          # stable fallback
            # Reserved for the Live (native-audio) runtime — NOT used by the Stage-A text brain:
            "gemini-live-2.5-flash-native-audio": {"text": True, "tools": True, "realtime": True},
        },
    },
}

DEFAULT_PROVIDER = "openai"


def is_known_provider(provider: str) -> bool:
    return provider in BRAINS


def default_model_for(provider: str) -> str:
    return BRAINS.get(provider, {}).get("default_model", "")


def runtime_for(provider: str) -> str:
    return BRAINS.get(provider, {}).get("runtime", "carrier_text")
