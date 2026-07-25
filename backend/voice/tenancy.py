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


# ── Multi-brain runtime (Phase 1.5) — platform-level Gemini creds + default brain ──

def gemini_key() -> str:
    ps = _platform()
    if ps and getattr(ps, "gemini_api_key", ""):
        return ps.gemini_api_key
    import os
    return os.environ.get("GEMINI_API_KEY", "") or os.environ.get("GOOGLE_API_KEY", "")


def gemini_model() -> str:
    ps = _platform()
    if ps and getattr(ps, "gemini_model", ""):
        return ps.gemini_model
    # Single source of truth for the newest default (see voice/brains/registry.py).
    from voice.brains import registry
    return registry.default_model_for("gemini") or "gemini-2.5-flash"


def default_brain_provider() -> str:
    ps = _platform()
    return (getattr(ps, "default_brain_provider", "") if ps else "") or "openai"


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


# Compliance default (go-live): every call must disclose recording + AI identity up front.
# Recording is unconditional (carrier-level), so absent a tenant override we speak this rather than
# nothing — disclosure that never happens isn't disclosure. A tenant can override the exact wording
# via TenantConfig.recording_disclosure.
DEFAULT_DISCLOSURE = "Quick heads up — this call is recorded, and you're speaking with an AI assistant."

# The AI-identity half of the disclosure is NOT overridable (S0-2). A tenant may reword the
# notice — jurisdictions differ on the recording wording — but every jurisdiction we sell into
# requires the caller be told they are talking to a machine, so a custom disclosure that omits
# it gets this sentence appended rather than silently replacing the default outright.
AI_IDENTITY_NOTICE = "You're also speaking with an AI assistant."
_AI_IDENTITY_MARKERS = (
    "ai assistant", "a.i. assistant", "ai agent", "ai representative", "artificial intelligence",
    "automated assistant", "virtual assistant", "automated system", "digital assistant",
)


def discloses_ai_identity(text: str) -> bool:
    """True when `text` already tells the caller they are speaking with an AI."""
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _AI_IDENTITY_MARKERS)


def greeting(tenant, lead, direction: str = "outbound") -> str:
    """The first spoken line. Per-tenant welcome, else a personalized default. A recording + AI
    disclosure is spoken FIRST, before any greeting — disclosure that comes after pleasantries isn't
    disclosure. The tenant's own `recording_disclosure` wins for the recording wording, but the
    AI-identity notice is always present: a custom disclosure that omits it gets it appended.

    `direction` shapes the DEFAULT greeting only: an inbound caller dialed us, so the
    outbound "calling on behalf of…" opener is wrong for them. A tenant's custom
    welcome_greeting is used verbatim for both directions (their wording, their choice)."""
    cfg = config_for(tenant)
    name = f" {lead.first_name}" if lead and getattr(lead, "first_name", "") else ""
    disclosure = ((getattr(cfg, "recording_disclosure", "") or "").strip() if cfg else "") or DEFAULT_DISCLOSURE
    if not disclosure.endswith((".", "!", "?")):
        disclosure += "."
    if not discloses_ai_identity(disclosure):
        disclosure += f" {AI_IDENTITY_NOTICE}"
    disclosure += " "
    if cfg and cfg.welcome_greeting:
        # Allow a {name} placeholder in the tenant's custom greeting.
        return disclosure + cfg.welcome_greeting.replace("{name}", name.strip())
    agent = (cfg.agent_name if cfg and cfg.agent_name else "Hailey")
    biz = (cfg.business_name if cfg and cfg.business_name else "Jahid Khan with Coldwell Banker")
    if direction == "inbound":
        # Receptionist opener — the caller reached us, so thank them for calling and invite
        # their reason, rather than announcing an outbound call.
        return (f"{disclosure}Hi{name}, thanks for calling {biz}. This is {agent} — "
                f"how can I help you today?")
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
    t = settings.TELNYX
    # If the tenant configured its own Telnyx API key, use the tenant creds, falling back to the
    # global env per-field for any value the tenant left blank.
    if cfg and getattr(cfg, "telnyx_api_key", ""):
        return (
            cfg.telnyx_api_key,
            getattr(cfg, "telnyx_from_number", "") or t.get("FROM_NUMBER", ""),
            getattr(cfg, "telnyx_texml_app_id", "") or t.get("TEXML_APP_ID", ""),
        )
    return t.get("API_KEY", ""), t.get("FROM_NUMBER", ""), t.get("TEXML_APP_ID", "")


def telnyx_recording_creds(tenant, account_sid_hint: str = ""):
    """(api_key, account_sid) for Telnyx call recording, resolved per-tenant with fallbacks:
    api_key   = tenant's telnyx_api_key → global TELNYX API_KEY
    account_sid = the AccountSid Telnyx sent on THIS call's TeXML fetch (account_sid_hint) →
                  tenant's saved telnyx_account_sid → global TELNYX ACCOUNT_SID.
    The live hint wins: it is the exact account id the compat Recordings URL for this specific
    call expects, and it is authoritative even if a stale/wrong value was hand-entered in
    Settings. We fall back to the saved/global value only when the fetch didn't carry one.
    The TeXML Recordings API needs the ACCOUNT sid; Telnyx supplies it on every TeXML request,
    so a tenant that configured only its API key still records."""
    cfg = config_for(tenant)
    t = settings.TELNYX
    api_key = (getattr(cfg, "telnyx_api_key", "") if cfg else "") or t.get("API_KEY", "")
    account_sid = (account_sid_hint
                   or (getattr(cfg, "telnyx_account_sid", "") if cfg else "")
                   or t.get("ACCOUNT_SID", ""))
    return api_key, account_sid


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
