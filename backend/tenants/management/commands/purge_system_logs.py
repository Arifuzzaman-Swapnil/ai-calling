"""Trim old SystemLog rows so the in-app log table doesn't grow unbounded.

    python manage.py purge_system_logs --days 30

Schedule this (cron / Celery beat) to keep retention bounded.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from tenants.models import SystemLog


class Command(BaseCommand):
    help = "Delete SystemLog rows older than --days (default 30)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30, help="Retention window in days.")

    def handle(self, *args, **opts):
        days = opts["days"]
        cutoff = timezone.now() - timedelta(days=days)
        deleted, _ = SystemLog.objects.filter(created_at__lt=cutoff).delete()
        self.stdout.write(self.style.SUCCESS(f"Purged {deleted} SystemLog row(s) older than {days} day(s)."))
