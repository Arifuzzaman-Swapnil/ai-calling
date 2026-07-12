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


def voice_mode(tenant) -> str:
    cfg = config_for(tenant)
    if cfg and getattr(cfg, "voice_mode", ""):
        return cfg.voice_mode
    return settings.VOICE.get("MODE", "text")

def embed_model() -> str:
    ps = _platform()
    if ps and ps.embed_model:
        return ps.embed_model
    return settings.KB.get("EMBED_MODEL", "text-embedding-3-small")



# ── per-tenant voice/telephony config ──

def primary_language(tenant) -> str:
    cfg = config_for(tenant)
    if cfg and cfg.primary_language:
        return cfg.primary_language
    return "en-US"

def tts_voice(tenant) -> str:
    cfg = config_for(tenant)
    if cfg and cfg.tts_voice:
        return cfg.tts_voice
    return settings.VOICE.get("TTS_VOICE", "")


def greeting(tenant, lead) -> str:
    """The first spoken line. Per-tenant welcome, else a personalized default."""
    cfg = config_for(tenant)
    name = f" {lead.first_name}" if lead and getattr(lead, "first_name", "") else ""
    if cfg and cfg.welcome_greeting:
        # Allow a {name} placeholder in the tenant's custom greeting.
        return cfg.welcome_greeting.replace("{name}", name.strip())
    agent = (cfg.agent_name if cfg and cfg.agent_name else settings.VOICE.get("DEFAULT_AGENT_NAME", "Alex"))
    biz = (cfg.business_name if cfg and cfg.business_name else settings.VOICE.get("DEFAULT_BUSINESS_NAME", "our office"))
    # Warmer, more engaging opener: acknowledge WHY we're calling (their inquiry) and ask a light,
    # easy-to-answer opener — not a stiff "calling on behalf of". Reference the lead's interest if known.
    interest = ""
    if lead and getattr(lead, "service_interest", ""):
        try:
            interest = f" about {lead.get_service_interest_display().lower()}"
        except Exception:
            interest = ""
    return (f"Hi{name}, it's {agent} from {biz} — thanks for reaching out{interest}! "
            f"Do you have a quick minute?")

def active_prompt(tenant):
    """Return the currently selected active AgentPrompt for A/B testing."""
    if not tenant:
        return None
    from crm.models import AgentPrompt
    import random
    
    active_prompts = list(AgentPrompt.objects.filter(tenant=tenant, is_active=True))
    if not active_prompts:
        return None
        
    if len(active_prompts) == 1:
        return active_prompts[0]
        
    weights = [p.weight for p in active_prompts]
    return random.choices(active_prompts, weights=weights, k=1)[0]
    

def system_prompt(tenant) -> tuple[str, int | None]:
    """Return (prompt_content, prompt_id)"""
    prompt_obj = active_prompt(tenant)
    if prompt_obj:
        return prompt_obj.content, prompt_obj.id
        
    cfg = config_for(tenant)
    if cfg and cfg.agent_prompt:
        return cfg.agent_prompt, None
    return settings.VOICE.get("AGENT_PROMPT", ""), None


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


def realtime_voice(tenant) -> str:
    """OpenAI Realtime (speech-to-speech) voice, tenant override else platform default (Marin).
    GA voices: marin, cedar (recommended), alloy, ash, ballad, coral, echo, sage, shimmer, verse."""
    cfg = config_for(tenant)
    val = getattr(cfg, "realtime_voice", "") if cfg else ""
    return val or settings.VOICE.get("REALTIME_VOICE", "marin")


def telnyx_account_sid(tenant) -> str:
    """TeXML Account SID (per-account UUID) for in-flight transfers.

    Resolved from the SAME source as telnyx_creds so the account_sid always belongs to the same
    Telnyx account as the api_key: a tenant using its own Telnyx key+number uses its own
    account_sid only (never the platform's, which is a different account); otherwise the platform
    env value. Returns "" when a tenant with own creds hasn't set it → callers raise a clear
    config error rather than pairing a tenant key with a mismatched platform account_sid."""
    cfg = config_for(tenant)
    if cfg and getattr(cfg, "telnyx_api_key", "") and getattr(cfg, "telnyx_from_number", ""):
        return getattr(cfg, "telnyx_account_sid", "")
    return settings.TELNYX.get("ACCOUNT_SID", "")


def telnyx_voice(tenant) -> str:
    """ConversationRelay TTS voice for Telnyx (Telnyx voice ids), tenant override else global."""
    cfg = config_for(tenant)
    if cfg and getattr(cfg, "telnyx_tts_voice", ""):
        return cfg.telnyx_tts_voice
    return settings.TELNYX.get("TTS_VOICE", "")
