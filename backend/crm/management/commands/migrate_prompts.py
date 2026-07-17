"""
QUARANTINED (Phase 1C): migrates legacy TenantConfig.agent_prompt text into versioned
AgentPrompt rows — but the AgentPrompt model is not part of the merged tree yet (it lives
on the fork branch and is scheduled for the Agent Governance phase).

Until that model is ported, this command must degrade to a controlled CommandError, not
crash with a raw ImportError: management commands are imported by manage.py's command
machinery (e.g. `manage.py help migrate_prompts`), so a module-level model import would
turn a parked feature into a broken toolchain. Mirrors the lazy-import pattern already
applied in crm/management/commands/eval_agent.py (_resolve_prompt).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = ("Migrates existing TenantConfig.agent_prompt into AgentPrompt objects. "
            "Quarantined: requires the AgentPrompt model (Agent Governance phase).")

    def handle(self, *args, **options):
        # Lazy import — see the module docstring. AgentPrompt was intentionally left out
        # of the merged tree (fork-only, Agent Governance phase); do NOT stub or fake it.
        try:
            from crm.models import AgentPrompt
        except ImportError:
            raise CommandError(
                "versioned AgentPrompt models are not yet integrated - see "
                "docs/repository/PARKED_MODULE_INVENTORY and the planned Agent "
                "Governance phase. Once AgentPrompt is ported, this command will "
                "migrate legacy TenantConfig.agent_prompt text into versioned rows."
            )

        from tenants.models import TenantConfig

        with transaction.atomic():
            configs = TenantConfig.objects.exclude(agent_prompt="")
            count = 0
            for cfg in configs:
                # Check if AgentPrompt already exists for this tenant
                if not AgentPrompt.objects.filter(tenant=cfg.tenant).exists():
                    AgentPrompt.objects.create(
                        tenant=cfg.tenant,
                        name="Default Legacy Prompt",
                        content=cfg.agent_prompt,
                        version=1,
                        is_active=True
                    )
                    count += 1

            self.stdout.write(self.style.SUCCESS(f"Migrated {count} legacy prompts to AgentPrompt."))
