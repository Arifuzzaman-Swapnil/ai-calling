"""
Standalone scheduler runner (production alternative to the relay-embedded thread):

    python manage.py run_scheduler            # loop forever, one pass per minute
    python manage.py run_scheduler --once     # single pass (cron-friendly)
"""
import time

from django.core.management.base import BaseCommand

from crm.services import scheduler


class Command(BaseCommand):
    help = "Run the DB-driven scheduler (no-answer retries, 30-min reminders, sheet sync)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run a single pass and exit.")
        parser.add_argument("--interval", type=int, default=60, help="Seconds between passes.")

    def handle(self, *args, **opts):
        if opts["once"]:
            results = scheduler.run_pending()
            self.stdout.write(f"scheduler pass: {results}")
            return
        self.stdout.write(f"scheduler loop started (every {opts['interval']}s, Ctrl+C to stop)")
        while True:
            results = scheduler.run_pending()
            self.stdout.write(f"pass: {results}")
            time.sleep(opts["interval"])
