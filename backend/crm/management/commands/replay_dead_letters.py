"""
Authorized dead-letter replay (Phase 2, 2F / 2N recovery tooling).

    python manage.py replay_dead_letters --list
    python manage.py replay_dead_letters --id 12 --id 13
    python manage.py replay_dead_letters --task crm.tasks.send_email_task --limit 20
    python manage.py replay_dead_letters --id 12 --discard

Replay re-dispatches the original task with its stored args/kwargs onto the broker (eager in
dev). Downstream idempotency (SMS/email window dedup, usage external_ref, recording lease,
IdempotencyRecord) is what makes replay duplicate-safe — replaying a task whose side effect
actually happened is a no-op, not a duplicate send.
"""
from django.core.management.base import BaseCommand

from crm.models import DeadLetter
from crm.services import dead_letters


class Command(BaseCommand):
    help = "List, replay, or discard dead-lettered background tasks."

    def add_arguments(self, parser):
        parser.add_argument("--list", action="store_true", help="List pending dead letters.")
        parser.add_argument("--id", action="append", type=int, default=[],
                            help="Dead letter id to act on (repeatable).")
        parser.add_argument("--task", default="", help="Filter by task name.")
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument("--discard", action="store_true",
                            help="Mark selected letters discarded instead of replaying.")
        parser.add_argument("--yes", action="store_true",
                            help="Required when acting on more than 10 rows.")

    def handle(self, *args, **opts):
        qs = DeadLetter.objects.filter(status=DeadLetter.Status.PENDING)
        if opts["id"]:
            qs = qs.filter(id__in=opts["id"])
        if opts["task"]:
            qs = qs.filter(task_name=opts["task"])
        qs = qs.order_by("created_at")[: opts["limit"]]

        if opts["list"] or (not opts["id"] and not opts["task"] and not opts["discard"]):
            for dl in qs:
                self.stdout.write(
                    f"#{dl.id} {dl.task_name} args={dl.args} error={dl.error_code} "
                    f"cid={dl.correlation_id[:12]} at={dl.created_at:%Y-%m-%d %H:%M}"
                )
            if not qs:
                self.stdout.write("No pending dead letters.")
            return

        rows = list(qs)
        # Proportionate CLI analogue of the dashboard's typed confirmation: acting on a
        # handful is routine, acting on dozens should be deliberate.
        if len(rows) > 10 and not opts["yes"]:
            self.stderr.write(
                f"{len(rows)} rows selected — re-run with --yes to act on more than 10.")
            return

        acted = 0
        for dl in rows:
            outcome = (dead_letters.discard(dl, source="cli")
                       if opts["discard"]
                       else dead_letters.replay(dl, source="cli"))
            if outcome.ok:
                self.stdout.write(f"#{dl.id} {outcome.action}ed {dl.task_name}")
                acted += 1
            else:
                self.stderr.write(f"#{dl.id} skipped — {outcome.detail}")
        self.stdout.write(self.style.SUCCESS(f"{acted} dead letter(s) processed."))
