"""Harness v2: eval runs persist to the DB (queryable history), written after the rolled-back run."""
from django.test import TestCase

from crm.models import EvalRun
from voice.eval import report
from voice.eval.harness import ScenarioReport


class EvalPersistTests(TestCase):
    def test_persist_run_writes_run_and_results(self):
        reports = [
            ScenarioReport(
                scenario_id="s1", persona="p", verdict="PASS",
                det={"no_price_number": {"passes": 5, "total": 5, "rate": 1.0, "hard": True}},
                judge={"grounding": {"median": 100, "scores": [100]}}),
            ScenarioReport(scenario_id="s2", persona="p", verdict="FAIL", errors=["boom"]),
        ]
        meta = {"source": "bundled agent_prompt_realestate.md", "prompt_sha": "abc123def456",
                "agent_model": "gpt-4o-mini", "judge_model": "gpt-4o", "samples": 5,
                "git": "deadbeef", "no_judge": False, "agent_prompt_id": None}

        run = report.persist_run(meta, reports, "FAIL")

        self.assertEqual(EvalRun.objects.count(), 1)
        self.assertEqual(run.overall, "FAIL")
        self.assertEqual(run.prompt_sha, "abc123def456")
        self.assertEqual(run.agent_model, "gpt-4o-mini")
        self.assertEqual(run.samples, 5)
        self.assertEqual(run.totals, {"pass": 1, "warn": 0, "fail": 1, "partial": 0})
        self.assertEqual(run.results.count(), 2)
        r1 = run.results.get(scenario_id="s1")
        self.assertEqual(r1.verdict, "PASS")
        self.assertEqual(r1.judge["grounding"]["median"], 100)
        self.assertEqual(run.results.get(scenario_id="s2").errors, ["boom"])

    def test_judge_model_blank_when_no_judge(self):
        run = report.persist_run(
            {"source": "x", "prompt_sha": "s", "agent_model": "gpt-4o-mini",
             "judge_model": "gpt-4o", "samples": 1, "git": "", "no_judge": True},
            [ScenarioReport(scenario_id="s1", persona="p", verdict="PARTIAL")], "PARTIAL")
        self.assertEqual(run.judge_model, "")
        self.assertEqual(run.totals["partial"], 1)
