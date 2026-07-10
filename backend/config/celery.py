import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("aicalling")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    'sweep-stale-calls-every-minute': {
        'task': 'crm.tasks.scheduler_sweep_stale_calls_task',
        'schedule': 60.0,
    },
    'run-due-retries-every-minute': {
        'task': 'crm.tasks.scheduler_run_due_retries_task',
        'schedule': 60.0,
    },
    'send-reminders-every-minute': {
        'task': 'crm.tasks.scheduler_send_reminders_task',
        'schedule': 60.0,
    },
    'sync-sheets-every-5-minutes': {
        'task': 'crm.tasks.sync_sheets_task',
        'schedule': 300.0,
    },
}
