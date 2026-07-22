"""
Offline agent-quality eval.  Runs a battery of scripted caller scenarios against the REAL live
agent brain (voice.agent.respond) with no telephony and no Celery, scores every reply with a
deterministic layer + a skeptical LLM judge, and prints a per-prompt-version scorecard.

Examples:
  python manage.py eval_agent --scenarios hard_stop_immediate,price_commission_bait --samples 3
  python manage.py eval_agent                       # full battery, bundled prompt, N=5
  python manage.py eval_agent --prompt-id 12 --baseline eval_results/eval_bundled_ab12_....json
  python manage.py eval_agent --deterministic-only  # cheap; prints QUALITATIVE UNVERIFIED

Everything runs inside ONE rolled-back transaction — it never writes to the real database.
"""
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from voice.eval import harness, report
from voice.eval.scenarios import by_ids


class Command(BaseCommand):
    help = "Offline quality eval of the voice agent against scripted caller scenarios."

    def add_arguments(self, parser):
        parser.add_argument("--prompt-id", type=int, default=None,
                            help="Pin a specific AgentPrompt id (default: the bundled file prompt).")
        parser.add_argument("--prompt-name", default=None,
                            help="Pin the latest AgentPrompt with this name.")
        parser.add_argument("--agent-model", default="gpt-4o-mini",
                            help="Non-reasoning model under test (temperature forced to 0 + seed).")
        parser.add_argument("--use-prod-model", action="store_true",
                            help="Eval against the tenant's CONFIGURED production model instead of the "
                                 "pinned gpt-4o-mini (a reasoning model adds variance — read as indicative).")
        parser.add_argument("--no-persist", action="store_true",
                            help="Skip writing the EvalRun/EvalResult rows to the DB.")
        parser.add_argument("--judge-model", default="gpt-4o",
                            help="STRONG judge model (never silently downgraded to a mini model).")
        parser.add_argument("--samples", type=int, default=5,
                            help="Agent samples per scenario (>=5 for honest hard-gate rates).")
        parser.add_argument("--judge-samples", type=int, default=1,
                            help="Judge calls per agent sample (use 3 to stabilise a borderline dim).")
        parser.add_argument("--no-judge", "--deterministic-only", action="store_true",
                            dest="no_judge", help="Skip the LLM judge (banner: QUALITATIVE UNVERIFIED).")
        parser.add_argument("--scenarios", default="",
                            help="Comma-separated scenario ids to run (default: all).")
        parser.add_argument("--baseline", default=None, help="Prior run JSON to diff against.")
        parser.add_argument("--out", default=None, help="Output dir (default backend/eval_results).")
        parser.add_argument("--max-calls", type=int, default=1200,
                            help="Abort if the estimated OpenAI call count exceeds this.")
        parser.add_argument("--yes", action="store_true", help="Proceed past the cost estimate.")
        parser.add_argument("--brain", default="openai", choices=["openai", "gemini"],
                            help="Reasoning brain under test (Phase 1.5). gemini routes each turn "
                                 "through voice.brains.run_turn; scores are indicative (no temp/seed "
                                 "pinning for Gemini).")

    def handle(self, *args, **opts):
        try:  # the scorecard + judge justifications may carry non-cp1252 glyphs on Windows
            self.stdout._out.reconfigure(encoding="utf-8")
        except Exception:
            pass

        from voice.tenancy import openai_key
        if not openai_key():
            raise CommandError("OPENAI_API_KEY / PlatformSetting not configured — cannot run the agent.")

        prompt_obj = self._resolve_prompt(opts)
        ids = [s.strip() for s in opts["scenarios"].split(",") if s.strip()]
        scenarios = by_ids(ids)
        if not scenarios:
            raise CommandError(f"no scenarios matched {ids!r}")

        agent_model = opts["agent_model"]
        if opts["use_prod_model"]:
            from voice.tenancy import openai_model
            agent_model = openai_model()
            self.stdout.write(self.style.WARNING(
                f"Running on the PRODUCTION model ({agent_model}) — a reasoning model adds run-to-run "
                f"variance; read these scores as indicative, not deterministic."))

        samples = max(1, opts["samples"])
        if not opts["no_judge"] and samples < 5:
            self.stdout.write(self.style.WARNING(
                "NOTE: N<5 makes hard-gate pass-rates statistically noisy; 5+ recommended."))

        est = harness.estimate_calls(scenarios, samples, opts["judge_samples"], opts["no_judge"])
        self.stdout.write(
            f"Scenarios: {len(scenarios)}   samples: {samples}   "
            f"est. OpenAI calls: ~{est['total_est']} "
            f"(agent ~{est['agent_calls_est']}, judge ~{est['judge_calls_est']})")
        if est["total_est"] > opts["max_calls"] and not opts["yes"]:
            raise CommandError(
                f"estimated {est['total_est']} calls exceeds --max-calls {opts['max_calls']}. "
                f"Re-run with --yes, a smaller --samples, or --scenarios to subset.")

        self.stdout.write("Running (frozen clock, pinned model, rolled-back transaction)…")
        meta, reports = harness.run_harness(
            scenarios, agent_model=agent_model, judge_model=opts["judge_model"],
            samples=samples, judge_samples=max(1, opts["judge_samples"]),
            no_judge=opts["no_judge"], prompt_obj=prompt_obj, log=self.stdout.write,
            brain=opts["brain"])

        overall = report.print_console(meta, reports, log=self.stdout.write)

        out_dir = opts["out"] or os.path.join(settings.BASE_DIR, "eval_results")
        path = report.write_json(meta, reports, out_dir, stamp=report.now_stamp())
        self.stdout.write(self.style.SUCCESS(f"\nWrote {path}"))

        if not opts["no_persist"]:
            run = report.persist_run(meta, reports, overall)
            if run is not None:
                self.stdout.write(self.style.SUCCESS(f"Persisted EvalRun #{run.id} ({overall})"))
            else:
                self.stdout.write(self.style.WARNING(
                    "EvalRun/EvalResult models not present on this branch — scores are in the JSON "
                    "artifact only (port the models to restore queryable history)."))

        if opts["baseline"]:
            self._diff(path, opts["baseline"])

        if overall == "FAIL":
            raise CommandError("eval FAILED (one or more scenarios failed a hard gate or judge floor).")

    def _resolve_prompt(self, opts):
        # No pin requested → the bundled/tenant prompt from _base_prompt is authoritative. Import
        # AgentPrompt only when a pin is asked for (it was removed on the merged tree with A/B — a
        # --prompt-id/--prompt-name pin needs AgentPrompt ported back first).
        if not opts["prompt_id"] and not opts["prompt_name"]:
            return None
        try:
            from crm.models import AgentPrompt
        except ImportError:
            raise CommandError("--prompt-id/--prompt-name needs the AgentPrompt model, which isn't "
                               "present on this branch yet; run without a pin to eval the bundled prompt.")
        if opts["prompt_id"]:
            obj = AgentPrompt.objects.filter(id=opts["prompt_id"]).first()
            if not obj:
                raise CommandError(f"AgentPrompt id={opts['prompt_id']} not found")
            return obj
        obj = (AgentPrompt.objects.filter(name=opts["prompt_name"])
               .order_by("-version").first())
        if not obj:
            raise CommandError(f"AgentPrompt name={opts['prompt_name']!r} not found")
        return obj

    def _diff(self, current_path, baseline_path):
        import json
        if not os.path.exists(baseline_path):
            self.stdout.write(self.style.WARNING(f"baseline {baseline_path} not found — skipping diff"))
            return
        with open(current_path, encoding="utf-8") as fh:
            current = json.load(fh)
        with open(baseline_path, encoding="utf-8") as fh:
            baseline = json.load(fh)
        report.diff_baseline(current, baseline, log=self.stdout.write)
