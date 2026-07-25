"""
Tier-2d: live prompt A/B selection. init_session picks the tenant's active AgentPrompt for the
call and records its id; postcall.save_call stamps it onto CallLog.prompt so prompt_report has
real data. init_session / save_call build the prompt and write the CallLog with no OpenAI call
(the network is only agent.respond), so both seams are testable offline.

Run with:  python manage.py test api.tests.test_prompt_live_selection
"""
from django.test import TestCase

from api.tests.test_isolation import _auth_client, _make_lead, _make_tenant
from crm.models import AgentPrompt, CallLog
from voice import agent
from voice.state import Session


class InitSessionPromptSelectionTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("live_sel")
        self.lead = _make_lead(self.tenant, 900)

    def _session(self):
        return Session(call_sid="cs-live-1", lead_id=self.lead.id,
                       tenant_id=self.tenant.id, phone=self.lead.phone, provider="telnyx")

    def test_active_prompt_is_used_and_stamped(self):
        p = AgentPrompt.objects.create(tenant=self.tenant, name="Alpha",
                                       content="LIVE PROMPT ALPHA CONTENT", version=1, is_active=True)
        session = self._session()
        agent.init_session(session)
        self.assertIn("LIVE PROMPT ALPHA CONTENT", session.messages[0]["content"])
        self.assertEqual(session.llm_meta["agent_prompt_id"], p.id)

    def test_no_active_prompt_stamps_none_and_falls_back(self):
        session = self._session()
        agent.init_session(session)
        self.assertIsNone(session.llm_meta["agent_prompt_id"])
        # Fell back to the bundled/default base — not the (absent) A/B version.
        self.assertTrue(session.messages[0]["content"])


class SaveCallStampsPromptTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("live_save")
        self.lead = _make_lead(self.tenant, 901)
        self.prompt = AgentPrompt.objects.create(tenant=self.tenant, name="v1",
                                                  content="x", version=1, is_active=True)

    def _session(self, agent_prompt_id):
        s = Session(call_sid="cs-save-1", lead_id=self.lead.id, tenant_id=self.tenant.id,
                    phone=self.lead.phone, provider="telnyx", is_test=True,
                    transcript=[("user", "hi"), ("assistant", "hello")])
        s.llm_meta = {"prompt_version": "abc123", "agent_prompt_id": agent_prompt_id}
        return s

    def test_calllog_is_stamped_with_the_selected_prompt(self):
        from voice.postcall import save_call

        save_call(self._session(self.prompt.id))
        cl = CallLog.objects.get(retell_call_id="telnyx:cs-save-1")
        self.assertEqual(cl.prompt_id, self.prompt.id)
        self.assertEqual(cl.prompt_version, "abc123")

    def test_calllog_prompt_null_when_no_version_selected(self):
        from voice.postcall import save_call

        save_call(self._session(None))
        cl = CallLog.objects.get(retell_call_id="telnyx:cs-save-1")
        self.assertIsNone(cl.prompt_id)


class PromptReportEndToEndTests(TestCase):
    """The payoff: a call stamped by the live path shows up in prompt_report."""

    def test_stamped_call_appears_in_report(self):
        tenant, user = _make_tenant("live_e2e")
        lead = _make_lead(tenant, 902)
        prompt = AgentPrompt.objects.create(tenant=tenant, name="v1", content="x",
                                            version=1, is_active=True)
        CallLog.objects.create(tenant=tenant, lead=lead, call_type="qualify",
                               status="ended", prompt=prompt)
        resp = _auth_client(user).get("/api/prompts/report")
        self.assertEqual(resp.status_code, 200)
        ids = [r["prompt_id"] for r in resp.data["report"]]
        self.assertIn(prompt.id, ids)
