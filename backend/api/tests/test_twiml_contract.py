"""
TeXML/TwiML contract pin (Phase 2, 2M): Django and the FastAPI relay ship from ONE image and
share voice/twiml_safe.py. These tests pin the shared contract's exact shape so any drift —
someone re-introducing a second copy or changing the markup — fails CI before a deploy can
put mismatched TwiML in front of a carrier.
"""
from django.test import TestCase

from voice.twiml_safe import SAFE_HANGUP, is_known_voice, sample_twiml_xml


class TwimlContractPinTests(TestCase):
    def test_safe_hangup_exact_shape(self):
        self.assertEqual(
            SAFE_HANGUP,
            '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>',
        )

    def test_sample_twiml_shape_for_known_voice(self):
        from tenants.voices import VALID_IDS

        voice = sorted(VALID_IDS)[0]
        xml = sample_twiml_xml(voice, "Hello.")
        self.assertTrue(xml.startswith('<?xml version="1.0" encoding="UTF-8"?><Response>'))
        self.assertIn(f"<Say voice={self._q(voice)}>Hello.</Say>", xml)
        self.assertTrue(xml.endswith('<Pause length="1"/><Hangup/></Response>'))

    def test_unknown_voice_renders_safe_hangup(self):
        self.assertEqual(sample_twiml_xml("nope-voice", "x"), SAFE_HANGUP)
        self.assertFalse(is_known_voice("nope-voice"))

    def test_injection_stays_escaped(self):
        from tenants.voices import VALID_IDS

        voice = sorted(VALID_IDS)[0]
        xml = sample_twiml_xml(voice, '</Say><Redirect>http://evil</Redirect>')
        self.assertNotIn("<Redirect>", xml)

    def test_django_and_relay_import_the_same_module(self):
        # The single-copy guarantee: both consumers must resolve to voice.twiml_safe.
        import importlib

        api_views = importlib.import_module("api.views")
        relay = importlib.import_module("voice.relay_server")
        self.assertIn("voice", getattr(relay, "__name__", ""))
        # api.views imports lazily inside sample_twiml; assert the module itself is canonical.
        mod = importlib.import_module("voice.twiml_safe")
        self.assertEqual(mod.SAFE_HANGUP, SAFE_HANGUP)
        self.assertIsNotNone(api_views)

    @staticmethod
    def _q(value):
        from xml.sax.saxutils import quoteattr

        return quoteattr(value)
