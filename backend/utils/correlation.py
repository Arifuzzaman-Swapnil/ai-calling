"""
Correlation-id context (Phase 2, 2F/2K). One id per logical request/task, threaded across
API views → services → Celery tasks → provider callbacks so a client-visible error can be
matched to its full log trail.

The middleware (2K, utils/middleware.py) ingests X-Request-ID or generates one per request;
Celery task headers carry it across the broker; anything else (relay, management commands)
gets a lazily-generated id per context.
"""
import contextvars
import uuid

_correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="")


def get_correlation_id() -> str:
    """Current correlation id, generating one on first use in this context."""
    cid = _correlation_id.get()
    if not cid:
        cid = uuid.uuid4().hex
        _correlation_id.set(cid)
    return cid


def set_correlation_id(value: str) -> None:
    _correlation_id.set(value or "")


def clear_correlation_id() -> None:
    _correlation_id.set("")
