"""
Verify that stored recording objects actually exist (Phase 3, P3-08).

`docs/operations/STORAGE_OUTAGE.md` has told operators to run
`python manage.py verify_stored_objects` since Phase 2 — but the command did not exist. The
logic lived only inside `crm.services.reconciliation.verify_stored_objects`, reachable only
through the 15-minute reconcile beat task, and with no dry-run mode.

    python manage.py verify_stored_objects --dry-run          # safe during an outage
    python manage.py verify_stored_objects --sample 500
    python manage.py verify_stored_objects --all

--dry-run matters: the underlying sweep WRITES (it flips rows to failed/object_missing). An
operator investigating a live storage outage must be able to look without mutating, or a
transient outage gets permanently recorded as data loss.
"""
from django.core.management.base import BaseCommand

from crm.models import CallLog


class Command(BaseCommand):
    help = "Check that stored recording objects still exist in the storage backend."

    def add_arguments(self, parser):
        parser.add_argument("--sample", type=int, default=100,
                            help="How many of the most recent rows to check (default 100).")
        parser.add_argument("--all", action="store_true",
                            help="Check every stored recording, ignoring --sample.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Report only; never mark a row failed.")

    def handle(self, *args, **opts):
        qs = (CallLog.objects.filter(recording_status__in=["stored", "verified", "ready"])
              .exclude(recording_file="")
              .order_by("-id"))
        if not opts["all"]:
            qs = qs[: opts["sample"]]

        checked = missing = errors = 0
        for call_log in qs:
            checked += 1
            try:
                exists = call_log.recording_file.storage.exists(call_log.recording_file.name)
            except Exception as exc:
                # A storage outage is NOT a missing object — never flag during one.
                errors += 1
                self.stderr.write(f"#{call_log.pk} storage check failed: {type(exc).__name__}")
                continue
            if exists:
                continue
            missing += 1
            self.stdout.write(
                f"#{call_log.pk} MISSING {call_log.recording_file.name} "
                f"(status={call_log.recording_status})")
            if not opts["dry_run"]:
                call_log.recording_status = "failed"
                call_log.recording_error = "object_missing"
                call_log.save(update_fields=["recording_status", "recording_error"])

        verb = "would be marked" if opts["dry_run"] else "marked"
        summary = (f"checked {checked}, {missing} missing ({verb} failed), "
                   f"{errors} unreadable")
        self.stdout.write(
            self.style.WARNING(summary) if (missing or errors) else self.style.SUCCESS(summary))
        if errors:
            self.stdout.write(
                "Unreadable rows usually mean the storage backend is down — re-run after it "
                "recovers rather than treating them as loss.")
