"""Poll all enabled Google Sheet sources and import new rows (optionally auto-calling).

Run on a schedule (cron / Celery beat) for live sync:
    python manage.py sync_sheets
"""
from django.core.management.base import BaseCommand

from crm.services.sheets_sync import sync_all


class Command(BaseCommand):
    help = "Import new rows from all enabled Google Sheet sources."

    def handle(self, *args, **options):
        totals = sync_all()
        self.stdout.write(self.style.SUCCESS(
            f"Sheets sync done — created {totals['created']}, "
            f"called {totals['called']}, skipped {totals['skipped']}."
        ))
