"""
Correlation-id middleware (Phase 2, 2K). Ingests X-Request-ID (or generates one), stores it
in the contextvar every log line / error body / Celery dispatch reads, and echoes it back on
the response so a client-visible failure can be matched to its full server-side trail.
"""
import re
import uuid

from utils.correlation import clear_correlation_id, set_correlation_id

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class CorrelationIdMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get("X-Request-ID", "")
        cid = incoming if _SAFE_ID.fullmatch(incoming or "") else uuid.uuid4().hex
        set_correlation_id(cid)
        request.correlation_id = cid
        try:
            response = self.get_response(request)
            response["X-Request-ID"] = cid
            return response
        finally:
            clear_correlation_id()
