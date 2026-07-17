"""
Import smoke test (Phase 1C — import & runtime-boundary cleanup).

The merged tree deliberately carries PARKED modules (fork-side views/tasks that are not
routed and may reference models that do not exist here yet — see
docs/repository/PARKED_MODULE_INVENTORY). This file pins the runtime boundary from the
other side: every module that IS part of the intended runtime surface must import
cleanly, so broken parked code can never silently break Django/relay startup, and any
future import-time regression fails loudly here with the module named.

Run with:  python manage.py test api.tests.test_import_smoke
"""
import importlib
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

# The intended-runtime surface: URLconfs, the DRF views they route, the FastAPI relay,
# the live agent brain + its tools, and the booking/scheduling services they call.
# (Parked modules — tenants/prompt_views.py, crm/tasks_analysis.py, api/billing.py, … —
# are intentionally NOT here: they are unrouted and may not import until their models
# are ported in a later phase.)
INTENDED_RUNTIME_MODULES = (
    "config.urls",
    "api.views",
    "api.urls",
    "tenants.urls",
    "tenants.config_views",
    "tenants.kb_views",
    "tenants.sheets_views",
    "voice.relay_server",
    "voice.agent",
    "voice.tools",
    "crm.services.scheduling",
    "crm.services.booking",
)


class ImportSmokeTests(SimpleTestCase):
    """No DB — importing runtime modules must never require one."""

    def test_intended_runtime_modules_import(self):
        for dotted in INTENDED_RUNTIME_MODULES:
            with self.subTest(module=dotted):
                module = importlib.import_module(dotted)
                self.assertIsNotNone(module, f"{dotted} imported as None")

    def test_system_checks_clean(self):
        # `manage.py check` is the closest cheap proxy for "the app can boot": it loads
        # every AppConfig, the URLconf, and runs Django's system checks. call_command
        # raises SystemCheckError on any ERROR-level issue.
        call_command("check", stdout=StringIO(), stderr=StringIO())


class QuarantinedCommandBoundaryTests(SimpleTestCase):
    """Incomplete management commands must degrade controlled, never crash at import.

    Management-command modules are imported by manage.py's own machinery (help text,
    autocomplete, call_command), so a module-level import of an unported model turns one
    parked feature into a broken toolchain. Covers the Phase 1C fix to migrate_prompts.
    """

    def test_migrate_prompts_module_imports_without_agentprompt(self):
        # Regression guard: this module used to do `from crm.models import AgentPrompt`
        # at module level and crashed with a raw ImportError traceback when loaded.
        module = importlib.import_module("crm.management.commands.migrate_prompts")
        self.assertTrue(hasattr(module, "Command"))

    def test_migrate_prompts_raises_controlled_commanderror(self):
        try:
            from crm.models import AgentPrompt  # noqa: F401
        except ImportError:
            pass
        else:
            self.skipTest("AgentPrompt has been ported — the quarantine guard no longer "
                          "applies; update migrate_prompts tests in the Agent Governance "
                          "phase.")
        with self.assertRaises(CommandError) as ctx:
            call_command("migrate_prompts")
        message = str(ctx.exception)
        # The operator-facing message must say WHAT is missing and WHERE the plan lives.
        self.assertIn("AgentPrompt", message)
        self.assertIn("PARKED_MODULE_INVENTORY", message)
        self.assertIn("Agent Governance", message)

    def test_eval_agent_module_imports_without_agentprompt(self):
        # eval_agent already uses the lazy-import pattern (_resolve_prompt); pin that it
        # stays load-safe on a tree without AgentPrompt/EvalRun.
        module = importlib.import_module("crm.management.commands.eval_agent")
        self.assertTrue(hasattr(module, "Command"))
