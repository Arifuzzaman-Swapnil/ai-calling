# Make the Celery app available when Django starts, so shared_task works.
# Guarded so the project still imports if celery isn't installed (pure-MVP setups).
try:
    from .celery import app as celery_app

    __all__ = ("celery_app",)
except Exception:  # pragma: no cover - celery optional
    __all__ = ()
