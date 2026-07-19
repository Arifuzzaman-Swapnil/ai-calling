"""
Multilingual support for the voice agent.

The main LLM is natively multilingual, so a single agent handles every language — this module only
holds the per-language STT/TTS config and the caller-country -> likely-language detection. Telnyx
ConversationRelay switches language mid-call via a `{"type":"language", ttsLanguage, transcriptionLanguage}`
WebSocket message; each language's TTS voice + Deepgram STT are declared as <Language> elements in the
TwiML at call setup.

Voice coverage (verified via the Telnyx TTS API): Telnyx.NaturalHD.astra cleanly speaks English,
Spanish, French and Chinese. Hindi/Bengali do NOT work on NaturalHD (non-native output), so they are
flagged supported=False — the agent offers a human callback in that language instead of faking the
accent, until a real voice (e.g. an ElevenLabs voice) is configured for them.
"""

_NATURALHD = "Telnyx.NaturalHD.astra"  # multilingual for en/es/fr/zh

# lang key -> config. `code` is the BCP-47 tag used in the <Language> element and the switch message.
LANGUAGES = {
    "en": {"code": "en",    "voice": _NATURALHD, "label": "English", "supported": True},
    "es": {"code": "es-ES", "voice": _NATURALHD, "label": "Spanish", "supported": True},
    "fr": {"code": "fr-FR", "voice": _NATURALHD, "label": "French",  "supported": True},
    "zh": {"code": "zh-CN", "voice": _NATURALHD, "label": "Chinese", "supported": True},
    # No working Telnyx NaturalHD voice yet — offered as a human-callback fallback, not spoken.
    "hi": {"code": "hi-IN", "voice": "",         "label": "Hindi",   "supported": False},
    "bn": {"code": "bn-IN", "voice": "",         "label": "Bengali", "supported": False},
}

DEFAULT_LANG = "en"
# What a tenant's agent may consider offering by default (supported ones are spoken; the rest fall
# back to a human callback). Overridable per tenant via TenantConfig.enabled_languages.
DEFAULT_ENABLED = ["en", "es", "fr", "zh", "hi", "bn"]

# ISO region (from the caller's phone number) -> language key. Unlisted regions default to English.
COUNTRY_TO_LANG = {
    "ES": "es", "MX": "es", "AR": "es", "CO": "es", "PE": "es", "CL": "es", "VE": "es",
    "EC": "es", "GT": "es", "DO": "es", "BO": "es", "HN": "es", "PY": "es", "SV": "es", "NI": "es",
    "FR": "fr", "BE": "fr", "MC": "fr", "LU": "fr",
    "CN": "zh", "TW": "zh", "HK": "zh", "MO": "zh", "SG": "zh",
    "IN": "hi", "BD": "bn",
}


def detect_language(phone: str) -> str:
    """Best guess at the caller's language from their phone number's country. Defaults to English."""
    if not phone:
        return DEFAULT_LANG
    try:
        import phonenumbers

        num = phonenumbers.parse(phone if phone.startswith("+") else "+" + phone, None)
        region = phonenumbers.region_code_for_number(num) or ""
    except Exception:
        return DEFAULT_LANG
    return COUNTRY_TO_LANG.get(region, DEFAULT_LANG)


_ALIASES = {
    "spanish": "es", "espanol": "es", "castellano": "es",
    "french": "fr", "francais": "fr",
    "chinese": "zh", "mandarin": "zh",
    "hindi": "hi", "bengali": "bn", "bangla": "bn", "english": "en",
}


def resolve_lang(value: str) -> str:
    """Map a loose language reference ('es', 'Spanish', 'es-ES', 'español') to a known key, or ''."""
    if not value:
        return ""
    v = value.strip().lower()
    if v in LANGUAGES:
        return v
    v_ascii = v.replace("ñ", "n").replace("ç", "c")
    if v_ascii in _ALIASES:
        return _ALIASES[v_ascii]
    for key, cfg in LANGUAGES.items():
        code = cfg["code"].lower()
        if v in (code, code.split("-")[0]):
            return key
    return ""


def is_known(lang: str) -> bool:
    return lang in LANGUAGES


def is_supported(lang: str) -> bool:
    """True if we have a working TTS voice for this language (else use the human-callback fallback)."""
    return bool(LANGUAGES.get(lang, {}).get("supported"))


def code_for(lang: str) -> str:
    return LANGUAGES.get(lang, LANGUAGES[DEFAULT_LANG])["code"]


def voice_for(lang: str) -> str:
    return LANGUAGES.get(lang, {}).get("voice") or LANGUAGES[DEFAULT_LANG]["voice"]


def label_for(lang: str) -> str:
    return LANGUAGES.get(lang, {}).get("label", lang)


def enabled_for(tenant) -> list:
    """Language keys this tenant's agent may offer (English always first). May include unsupported
    languages (Hindi/Bengali) — those are offered as a human-callback fallback, never spoken."""
    cfg = getattr(tenant, "config", None)
    raw = getattr(cfg, "enabled_languages", None) if cfg else None
    langs = raw if isinstance(raw, list) and raw else DEFAULT_ENABLED
    out, seen = [], set()
    for lang in ["en", *langs]:
        if lang != "en" and not is_known(lang):
            continue
        if lang not in seen:
            seen.add(lang)
            out.append(lang)
    return out


def twiml_languages(tenant) -> list:
    """The languages to declare as <Language> elements in the TwiML — enabled AND spoken (have a
    voice). Unsupported enabled languages are skipped here (they never become the TTS language)."""
    return [lang for lang in enabled_for(tenant) if is_supported(lang)]
