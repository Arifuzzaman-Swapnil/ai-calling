"""
Authorized stuck-state repair (Phase 2, 2N recovery tooling).

    python manage.py repair_stuck_holds            # report only
    python manage.py repair_stuck_holds --execute  # apply repairs

Covers the "authorized stuck-idempotency repair" certification requirement:
  1. ACTIVE SlotHolds past expiry (+grace) → EXPIRED (same rule as the automatic sweep —
     this is the manual, immediate version for incident response).
  2. IdempotencyRecords stuck PROCESSING past their lease → EXPIRED so acquire() permits
     controlled re-entry. Use when a crashed worker holds a lease an operator has verified
     is dead (e.g. call:start after confirming with the carrier that no call was placed).

Read-only by default; every --execute run writes an AuditLog row.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Repair stuck SlotHolds and abandoned idempotency leases (audited)."

    def add_arguments(self, parser):
        parser.add_argument("--execute", action="store_true", help="Apply the repairs.")
        parser.add_argument("--grace-minutes", type=int, default=2)

    def handle(self, *args, **opts):
        from crm.models import IdempotencyRecord, IdempotencyStatus, SlotHold, SlotHoldStatus
        from tenants import audit

        now = timezone.now()
        grace = timedelta(minutes=opts["grace_minutes"])

        stale_holds = SlotHold.objects.filter(status=SlotHoldStatus.ACTIVE,
                                              expires_at__lt=now - grace)
        stuck_idem = IdempotencyRecord.objects.filter(status=IdempotencyStatus.PROCESSING,
                                                      locked_until__lt=now - grace)

        self.stdout.write(f"stale ACTIVE holds: {stale_holds.count()}")
        for h in stale_holds[:20]:
            self.stdout.write(f"  hold #{h.id} lead={h.lead_id} start={h.start_time} "
                              f"expired={h.expires_at}")
        self.stdout.write(f"stuck PROCESSING idempotency records: {stuck_idem.count()}")
        for r in stuck_idem[:20]:
            self.stdout.write(f"  idem #{r.id} {r.operation}:{r.idempotency_key} "
                              f"locked_until={r.locked_until}")

        if not opts["execute"]:
            self.stdout.write(self.style.WARNING("Report only — re-run with --execute to repair."))
            return

        n_holds = stale_holds.update(status=SlotHoldStatus.EXPIRED)
        n_idem = stuck_idem.update(status=IdempotencyStatus.EXPIRED, updated_at=now)
        audit.log("ops.repair_stuck_holds", holds_expired=n_holds, idempotency_expired=n_idem)
        self.stdout.write(self.style.SUCCESS(
            f"Repaired: {n_holds} hold(s) expired, {n_idem} idempotency lease(s) released."))
