from django.core.management.base import BaseCommand
from django.db import transaction

from tenants.models import TenantConfig
from crm.models import AgentPrompt

class Command(BaseCommand):
    help = "Migrates existing TenantConfig.agent_prompt into AgentPrompt objects."

    def handle(self, *args, **options):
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
