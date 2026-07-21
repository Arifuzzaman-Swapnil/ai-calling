"""
Per-tenant config + platform-key resolution for the voice runtime (Part P2).

Centralizes how the voice agent / relay / telephony read configuration:
- The OpenAI key is PLATFORM-level (one key, PlatformSetting) with an env fallback.
- Voice/prompt/Twilio config is PER-TENANT (TenantConfig) with sensible fallbacks.
Every lookup degrades gracefully to the legacy global settings.* so single-tenant
dev keeps working before any tenant config is filled in.
"""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)


def resolve_tenant(tenant_id):
    """Return a Tenant for an id (or None)."""
    if not tenant_id:
        return None
    from tenants.models import Tenant

    return Tenant.objects.filter(id=tenant_id).first()


def config_for(tenant):
    """Return the tenant's TenantConfig, or None."""
    if tenant is None:
        return None
    return getattr(tenant, "config", None)


# ── platform OpenAI key (global) ──

def _platform():
    from tenants.models import PlatformSetting

    try:
        return PlatformSetting.load()
    except Exception:
        return None


def openai_key() -> str:
    ps = _platform()
    if ps and ps.openai_api_key:
        return ps.openai_api_key
    return settings.VOICE.get("OPENAI_API_KEY", "")


def openai_model() -> str:
    ps = _platform()
    if ps and ps.openai_model:
        return ps.openai_model
    return settings.VOICE.get("OPENAI_MODEL", "gpt-4o-mini")


def embed_model() -> str:
    ps = _platform()
    if ps and ps.embed_model:
        return ps.embed_model
    return settings.KB.get("EMBED_MODEL", "text-embedding-3-small")


# ── per-tenant voice/telephony config ──

def tts_voice(tenant) -> str:
    cfg = config_for(tenant)
    if cfg and cfg.tts_voice:
        return cfg.tts_voice
    return settings.VOICE.get("TTS_VOICE", "")


def greeting(tenant, lead) -> str:
    """The first spoken line. Per-tenant welcome, else a personalized default. When the
    tenant has a recording disclosure configured (Part P2.8) it is spoken FIRST, before
    any greeting — disclosure that comes after pleasantries isn't disclosure."""
    cfg = config_for(tenant)
    name = f" {lead.first_name}" if lead and getattr(lead, "first_name", "") else ""
    disclosure = ""
    if cfg and getattr(cfg, "recording_disclosure", ""):
        disclosure = cfg.recording_disclosure.strip()
        if disclosure and not disclosure.endswith((".", "!", "?")):
            disclosure += "."
        disclosure += " "
    if cfg and cfg.welcome_greeting:
        # Allow a {name} placeholder in the tenant's custom greeting.
        return disclosure + cfg.welcome_greeting.replace("{name}", name.strip())
    agent = (cfg.agent_name if cfg and cfg.agent_name else "Hailey")
    biz = (cfg.business_name if cfg and cfg.business_name else "Jahid Khan with Coldwell Banker")
    return (f"{disclosure}Hi{name}, this is {agent} calling on behalf of {biz}. "
            f"Is now a good time for a quick chat?")


def twilio_creds(tenant):
    """(account_sid, auth_token, from_number) for a tenant, else global settings."""
    cfg = config_for(tenant)
    if cfg and cfg.twilio_configured:
        return cfg.twilio_account_sid, cfg.twilio_auth_token, cfg.twilio_from_number
    t = settings.TWILIO
    return t.get("ACCOUNT_SID", ""), t.get("AUTH_TOKEN", ""), t.get("FROM_NUMBER", "")


def telnyx_creds(tenant):
    """(api_key, from_number, texml_app_id) for a tenant, else global settings.

    Per-tenant Telnyx fields are optional (read via getattr so this works whether or
    not TenantConfig defines them); falls back to the global settings.TELNYX block.
    """
    cfg = config_for(tenant)
    if cfg and getattr(cfg, "telnyx_api_key", "") and getattr(cfg, "telnyx_from_number", ""):
        return (
            cfg.telnyx_api_key,
            cfg.telnyx_from_number,
            getattr(cfg, "telnyx_texml_app_id", "") or settings.TELNYX.get("TEXML_APP_ID", ""),
        )
    t = settings.TELNYX
    return t.get("API_KEY", ""), t.get("FROM_NUMBER", ""), t.get("TEXML_APP_ID", "")


def telnyx_voice(tenant) -> str:
    """ConversationRelay TTS voice for Telnyx (Telnyx voice ids), tenant override else global."""
    cfg = config_for(tenant)
    if cfg and getattr(cfg, "telnyx_tts_voice", ""):
        return cfg.telnyx_tts_voice
    return settings.TELNYX.get("TTS_VOICE", "")


def realtime_voice(tenant) -> str:
    """OpenAI Realtime API voice id (speech-to-speech), tenant override else global default.

    Realtime voices are a fixed OpenAI set (e.g. 'marin', 'cedar', 'alloy'); this is distinct
    from tts_voice/telnyx_voice, which are the carrier's ConversationRelay TTS voice ids.
    TenantConfig may not define `realtime_voice` yet, so it is read via getattr.
    """
    cfg = config_for(tenant)
    if cfg and getattr(cfg, "realtime_voice", ""):
        return cfg.realtime_voice
    return settings.VOICE.get("REALTIME_VOICE", "marin")


# ── per-tenant prompt A/B selection ──

def active_prompt(tenant):
    """Pick the AgentPrompt version this call should run, or None to fall back to
    TenantConfig.agent_prompt / the bundled default (see voice.agent._base_prompt).

    No active version → None. One active → that one. Several active → a weighted-random pick
    (the A/B pool; `weight` is the relative share). The eval harness monkeypatches this to pin
    a specific version, so keep it a plain module-level function.
    """
    if tenant is None:
        return None
    from crm.models import AgentPrompt

    active = list(AgentPrompt.objects.filter(tenant=tenant, is_active=True))
    if not active:
        return None
    if len(active) == 1:
        return active[0]
    import random

    return random.choices(active, weights=[max(1, p.weight) for p in active], k=1)[0]
