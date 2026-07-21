"""
Tier-3: OpenAI Realtime (speech-to-speech) port + wiring. The live audio bridge
(voice/realtime.py handle_stream) needs a real carrier media stream + OpenAI Realtime WS, so it
can't run in CI. These cover the no-network seams that were the actual port gaps:
  * tenancy.realtime_voice
  * tools.perform_transfer (carrier REST redirect, mocked)
  * transfer_call arming session.pending_transfer
  * relay_server._stream_twiml markup + the new routes being registered

Run with:  python manage.py test api.tests.test_realtime
"""
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from api.tests.test_isolation import _make_tenant
from voice import tenancy, tools
from voice.state import Session


class RealtimeVoiceTests(TestCase):
    def test_default_when_no_tenant_override(self):
        tenant, _ = _make_tenant("rt_voice")
        self.assertEqual(tenancy.realtime_voice(tenant), "marin")   # TenantConfig has no override
        self.assertEqual(tenancy.realtime_voice(None), "marin")

    @override_settings(VOICE={"REALTIME_VOICE": "cedar", "PROVIDER": "twilio"})
    def test_global_setting_override(self):
        self.assertEqual(tenancy.realtime_voice(None), "cedar")


class TransferArmingTests(TestCase):
    def test_transfer_call_arms_pending_transfer(self):
        tenant, _ = _make_tenant("rt_xfer")
        cfg = tenant.config
        cfg.transfer_number = "+15551230000"
        cfg.save(update_fields=["transfer_number"])
        session = Session(call_sid="CA1", tenant_id=tenant.id, provider="twilio")

        result = tools._transfer_call(session)

        self.assertTrue(session.pending_transfer)                       # realtime reads this
        self.assertEqual(session.pending_end, {"reason": "transfer", "to": "+15551230000"})
        self.assertEqual(result.code, "transfer_armed")


class PerformTransferTests(TestCase):
    def _session(self, **over):
        base = dict(call_sid="CA123", tenant_id=None, provider="twilio",
                    pending_end={"reason": "transfer", "to": "+15551234567"})
        base.update(over)
        return SimpleNamespace(**base)

    def test_no_number_returns_false(self):
        self.assertFalse(tools.perform_transfer(self._session(pending_end={})))

    def test_no_call_sid_returns_false(self):
        self.assertFalse(tools.perform_transfer(self._session(call_sid="")))

    def test_twilio_redirects_live_leg(self):
        fake_client = MagicMock()
        with patch("voice.tenancy.twilio_creds", return_value=("AC", "tok", "+1999")), \
                patch("twilio.rest.Client", return_value=fake_client):
            ok = tools.perform_transfer(self._session(provider="twilio"))
        self.assertTrue(ok)
        # redirected THIS call leg with fresh <Dial> TwiML
        fake_client.calls.assert_called_once_with("CA123")
        _, kwargs = fake_client.calls.return_value.update.call_args
        self.assertIn("<Dial>+15551234567</Dial>", kwargs["twiml"])

    @override_settings(TELNYX={"ACCOUNT_SID": "acc1"})
    def test_telnyx_posts_texml_update(self):
        resp = MagicMock(status_code=200)
        with patch("voice.tenancy.telnyx_creds", return_value=("key", "+1", "app")), \
                patch("requests.post", return_value=resp) as post:
            ok = tools.perform_transfer(self._session(provider="telnyx"))
        self.assertTrue(ok)
        url = post.call_args[0][0]
        self.assertIn("/texml/Accounts/acc1/Calls/CA123/Update.json", url)
        self.assertIn("<Dial>", post.call_args[1]["json"]["Texml"])

    def test_carrier_error_is_swallowed_to_false(self):
        with patch("voice.tenancy.twilio_creds", return_value=("AC", "tok", "+1")), \
                patch("twilio.rest.Client", side_effect=RuntimeError("boom")):
            self.assertFalse(tools.perform_transfer(self._session()))


class StreamTwimlTests(TestCase):
    def test_stream_markup_is_wellformed_and_targets_realtime_ws(self):
        from voice.relay_server import _stream_twiml

        xml = _stream_twiml(lead_id=42, tenant_id=7, provider="twilio")
        root = ET.fromstring(xml)
        stream = root.find(".//Stream")
        self.assertIsNotNone(stream)
        self.assertTrue(stream.get("url").endswith("/voice/relay-realtime"))
        params = {p.get("name"): p.get("value") for p in stream.findall("Parameter")}
        self.assertEqual(params["lead_id"], "42")
        self.assertEqual(params["tenant_id"], "7")
        self.assertEqual(params["provider"], "twilio")

    def test_unknown_provider_falls_back_to_allowlist(self):
        from voice.relay_server import _stream_twiml

        xml = _stream_twiml(lead_id=1, tenant_id=1, provider='"/><Dial>evil</Dial>')
        self.assertNotIn("<Dial>", xml)          # injection can't escape the attribute
        self.assertIsNotNone(ET.fromstring(xml)) # still well-formed


class RealtimeRoutesRegisteredTests(TestCase):
    def test_relay_app_exposes_realtime_routes(self):
        from voice.relay_server import app

        paths = {getattr(r, "path", None) for r in app.routes}
        self.assertIn("/voice/twiml-realtime", paths)
        self.assertIn("/voice/relay-realtime", paths)
        self.assertIn("/voice/twiml", paths)   # the original ConversationRelay path is untouched
