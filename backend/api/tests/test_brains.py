"""Unit tests for the multi-brain layer (Phase 1.5/1.6) — the schema/message transforms and the
brain-resolution precedence. Network-free: exercises the pure functions, no live Gemini/OpenAI calls."""
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from voice.brains import gemini_brain as gb
from voice.brains import registry, resolve
from voice import tools


def _chunk(content=None, tool_calls=None, usage=None):
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content, tool_calls=tool_calls))],
                           usage=usage)


def _tcdelta(index, id=None, name=None, args=None):
    return SimpleNamespace(index=index, id=id, function=SimpleNamespace(name=name, arguments=args))


def _fake_client(chunks):
    create = mock.Mock(return_value=iter(chunks))
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


class ConvertSchemaTests(TestCase):
    def test_uppercases_types_recursively(self):
        s = {"type": "object", "properties": {
            "date": {"type": "string"},
            "opts": {"type": "array", "items": {"type": "string"}},
            "nested": {"type": "object", "properties": {"x": {"type": "number"}}},
        }}
        c = gb._convert_schema(s)
        self.assertEqual(c["type"], "OBJECT")
        self.assertEqual(c["properties"]["date"]["type"], "STRING")
        self.assertEqual(c["properties"]["opts"]["type"], "ARRAY")
        self.assertEqual(c["properties"]["opts"]["items"]["type"], "STRING")
        self.assertEqual(c["properties"]["nested"]["properties"]["x"]["type"], "NUMBER")


class GeminiToolsTests(TestCase):
    def test_all_tools_convert_and_no_arg_tools_get_none_params(self):
        decls = gb._gemini_tools()[0].function_declarations
        self.assertEqual(len(decls), len(tools.OPENAI_TOOLS))
        by_name = {d.name: d for d in decls}
        # no-argument tools must have parameters=None (Gemini rejects OBJECT with empty properties)
        self.assertIsNone(by_name["note_hesitation"].parameters)
        self.assertIsNone(by_name["transfer_call"].parameters)
        # a parameterized tool keeps its schema
        self.assertIsNotNone(by_name["check_availability"].parameters)


class TranslateTests(TestCase):
    def test_system_folds_and_roles_map(self):
        msgs = [
            {"role": "system", "content": "You are Ava."},
            {"role": "system", "content": "[LANGUAGE] Speak Spanish."},
            {"role": "user", "content": "Hola"},
            {"role": "assistant", "content": "Tengo el martes libre."},
            {"role": "user", "content": "Perfecto"},
        ]
        sysi, contents = gb._translate(msgs)
        self.assertIn("You are Ava.", sysi)
        self.assertIn("Speak Spanish", sysi)
        self.assertEqual([c.role for c in contents], ["user", "model", "user"])
        self.assertEqual([c.parts[0].text for c in contents], ["Hola", "Tengo el martes libre.", "Perfecto"])

    def test_tool_history_preserved_and_paired(self):
        # An assistant tool_call turn + its tool result must translate to a model functionCall turn
        # followed by a user functionResponse turn (so Gemini can progress hold->finalize).
        msgs = [
            {"role": "user", "content": "book thursday 2pm"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "hold_appointment_slot", "type": "function",
                 "function": {"name": "hold_appointment_slot",
                              "arguments": '{"date": "2026-07-23", "time": "2:00 PM"}'}}]},
            {"role": "tool", "tool_call_id": "hold_appointment_slot", "content": '{"result": "slot_held"}'},
            {"role": "assistant", "content": "Confirm your name?"},
        ]
        _, contents = gb._translate(msgs)
        roles = [c.role for c in contents]
        self.assertEqual(roles, ["user", "model", "user", "model"])
        call_names = [p.function_call.name for p in contents[1].parts if getattr(p, "function_call", None)]
        resp_names = [p.function_response.name for p in contents[2].parts if getattr(p, "function_response", None)]
        self.assertEqual(call_names, ["hold_appointment_slot"])
        self.assertEqual(resp_names, ["hold_appointment_slot"])


class OpenAIStreamTests(TestCase):
    """T2.1 — the streaming reassembly: emit text chunks, reassemble tool_calls, capture usage."""

    def test_text_streams_and_emits(self):
        from voice import agent
        toks = []
        chunks = [_chunk(content="Hi "), _chunk(content="there"),
                  _chunk(usage=SimpleNamespace(total_tokens=10))]
        msg, streamed, usage = agent._stream_completion(_fake_client(chunks), "gpt-4o-mini", [], toks.append)
        self.assertEqual(msg.content, "Hi there")
        self.assertTrue(streamed)
        self.assertEqual(toks, ["Hi ", "there"])
        self.assertIsNone(msg.tool_calls)
        self.assertEqual(usage.total_tokens, 10)

    def test_tool_calls_reassembled_across_chunks_no_emit(self):
        from voice import agent
        toks = []
        chunks = [
            _chunk(tool_calls=[_tcdelta(0, id="call_1", name="check_availability", args='{"da')]),
            _chunk(tool_calls=[_tcdelta(0, args='te":"2026-07-23"}')]),
        ]
        msg, streamed, _ = agent._stream_completion(_fake_client(chunks), "gpt-4o-mini", [], toks.append)
        self.assertFalse(streamed)
        self.assertEqual(toks, [])  # a tool hop must not speak
        self.assertEqual(len(msg.tool_calls), 1)
        tc = msg.tool_calls[0]
        self.assertEqual(tc.id, "call_1")
        self.assertEqual(tc.function.name, "check_availability")
        self.assertEqual(tc.function.arguments, '{"date":"2026-07-23"}')
        self.assertEqual(tc.model_dump(), {"id": "call_1", "type": "function",
                         "function": {"name": "check_availability", "arguments": '{"date":"2026-07-23"}'}})


class RegistryTests(TestCase):
    def test_default_provider_and_known(self):
        self.assertEqual(registry.DEFAULT_PROVIDER, "openai")
        self.assertTrue(registry.is_known_provider("openai"))
        self.assertTrue(registry.is_known_provider("gemini"))
        self.assertFalse(registry.is_known_provider("claude"))
        # newest GA flash is the Gemini default (discovered, not a stale id)
        self.assertEqual(registry.default_model_for("gemini"), "gemini-3.5-flash")


class ResolveBrainTests(TestCase):
    """Precedence manual > agent > tenant > platform default, with source + availability recorded."""

    def _cfg(self, provider="", model=""):
        return type("Cfg", (), {"brain_provider": provider, "brain_model": model})()

    def _tenant(self, provider="", model=""):
        return type("T", (), {"config": self._cfg(provider, model)})()

    def test_platform_default_when_nothing_set(self):
        with mock.patch("voice.tenancy.default_brain_provider", return_value="openai"), \
             mock.patch("voice.brains.resolve.is_available", return_value=True):
            r = resolve.resolve_brain()
        self.assertEqual(r["provider"], "openai")
        self.assertEqual(r["source"], "platform_default")

    def test_manual_override_beats_tenant(self):
        with mock.patch("voice.brains.resolve.is_available", return_value=True):
            r = resolve.resolve_brain(manual_override="gemini", tenant=self._tenant("openai"))
        self.assertEqual(r["provider"], "gemini")
        self.assertEqual(r["source"], "manual_override")

    def test_tenant_default_when_no_override(self):
        with mock.patch("voice.brains.resolve.is_available", return_value=True):
            r = resolve.resolve_brain(tenant=self._tenant("gemini", "gemini-2.5-pro"))
        self.assertEqual(r["provider"], "gemini")
        self.assertEqual(r["source"], "tenant_default")
        self.assertEqual(r["model"], "gemini-2.5-pro")

    def test_unknown_manual_falls_back_to_default(self):
        with mock.patch("voice.tenancy.default_brain_provider", return_value="openai"), \
             mock.patch("voice.brains.resolve.is_available", return_value=True):
            r = resolve.resolve_brain(manual_override="claude")
        self.assertEqual(r["provider"], "openai")

    def test_availability_reported_not_switched(self):
        # An explicit choice for an unconfigured provider keeps the provider but reports available=False
        # (the caller decides — dial refuses, relay degrades). resolve does NOT silently switch.
        with mock.patch("voice.tenancy.gemini_key", return_value=""):
            r = resolve.resolve_brain(manual_override="gemini")
        self.assertEqual(r["provider"], "gemini")
        self.assertFalse(r["available"])
