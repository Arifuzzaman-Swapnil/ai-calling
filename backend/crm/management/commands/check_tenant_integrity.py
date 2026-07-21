"""
Tenant-integrity detector (Phase 2, 2H).

    python manage.py check_tenant_integrity

Reports (read-only):
  1. Relationship drift — child rows whose tenant differs from their lead's tenant
     (CallLog / Appointment / Message / SlotHold / Consent).
  2. Tenant-NULL orphans — business rows invisible to every tenant-scoped queryset.

Runtime enforcement by design this phase: tenant FKs stay nullable (schema constraints are
deferred until a verified backfill covers every model), so this command is the detection
half — run it in staging certification and before any future NOT NULL migration.
Exit code 1 when problems are found (CI/cron friendly).
"""
from django.core.management.base import BaseCommand
from django.db.models import F

from crm.models import Appointment, CallLog, Consent, Lead, Message, SlotHold

CHILD_MODELS = [CallLog, Appointment, Message, SlotHold, Consent]


class Command(BaseCommand):
    help = "Detect cross-tenant drift and tenant-NULL orphan rows (read-only)."

    def handle(self, *args, **opts):
        problems = 0

        for model in CHILD_MODELS:
            drift = (model.objects.filter(tenant__isnull=False, lead__tenant__isnull=False)
                     .exclude(tenant=F("lead__tenant")))
            n = drift.count()
            if n:
                problems += n
                ids = list(drift.values_list("id", flat=True)[:20])
                self.stderr.write(self.style.ERROR(
                    f"DRIFT {model.__name__}: {n} row(s) whose tenant != lead.tenant "
                    f"(first ids: {ids})"))

        for model in [Lead, *CHILD_MODELS]:
            n = model.objects.filter(tenant__isnull=True).count()
            if n:
                problems += n
                self.stdout.write(self.style.WARNING(
                    f"ORPHAN {model.__name__}: {n} tenant-NULL row(s) — invisible to every "
                    f"tenant-scoped view (backfill via crm/migrations/0007 pattern)"))

        if problems:
            self.stderr.write(self.style.ERROR(f"{problems} integrity problem(s) found."))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS("Tenant integrity OK — no drift, no orphans."))
