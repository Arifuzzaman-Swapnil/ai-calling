"""
Migrates legacy TenantConfig.agent_prompt text into versioned AgentPrompt rows.

The AgentPrompt model landed in the merged tree in Wave 3 (crm migration 0017), so this
command is functional. The lazy import below is kept as defense-in-depth: management
commands are loaded by manage.py's command machinery (e.g. `manage.py help migrate_prompts`),
so if this command is ever run against an older tree without AgentPrompt it degrades to a
controlled CommandError instead of a raw ImportError traceback. Mirrors the lazy-import
pattern in crm/management/commands/eval_agent.py (_resolve_prompt).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Migrates existing TenantConfig.agent_prompt text into versioned AgentPrompt rows."

    def handle(self, *args, **options):
        # Lazy import (defensive) — AgentPrompt is in-tree since Wave 3; this guard only
        # matters if the command is run against an older tree that predates migration 0017.
        try:
            from crm.models import AgentPrompt
        except ImportError:
            raise CommandError(
                "versioned AgentPrompt models are not available on this tree - see "
                "docs/repository/PARKED_MODULE_INVENTORY. On the current tree AgentPrompt "
                "landed in Wave 3 (crm/0017); this command migrates legacy "
                "TenantConfig.agent_prompt text into versioned rows."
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
