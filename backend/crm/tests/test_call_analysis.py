"""Real-call scoring wire-up: the analysis fires (eager, off-thread) and surfaces via the API."""
import json
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from crm.models import CallAnalysis, CallLog, Lead
from crm.serializers import CallLogSerializer
from crm.tasks_analysis import analyze_call_quality, run_call_analysis
from tenants.models import Tenant, TenantConfig


class CallAnalysisWireTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create(username="qa_owner", email="q@example.com")
        self.tenant = Tenant.objects.create(owner=user, name="QA", slug="qa-t")
        TenantConfig.objects.create(tenant=self.tenant)  # enable_ai_scoring defaults True now
        self.lead = Lead.objects.create(tenant=self.tenant, first_name="Dana", lead_source="test")
        self.call = CallLog.objects.create(
            tenant=self.tenant, lead=self.lead, status="ended",
            transcript="agent: Hi there.\ncaller: What areas do you serve?\nagent: The Boston metro.")

    def test_enable_ai_scoring_defaults_on(self):
        self.assertTrue(self.tenant.config.enable_ai_scoring)

    def test_serializer_analysis_none_when_unscored(self):
        self.assertIsNone(CallLogSerializer(self.call).data["analysis"])

    def test_serializer_exposes_analysis(self):
        CallAnalysis.objects.create(call_log=self.call, ai_score=88, hallucination_detected=True,
                                    objection_handling_score=70, improvement_suggestions="Be concise.")
        data = CallLogSerializer(self.call).data["analysis"]
        self.assertEqual(data["ai_score"], 88)
        self.assertTrue(data["hallucination_detected"])
        self.assertEqual(data["improvement_suggestions"], "Be concise.")

    def test_analyze_creates_row(self):
        fake_resp = MagicMock()
        fake_resp.choices[0].message.content = json.dumps({
            "ai_score": 91, "hallucination_detected": False,
            "objection_handling_score": 80, "improvement_suggestions": "Great call."})
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = fake_resp
        with patch("openai.OpenAI", return_value=fake_client), \
             patch("crm.tasks_analysis.openai_key", return_value="sk-test"):
            analyze_call_quality.apply(args=[self.call.id])
        row = CallAnalysis.objects.get(call_log=self.call)
        self.assertEqual(row.ai_score, 91)
        self.assertEqual(row.improvement_suggestions, "Great call.")

    def test_scoring_gate_off_skips(self):
        self.tenant.config.enable_ai_scoring = False
        self.tenant.config.save(update_fields=["enable_ai_scoring"])
        with patch("crm.tasks_analysis.openai_key", return_value="sk-test") as key:
            analyze_call_quality.apply(args=[self.call.id])
        self.assertFalse(CallAnalysis.objects.filter(call_log=self.call).exists())

    def test_run_call_analysis_dispatches_daemon_thread(self):
        # eager path offloads to a daemon thread so it never blocks call teardown
        with patch("threading.Thread") as Thread:
            run_call_analysis(self.call.id, extract=True)
        self.assertTrue(Thread.called)
        self.assertTrue(Thread.call_args.kwargs.get("daemon"))
        Thread.return_value.start.assert_called_once()

    def _score(self, ai_score, hallucination=False):
        fake_resp = MagicMock()
        fake_resp.choices[0].message.content = json.dumps({
            "ai_score": ai_score, "hallucination_detected": hallucination,
            "objection_handling_score": 60, "improvement_suggestions": "..."})
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = fake_resp
        with patch("openai.OpenAI", return_value=fake_client), \
             patch("crm.tasks_analysis.openai_key", return_value="sk-test"), \
             patch("tenants.webhooks.fire_webhook") as wh:
            analyze_call_quality.apply(args=[self.call.id])
        return wh

    def test_low_score_fires_quality_alert(self):
        wh = self._score(ai_score=35)
        wh.assert_called_once()
        self.assertEqual(wh.call_args.args[1], "call.quality_alert")

    def test_hallucination_fires_quality_alert_even_if_score_ok(self):
        wh = self._score(ai_score=85, hallucination=True)
        wh.assert_called_once()

    def test_good_score_no_alert(self):
        wh = self._score(ai_score=90)
        wh.assert_not_called()
