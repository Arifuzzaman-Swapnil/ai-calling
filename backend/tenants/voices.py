"""Curated Twilio ConversationRelay TTS voices for the Settings voice picker (Part P2)."""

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
