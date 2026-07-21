"""
Brain resolution (Phase 1.5) — deterministic precedence, always recording WHY a brain was chosen.

Precedence: manual per-call override -> agent -> tenant -> platform default. (Agent-level is reserved:
AgentPrompt has no brain field yet.) Mirrors the config-resolution style of
voice.agent.select_active_prompt / voice.tenancy helpers. A requested-but-unconfigured provider does
NOT silently switch here — `available` is returned so the caller decides (a manual call surfaces an
error; an automatic call may apply a fallback).
"""
from voice import tenancy

from . import registry


def is_available(provider: str) -> bool:
    """Whether the provider has credentials configured, so it can actually run a call."""
    if provider == "openai":
        return bool(tenancy.openai_key())
    if provider == "gemini":
        return bool(tenancy.gemini_key())
    return False


def resolve_brain(manual_override: str = "", agent=None, tenant=None) -> dict:
    """Return {provider, model, runtime, source, available} for this call."""
    provider, model, source = "", "", ""

    if manual_override and registry.is_known_provider(manual_override):
        provider, source = manual_override, "manual_override"

    if not provider and agent is not None:
        ap = getattr(agent, "brain_provider", "") or ""
        if registry.is_known_provider(ap):
            provider, source = ap, "agent_default"
            model = getattr(agent, "brain_model", "") or ""

    if not provider and tenant is not None:
        cfg = getattr(tenant, "config", None)
        tp = (getattr(cfg, "brain_provider", "") or "") if cfg else ""
        if registry.is_known_provider(tp):
            provider, source = tp, "tenant_default"
            model = (getattr(cfg, "brain_model", "") or "") if cfg else ""

    if not provider:
        provider = tenancy.default_brain_provider()
        source = "platform_default"
    if not registry.is_known_provider(provider):
        provider, source = registry.DEFAULT_PROVIDER, "platform_default"

    # explicit model -> registry default ("" means the provider uses its own configured default,
    # e.g. tenancy.openai_model()).
    model = model or registry.default_model_for(provider)

    return {
        "provider": provider,
        "model": model,
        "runtime": registry.runtime_for(provider),
        "source": source,
        "available": is_available(provider),
    }
