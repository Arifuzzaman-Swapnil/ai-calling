"""
Trigger a backend → Retell outbound call to test the integration end-to-end.

    python manage.py test_call --tenant-slug mytenant --phone +15551234567 --name "Test Lead"
    python manage.py test_call --tenant-slug mytenant --lead-id 3

Needs RETELL_API_KEY, RETELL_AGENT_ID, RETELL_FROM_NUMBER in .env. Without them it
exits gracefully with the reason (no call placed).
"""
from django.core.management.base import BaseCommand, CommandError

from crm.models import Lead
from crm.services.retell import trigger_outbound_call
from crm.utils.validate import infer_timezone, normalize_phone
from tenants.models import Tenant


class Command(BaseCommand):
    help = "Trigger a backend→Retell outbound call (test the integration)."

    def add_arguments(self, parser):
        parser.add_argument("--tenant-slug", required=True,
                            help="Tenant slug (required to scope the call correctly)")
        parser.add_argument("--phone", help="Phone to call, e.g. +15551234567")
        parser.add_argument("--lead-id", type=int, help="Existing lead id (instead of --phone)")
        parser.add_argument("--name", default="", help="Name when creating a new lead")

    def handle(self, *args, **opts):
        tenant = Tenant.objects.filter(slug=opts["tenant_slug"]).first()
        if not tenant:
            raise CommandError(f"Tenant '{opts['tenant_slug']}' not found.")

        if opts.get("lead_id"):
            lead = Lead.objects.filter(id=opts["lead_id"], tenant=tenant).first()
            if not lead:
                raise CommandError(
                    f"Lead {opts['lead_id']} not found for tenant '{tenant.slug}'."
                )
        else:
            phone = normalize_phone(opts.get("phone") or "")
            if not phone:
                raise CommandError("Provide a valid --phone (E.164) or --lead-id.")
            lead = Lead.objects.filter(phone=phone, tenant=tenant).order_by("-created_at").first()
            if not lead:
                first, _, last = (opts.get("name") or "Test").partition(" ")
                lead = Lead.objects.create(
                    tenant=tenant,
                    phone=phone, first_name=first, last_name=last,
                    voice_consent=True, lead_source="manual",
                    timezone=infer_timezone(phone) or "",
                )
                self.stdout.write(f"Created lead {lead.id} ({lead.phone}) for tenant '{tenant.slug}'.")
            else:
                self.stdout.write(f"Using existing lead {lead.id} ({lead.phone}).")
            if not lead.voice_consent:
                lead.voice_consent = True
                lead.save(update_fields=["voice_consent"])

        result = trigger_outbound_call(lead, call_type="qualify")
        if result.get("started"):
            self.stdout.write(self.style.SUCCESS(f"[OK] Call started - call_id={result.get('call_id')}"))
        else:
            self.stdout.write(self.style.WARNING(f"[SKIP] Not started - {result.get('reason')}"))
