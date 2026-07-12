"""Curated ConversationRelay TTS voices for the Settings voice picker (Part P2).

Twilio and Telnyx expose different voice catalogs, so each provider gets its own curated
list. The active provider (settings.VOICE["PROVIDER"], per-tenant override) decides which
list the Settings UI shows and which TenantConfig field (tts_voice / telnyx_tts_voice) is
edited. Preview audio for each id is a pre-recorded real-carrier sample — see
tenants.models.VoiceSample and the `generate_voice_samples` management command.
"""

VOICES = [
    {"id": "en-US-Journey-O", "label": "Journey (US, warm female)"},
    {"id": "en-US-Journey-D", "label": "Journey (US, male)"},
    {"id": "en-US-Aria", "label": "Aria (US, female)"},
    {"id": "en-US-Guy", "label": "Guy (US, male)"},
    {"id": "en-US-Jenny", "label": "Jenny (US, female)"},
    {"id": "en-GB-Sonia", "label": "Sonia (UK, female)"},
    {"id": "en-AU-Natasha", "label": "Natasha (AU, female)"},
]

VALID_IDS = {v["id"] for v in VOICES}

# Telnyx ConversationRelay voice catalog (see TELNYX_SETUP.md). Telnyx does not publish a
# single definitive voice-id list the way Twilio does — these are the ids confirmed against
# Telnyx's own docs/release notes at the time this was written. Before relying on this list in
# production, check the tenant's Telnyx portal / developers.telnyx.com/docs/voice for the
# current full catalog and extend it — an invalid id here breaks the call (it's interpolated
# straight into the TeXML `voice` attribute), so don't add ids that aren't confirmed to exist.
TELNYX_VOICES = [
    {"id": "Telnyx.Natural.abbie", "label": "Abbie (Natural)"},
    {"id": "Telnyx.NaturalHD.astra", "label": "Astra (NaturalHD)"},
    {"id": "Telnyx.NaturalHD.andersen_johan", "label": "Andersen Johan (NaturalHD)"},
]

TELNYX_VALID_IDS = {v["id"] for v in TELNYX_VOICES}
