"""
Logging handler that persists records to the SystemLog table so operators can view
application errors/warnings in-app.

Safety rules (a logging handler must never break the app or recurse):
- A thread-local guard drops any log emitted *while writing a log* (e.g. the ORM logging
  a query during our own insert) to prevent infinite recursion.
- Records from the DB/ORM loggers are skipped outright (noisy + recursion-prone).
- Every failure is swallowed — if the table doesn't exist yet (pre-migrate) or the DB is
  down, logging silently no-ops.
Level is controlled by the handler's own level in settings.LOGGING (default WARNING), so
INFO/DEBUG chatter is not written to the database.
"""
import asyncio
import logging
import threading
import traceback as _tb

_SKIP_PREFIXES = ("django.db", "django.request.db")


class DBLogHandler(logging.Handler):
    _guard = threading.local()

    def emit(self, record: logging.LogRecord) -> None:
        # Re-entry check only: the guard is SET inside _write (around the actual insert), so a
        # log emitted during our own insert re-enters here, sees active, and is dropped.
        if getattr(self._guard, "active", False):
            return
        if record.name.startswith(_SKIP_PREFIXES):
            return
        try:
            from tenants.logctx import get_current_tenant_id

            tb = ""
            if record.exc_info:
                tb = "".join(_tb.format_exception(*record.exc_info))[:20000]

            # Snapshot everything (incl. the current tenant/correlation context) HERE — a
            # worker thread won't inherit this thread's contextvars.
            try:
                from utils.correlation import _correlation_id

                cid = _correlation_id.get() or ""
            except Exception:
                cid = ""
            data = dict(
                tenant_id=get_current_tenant_id(),
                level=(record.levelname or "")[:10],
                logger_name=(record.name or "")[:120],
                message=record.getMessage()[:10000],
                traceback=tb,
                module=(record.module or "")[:120],
                func=(record.funcName or "")[:120],
                line=record.lineno,
                correlation_id=cid[:64],
            )

            # On an asyncio event-loop thread (the voice relay), the ORM is sync-only and a
            # direct insert raises SynchronousOnlyOperation. Offload the write to a worker
            # thread (its own DB connection, outside any request transaction) so relay errors
            # are actually captured. Off the loop (WSGI/Celery), write inline.
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                loop.run_in_executor(None, self._write, data)
            else:
                self._write(data)
        except Exception:
            # Never let logging break the request or recurse into the handler.
            pass

    @classmethod
    def _write(cls, data: dict) -> None:
        if getattr(cls._guard, "active", False):
            return
        cls._guard.active = True
        try:
            from tenants.models import SystemLog

            SystemLog.objects.create(**data)
        except Exception:
            pass
        finally:
            cls._guard.active = False
