"""
Structured JSON log formatter (Phase 2, 2K — activated via LOG_FORMAT=json in settings).

Emits the standard operational field set so shipped logs are queryable by tenant, call,
correlation id, and release. Context fields come from two places: attributes attached to the
log record (logger.info(..., extra={"lead_id": 7})) and the ambient contextvars (tenant id
from tenants/logctx.py, correlation id from utils/correlation.py) so every line inside a
request/task carries them without call-site changes. The PhoneRedactionFilter (plus email/
token redaction) runs BEFORE this formatter, so PII never reaches the JSON output either.
"""
import json
import logging
import traceback  # noqa: F401  (kept for parity with exc formatting below)
from datetime import datetime, timezone


class JSONFormatter(logging.Formatter):
    """Structured JSON logger for production."""

    #: record attributes copied through when present (set via `extra={...}`).
    CONTEXT_FIELDS = [
        "request_id", "correlation_id", "tenant_id", "user_id", "lead_id", "call_id",
        "call_sid", "appointment_id", "provider", "task_id", "job_id", "event_type",
        "error_code", "duration_ms",
    ]

    def format(self, record):
        from django.conf import settings

        log_data = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "environment": getattr(settings, "ENVIRONMENT", ""),
            "service": getattr(settings, "SERVICE_NAME", "django"),
            "release": getattr(settings, "RELEASE", ""),
        }

        for field in self.CONTEXT_FIELDS:
            if hasattr(record, field):
                log_data[field] = getattr(record, field)

        # Ambient context: correlation id + tenant id apply to every line in the request/task.
        if "correlation_id" not in log_data:
            try:
                from utils.correlation import _correlation_id

                cid = _correlation_id.get()
                if cid:
                    log_data["correlation_id"] = cid
            except Exception:
                pass
        if "tenant_id" not in log_data:
            try:
                from tenants.logctx import get_current_tenant_id

                tid = get_current_tenant_id()
                if tid is not None:
                    log_data["tenant_id"] = tid
            except Exception:
                pass

        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_data, default=str)
