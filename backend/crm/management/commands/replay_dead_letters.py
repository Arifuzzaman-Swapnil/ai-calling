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
from django.utils import timezone

from crm.models import DeadLetter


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

        from config.celery import app as celery_app

        acted = 0
        for dl in qs:
            if opts["discard"]:
                dl.status = DeadLetter.Status.DISCARDED
                dl.save(update_fields=["status"])
                self.stdout.write(f"#{dl.id} discarded")
                acted += 1
                continue
            task = celery_app.tasks.get(dl.task_name)
            if task is None and "." in dl.task_name:
                # Registry is lazily populated — import the defining module and retry.
                import importlib

                try:
                    importlib.import_module(dl.task_name.rsplit(".", 1)[0])
                except ImportError:
                    pass
                task = celery_app.tasks.get(dl.task_name)
            if task is None:
                self.stderr.write(f"#{dl.id} unknown task {dl.task_name!r} — skipped")
                continue
            task.apply_async(args=dl.args, kwargs=dl.kwargs)
            dl.status = DeadLetter.Status.REPLAYED
            dl.replayed_at = timezone.now()
            dl.save(update_fields=["status", "replayed_at"])
            self.stdout.write(f"#{dl.id} replayed {dl.task_name}")
            acted += 1
        self.stdout.write(self.style.SUCCESS(f"{acted} dead letter(s) processed."))
