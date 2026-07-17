"""Safe TeXML/TwiML rendering shared by the Django API (api.views) and the FastAPI relay
(voice.relay_server).

Those two files each kept a hand-maintained copy of the sample-TeXML builder and neither
escaped its `voice` input, so a `"` in the query string closed the attribute and the rest
of the value was parsed by the carrier as sibling markup (an attacker-supplied <Redirect>
or <Dial> inside our <Response>). Keeping one copy here is part of the fix: the divergence
between the two copies is what let it go unnoticed.
"""
import logging
from xml.sax.saxutils import escape, quoteattr

from tenants.voices import TELNYX_VALID_IDS, VALID_IDS

logger = logging.getLogger(__name__)

SAFE_HANGUP = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'


def is_known_voice(voice: str) -> bool:
    """True only for a voice id in the curated Twilio/Telnyx catalogs (tenants.voices)."""
    return bool(voice) and (voice in VALID_IDS or voice in TELNYX_VALID_IDS)


def sample_twiml_xml(voice: str, text: str) -> str:
    """One-shot "speak this line, then hang up" markup for `generate_voice_samples`.

    An unknown voice id renders <Hangup/> rather than a 4xx: the consumer is the carrier,
    and an error body gives it no TeXML to act on (same reasoning as _handoff_twiml's
    <Hangup/> default). It does not fall back to the default voice either — that would
    record the default voice's audio and file it as the sample for the requested id, and
    a mislabeled sample is worse than a missing one.

    quoteattr() supplies its own surrounding quotes, so this must be `voice={...}` and
    never `voice="{...}"`.
    """
    if not is_known_voice(voice):
        logger.warning("sample_twiml: unknown voice id %r", (voice or "")[:80])
        return SAFE_HANGUP
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            f'<Response><Say voice={quoteattr(voice)}>{escape(text)}</Say>'
            '<Pause length="1"/><Hangup/></Response>')
