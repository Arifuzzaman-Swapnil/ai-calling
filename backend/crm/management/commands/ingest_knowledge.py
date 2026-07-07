"""
Rebuild a tenant's RAG knowledge base (Part P3): gather its KnowledgeSource rows
(website URLs + uploaded PDF/DOCX/Markdown) + optionally the bundled knowledge/*.md,
chunk, embed, and store as that tenant's KnowledgeChunk rows.

    python manage.py ingest_knowledge --tenant <slug>          # tenant sources only
    python manage.py ingest_knowledge --tenant <slug> --defaults  # + bundled faq/compliance md
    python manage.py ingest_knowledge                            # first tenant (dev convenience)

Needs the platform OpenAI key (PlatformSetting or VOICE_OPENAI_API_KEY env).
"""
from django.core.management.base import BaseCommand, CommandError

from tenants.models import Tenant
from voice.ingest import rebuild_knowledge


class Command(BaseCommand):
    help = "Rebuild a tenant's RAG knowledge base (chunks + embeddings)."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", help="Tenant slug (defaults to the first tenant).")
        parser.add_argument("--defaults", action="store_true",
                            help="Also ingest the bundled knowledge/*.md files.")

    def handle(self, *args, **opts):
        if opts.get("tenant"):
            tenant = Tenant.objects.filter(slug=opts["tenant"]).first()
            if not tenant:
                raise CommandError(f"No tenant with slug {opts['tenant']!r}.")
        else:
            tenant = Tenant.objects.order_by("id").first()
            if not tenant:
                raise CommandError("No tenants exist. Create one (signup) first.")

        self.stdout.write(f"Rebuilding KB for tenant: {tenant.name} ({tenant.slug})…")
        try:
            result = rebuild_knowledge(tenant, include_default_files=opts["defaults"])
        except RuntimeError as exc:  # missing OpenAI key
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(
            f"Ingested {result['created']} chunks from {result['sources']} source(s)."
        ))
