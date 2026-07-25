"""
Eval-harness port + persistence, wired in Tier-2. The offline harness (voice/eval/*) and the
`eval_agent` command were parked because two symbols were missing:
  * voice.tenancy.active_prompt   (harness monkeypatches it to pin a prompt)
  * voice.agent._base_prompt(tenant, prompt_obj)   (2-arg; harness fingerprints the pinned text)
Both now exist. run_harness itself makes live OpenAI calls (can't run in CI), so these cover the
no-network seams: prompt selection, the pin context manager, the fingerprint, and EvalRun/
EvalResult persistence.

Run with:  python manage.py test api.tests.test_eval_harness
"""
import hashlib

from django.test import TestCase

from api.tests.test_isolation import _make_tenant
from crm.models import AgentPrompt, EvalResult, EvalRun
from voice import agent, tenancy
from voice.eval import harness, report


class ActivePromptSelectionTests(TestCase):
    def setUp(self):
        self.tenant, _ = _make_tenant("eval_ap")

    def test_none_active_returns_none(self):
        self.assertIsNone(tenancy.active_prompt(self.tenant))
        self.assertIsNone(tenancy.active_prompt(None))

    def test_single_active_returned(self):
        p = AgentPrompt.objects.create(tenant=self.tenant, name="a", content="x",
                                       version=1, is_active=True)
        self.assertEqual(tenancy.active_prompt(self.tenant), p)

    def test_several_active_picks_one_from_the_pool(self):
        a = AgentPrompt.objects.create(tenant=self.tenant, name="a", content="x",
                                       version=1, is_active=True, weight=1)
        b = AgentPrompt.objects.create(tenant=self.tenant, name="b", content="y",
                                       version=2, is_active=True, weight=5)
        picked = {tenancy.active_prompt(self.tenant).id for _ in range(20)}
        self.assertTrue(picked <= {a.id, b.id})   # only ever from the active pool
        self.assertTrue(picked)                    # and it always returns something


class BasePromptResolutionTests(TestCase):
    def setUp(self):
        self.tenant, _ = _make_tenant("eval_bp")

    def test_explicit_prompt_obj_wins(self):
        p = AgentPrompt.objects.create(tenant=self.tenant, name="a",
                                       content="PINNED CONTENT", version=1)
        # OUR _base_prompt takes an explicit override_content STRING (agent.init_session passes
        # the selected AgentPrompt's .content); that override wins over tenant config/default.
        self.assertEqual(agent._base_prompt(self.tenant, p.content), "PINNED CONTENT")

    def test_falls_back_to_tenantconfig_then_default(self):
        cfg = self.tenant.config
        cfg.agent_prompt = "TENANT PROMPT"
        cfg.save(update_fields=["agent_prompt"])
        self.assertEqual(agent._base_prompt(self.tenant, None), "TENANT PROMPT")
        cfg.agent_prompt = ""
        cfg.save(update_fields=["agent_prompt"])
        self.assertEqual(agent._base_prompt(self.tenant, None), agent._default_prompt())


class PinnedPromptContextTests(TestCase):
    def setUp(self):
        self.tenant, _ = _make_tenant("eval_pin")

    def test_pin_swaps_and_restores_active_prompt(self):
        orig = tenancy.active_prompt
        pinned = AgentPrompt.objects.create(tenant=self.tenant, name="p", content="c", version=1)
        with harness._pinned_prompt(pinned):
            self.assertIs(tenancy.active_prompt(self.tenant), pinned)
        self.assertIs(tenancy.active_prompt, orig)   # restored on exit

    def test_fingerprint_uses_pinned_content(self):
        pinned = AgentPrompt.objects.create(tenant=self.tenant, name="Coastal",
                                            content="THE PINNED BASE", version=3)
        meta = harness._fingerprint(self.tenant, pinned)
        self.assertEqual(meta["prompt_sha"],
                         hashlib.sha256(b"THE PINNED BASE").hexdigest()[:12])
        self.assertEqual(meta["agent_prompt_id"], pinned.id)
        self.assertIn("Coastal", meta["source"])
        self.assertIn("v3", meta["source"])


class _FakeReport:
    """Stands in for harness.ScenarioReport — persist_run only reads these attributes."""
    def __init__(self, sid, verdict):
        self.scenario_id = sid
        self.verdict = verdict
        self.det = {"greeting": {"rate": 1.0}}
        self.judge = {"grounding": {"median": 80}}
        self.errors = []


class PersistRunTests(TestCase):
    def test_persist_run_writes_evalrun_and_results(self):
        tenant, _ = _make_tenant("eval_persist")
        prompt = AgentPrompt.objects.create(tenant=tenant, name="v1", content="x", version=1)
        meta = {
            "agent_prompt_id": prompt.id, "source": "AgentPrompt#%d v1" % prompt.id,
            "prompt_sha": "abc123", "agent_model": "gpt-4o-mini", "judge_model": "gpt-4o",
            "samples": 5, "git": "deadbeef", "no_judge": False,
        }
        reports = [_FakeReport("greeting_flow", "PASS"), _FakeReport("grounding", "FAIL")]

        run = report.persist_run(meta, reports, "WARN")

        self.assertEqual(EvalRun.objects.count(), 1)
        self.assertEqual(run.prompt_id, prompt.id)
        self.assertEqual(run.overall, "WARN")
        self.assertEqual(run.samples, 5)
        self.assertEqual(run.agent_model, "gpt-4o-mini")
        self.assertEqual(run.totals, {"pass": 1, "warn": 0, "fail": 1, "partial": 0})
        self.assertEqual(EvalResult.objects.filter(run=run).count(), 2)
        verdicts = set(EvalResult.objects.filter(run=run).values_list("verdict", flat=True))
        self.assertEqual(verdicts, {"PASS", "FAIL"})
