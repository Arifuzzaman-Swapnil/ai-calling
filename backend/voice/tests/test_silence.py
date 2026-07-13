"""Turn-taking / silence watchdog in the ConversationRelay loop."""
import asyncio
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from voice import relay_server
from voice import state as state_mod


class FakeWS:
    """Minimal ConversationRelay WebSocket: replays queued frames, then blocks (== silence)."""
    def __init__(self, frames):
        self._frames = list(frames)
        self.sent = []
        self.query_params = {}

    async def accept(self):
        pass

    async def receive_json(self):
        if self._frames:
            return self._frames.pop(0)
        await asyncio.sleep(3600)  # no more frames → the caller has gone quiet

    async def send_json(self, m):
        self.sent.append(m)


class SilenceWatchdogTests(SimpleTestCase):
    def test_nudge_then_graceful_end(self):
        sess = state_mod.Session(call_sid="c1", tenant_id=1, transcript=[("assistant", "Hi there")])
        run_tool = MagicMock(return_value="Noted.")
        ws = FakeWS([{"type": "setup", "callSid": "c1"}])

        async def go():
            with patch.object(relay_server.state, "get_or_create", return_value=sess), \
                 patch.object(relay_server.agent, "init_session"), \
                 patch.object(relay_server.state, "save"), \
                 patch.object(relay_server.tools, "run_tool", run_tool), \
                 patch.object(relay_server, "_finalize"), \
                 patch.object(relay_server, "_speech_seconds", lambda t: 0.0), \
                 patch.object(relay_server, "_SILENCE_NUDGE_S", 0.05), \
                 patch.object(relay_server, "_SILENCE_END_S", 0.05):
                await asyncio.wait_for(relay_server.relay(ws), timeout=5)

        asyncio.run(go())

        tokens = [m.get("token") for m in ws.sent]
        self.assertIn(relay_server._SILENCE_NUDGE_LINE, tokens)   # nudged once
        self.assertIn(relay_server._SILENCE_END_LINE, tokens)     # then wrapped up
        self.assertLess(tokens.index(relay_server._SILENCE_NUDGE_LINE),
                        tokens.index(relay_server._SILENCE_END_LINE))
        # the silent hang-up is logged for the team
        self.assertTrue(any(c.args[1] == "send_notification" for c in run_tool.call_args_list))

    def test_engaged_caller_is_answered_before_any_nudge(self):
        """A caller who is speaking gets answered — the silence nudge never pre-empts a real turn."""
        sess = state_mod.Session(call_sid="c2", tenant_id=1, transcript=[("assistant", "Hi")])
        ws = FakeWS([
            {"type": "setup", "callSid": "c2"},
            {"type": "prompt", "voicePrompt": "yes, I'm here — I'd like to book", "last": True},
        ])

        async def go():
            with patch.object(relay_server.state, "get_or_create", return_value=sess), \
                 patch.object(relay_server.agent, "init_session"), \
                 patch.object(relay_server.agent, "respond", return_value="Great, how can I help?"), \
                 patch.object(relay_server.state, "save"), \
                 patch.object(relay_server, "_finalize"), \
                 patch.object(relay_server, "_speech_seconds", lambda t: 0.0), \
                 patch.object(relay_server, "_SILENCE_NUDGE_S", 0.05), \
                 patch.object(relay_server, "_SILENCE_END_S", 0.05):
                await asyncio.wait_for(relay_server.relay(ws), timeout=5)

        asyncio.run(go())
        tokens = [m.get("token") for m in ws.sent]
        self.assertIn("Great, how can I help?", tokens)   # the caller's turn was answered
        # the reply lands BEFORE any silence nudge — an engaged caller is never pre-empted
        self.assertLess(tokens.index("Great, how can I help?"),
                        tokens.index(relay_server._SILENCE_NUDGE_LINE))
