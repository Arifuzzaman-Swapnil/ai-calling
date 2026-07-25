"""
TwiML/TeXML parity tests (Phase 1G).

api.views.sample_twiml (Django) and voice.relay_server (FastAPI) each used to keep a
hand-maintained copy of the sample-TwiML builder, and the DIVERGENCE between the copies
is what let an attribute-injection bug ship unnoticed. The fix made voice/twiml_safe.py
the single shared renderer; this file pins that contract:

  * the same inputs produce byte-identical safe output from both endpoints,
  * both endpoints demonstrably render THROUGH voice.twiml_safe (no local copies),
  * unknown voice → <Hangup/>, provider allowlist enforced, & in free text escaped.

The relay handler is invoked directly (asyncio.run on the coroutine with a stub request),
NOT via fastapi's TestClient: instantiating TestClient fires the app's startup hook,
which launches the real background scheduler thread (see RelayTwimlInjectionTests).

Run with:  python manage.py test api.tests.test_twiml_parity
"""
import asyncio
import xml.etree.ElementTree as ET
from unittest.mock import patch

from django.test import TestCase

from tenants.voices import TELNYX_VALID_IDS, VALID_IDS
from voice.twiml_safe import SAFE_HANGUP, sample_twiml_xml

DJANGO_URL = "/api/voice/sample-twiml"

# The canonical injection payload from the original bug report: a `"` closes the voice
# attribute and the rest is parsed by the carrier as sibling markup.
EVIL_VOICE = 'x"/><Redirect>http://evil</Redirect><Say voice="y'


class _StubRelayRequest:
    """Duck-typed stand-in for fastapi.Request — the sample-twiml handler reads
    ``.query_params`` (a mapping), ``.headers`` (for the Telnyx signature check), and
    awaits ``.form()`` / ``.body()``. Unsigned by design: an empty body + no signature
    headers means verify_telnyx_signature() returns False, so the recording side effect
    is skipped and the handler returns the same TwiML the Django twin does."""

    def __init__(self, params):
        self.query_params = params
        self.headers = {}

    async def form(self):
        return {}

    async def body(self):
        return b""


def _relay_get(params) -> str:
    """Drive the relay's /voice/sample-twiml coroutine directly; returns the body text."""
    from voice import relay_server

    resp = asyncio.run(relay_server.sample_twiml(_StubRelayRequest(params)))
    return resp.body.decode()


class SampleTwimlParityTests(TestCase):
    """Same inputs → identical bytes from the Django endpoint, the relay endpoint, and
    the shared renderer itself."""

    def _django_get(self, params) -> str:
        return self.client.get(DJANGO_URL, params).content.decode()

    def test_unknown_voice_renders_safe_hangup_on_both(self):
        params = {"voice": "not-a-real-voice", "text": "Hi"}
        self.assertEqual(self._django_get(params), SAFE_HANGUP)
        self.assertEqual(_relay_get(params), SAFE_HANGUP)
        self.assertIn("<Hangup/>", SAFE_HANGUP)

    def test_injection_payload_neutralized_identically_on_both(self):
        params = {"voice": EVIL_VOICE, "text": "Hi"}
        body_django = self._django_get(params)
        body_relay = _relay_get(params)
        self.assertEqual(body_django, body_relay)
        self.assertEqual(body_django, SAFE_HANGUP)
        self.assertIsNone(ET.fromstring(body_django).find(".//Redirect"))

    def test_known_voices_render_identically_on_both(self):
        """One id per catalog (Twilio + Telnyx), text with every XML metacharacter.
        Ids come from the catalogs so extending them can't break this."""
        text = 'Tom & Jerry <hi> "quoted"'
        for vid in (sorted(VALID_IDS)[0], sorted(TELNYX_VALID_IDS)[0]):
            with self.subTest(voice=vid):
                params = {"voice": vid, "text": text}
                expected = sample_twiml_xml(vid, text)
                self.assertEqual(self._django_get(params), expected)
                self.assertEqual(_relay_get(params), expected)
                # The & is escaped, not raw: the markup parses, and the payload
                # round-trips as DATA.
                say = ET.fromstring(expected).find(".//Say")
                self.assertEqual(say.text, text)
                self.assertEqual(say.get("voice"), vid)

    def test_both_endpoints_render_through_twiml_safe(self):
        """Patch the shared renderer: BOTH endpoints must reflect the patched output —
        proof neither keeps a hand-maintained copy (the original bug's precondition)."""
        vid = sorted(VALID_IDS)[0]
        sentinel = '<?xml version="1.0"?><Response><!--twiml-safe-sentinel--></Response>'
        with patch("voice.twiml_safe.sample_twiml_xml", return_value=sentinel) as shared:
            body_django = self._django_get({"voice": vid, "text": "x"})
            body_relay = _relay_get({"voice": vid, "text": "x"})
        self.assertEqual(body_django, sentinel)
        self.assertEqual(body_relay, sentinel)
        self.assertEqual(shared.call_count, 2)

    def test_unknown_voice_hangup_comes_from_the_shared_constant(self):
        """The refusal path is shared too: both endpoints emit voice.twiml_safe's
        SAFE_HANGUP verbatim, so hardening it hardens both."""
        with patch("voice.twiml_safe.SAFE_HANGUP",
                   '<?xml version="1.0"?><Response><!--hangup-sentinel--><Hangup/></Response>') as sent:
            body_django = self._django_get({"voice": "nope"})
            body_relay = _relay_get({"voice": "nope"})
        self.assertEqual(body_django, sent)
        self.assertEqual(body_relay, sent)


class RelayConnectTwimlSafetyTests(TestCase):
    """The relay's live-call ConversationRelay markup (_twiml) upholds the same safe-
    output contract the shared renderer enforces for the sample endpoints."""

    def test_provider_outside_allowlist_never_echoed(self):
        from voice.relay_server import _twiml

        evil = 'evil"/><Dial>+15550000000</Dial><Parameter name="x" value="'
        xml, _, _ = _twiml(None, None, "", evil, "")
        root = ET.fromstring(xml)  # well-formed despite the payload
        self.assertIsNone(root.find(".//Dial"))
        self.assertNotIn("evil", xml)
        rendered = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
        # Falls back to an allowlisted provider (env-dependent default) — membership,
        # not a literal.
        self.assertIn(rendered["provider"], ("twilio", "telnyx"))

    def test_ampersand_in_greeting_escaped_not_raw(self):
        from django.contrib.auth.models import User

        from tenants.models import Tenant, TenantConfig
        from voice.relay_server import _twiml

        user = User.objects.create_user(username="parity-amp@t.com", password="x")
        tenant = Tenant.objects.create(owner=user, name="Parity & Co", slug="parity-amp",
                                       status=Tenant.Status.TRIAL)
        TenantConfig.objects.create(tenant=tenant,
                                    welcome_greeting="Sales & Lettings — hi {name}!")
        xml, _, _ = _twiml(None, tenant.id, "", "twilio", "")
        # The serialized markup carries the escaped form and still parses; the greeting
        # round-trips verbatim as attribute DATA — the right assertion for an
        # escape-based fix (a stripping "fix" would fail it).
        self.assertIn("&amp;", xml)
        relay = ET.fromstring(xml).find(".//ConversationRelay")
        # Greeting is now prefixed with the compliance disclosure (T0.1); the custom part is the suffix.
        self.assertTrue(relay.get("welcomeGreeting").endswith("Sales & Lettings — hi !"))
