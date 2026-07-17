import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("aicalling")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# Beat schedule: periodic jobs dispatched onto the durable worker queue instead of an
# in-process thread (see crm.tasks.run_scheduler_tick_task / sync_sheets_task docstrings for
# why each one is here — a worker restart doesn't lose a tick the way a killed thread would).
# Requires `celery -A config beat` running alongside the worker(s) in production.
app.conf.beat_schedule = {
    "run-scheduler-tick": {
        "task": "crm.tasks.run_scheduler_tick_task",
        "schedule": 60.0,
    },
    "sync-sheets": {
        "task": "crm.tasks.sync_sheets_task",
        "schedule": 300.0,
    },
    "purge-expired-recordings": {
        "task": "voice.recording.purge_expired_recordings_task",
        "schedule": 24 * 3600.0,
    },
}
