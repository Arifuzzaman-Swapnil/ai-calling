"""
Standard failure taxonomy + structured error contract (Phase 2, Workstream 2F).

Every service/API failure maps to one of thirteen categories and can be rendered as:

    {"code": ..., "category": ..., "retryable": ..., "safe_message": ..., "correlation_id": ...}

The DRF exception handler below ADDS these fields to error responses — it never renames the
existing keys the frontend already parses ({"error": ...} / {"detail": ...} / {"error","code"}).
safe_message never contains stack traces, secrets, or raw provider payloads; the full detail
goes to logs (and Sentry) under the same correlation_id.
"""
import logging

from django.db.models import TextChoices

from utils.correlation import get_correlation_id

logger = logging.getLogger(__name__)


class ErrorCategory(TextChoices):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    AUTHENTICATION_FAILURE = "AUTHENTICATION_FAILURE"
    AUTHORIZATION_FAILURE = "AUTHORIZATION_FAILURE"
    TENANT_ISOLATION_FAILURE = "TENANT_ISOLATION_FAILURE"
    POLICY_DENIAL = "POLICY_DENIAL"
    RATE_LIMITED = "RATE_LIMITED"
    TEMPORARY_EXTERNAL_FAILURE = "TEMPORARY_EXTERNAL_FAILURE"
    PERMANENT_EXTERNAL_FAILURE = "PERMANENT_EXTERNAL_FAILURE"
    CONFLICT = "CONFLICT"
    UNKNOWN_EXTERNAL_OUTCOME = "UNKNOWN_EXTERNAL_OUTCOME"
    DATA_INTEGRITY_FAILURE = "DATA_INTEGRITY_FAILURE"
    SECURITY_FAILURE = "SECURITY_FAILURE"
    INTERNAL_BUG = "INTERNAL_BUG"


# Categories that are safe to auto-retry with backoff. Everything else either needs a fix
# (validation/auth/permanent), a human decision (policy/security), or reconciliation first
# (unknown outcome) — never a blind retry.
RETRYABLE_CATEGORIES = frozenset({
    ErrorCategory.TEMPORARY_EXTERNAL_FAILURE,
    ErrorCategory.RATE_LIMITED,
})


# Exception class name → category. Substring match on the class name only; deliberately not
# on the message, which can carry PII and secrets.
_CATEGORY_BY_CLASS_FRAGMENT = (
    ("Timeout", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE),
    ("ConnectionError", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE),
    ("ConnectionReset", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE),
    ("ServiceUnavailable", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE),
    ("RateLimit", ErrorCategory.RATE_LIMITED),
    ("TooManyRequests", ErrorCategory.RATE_LIMITED),
    ("IntegrityError", ErrorCategory.DATA_INTEGRITY_FAILURE),
    ("ValidationError", ErrorCategory.VALIDATION_ERROR),
    ("ValueError", ErrorCategory.VALIDATION_ERROR),
    ("PermissionDenied", ErrorCategory.AUTHORIZATION_FAILURE),
    ("Authentication", ErrorCategory.AUTHENTICATION_FAILURE),
    ("DoesNotExist", ErrorCategory.VALIDATION_ERROR),
    ("HttpError", ErrorCategory.PERMANENT_EXTERNAL_FAILURE),
    ("SMTP", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE),
)


def categorize(exc: BaseException | None) -> str:
    """Best-effort exception → ErrorCategory (Phase 3, P3-05).

    Used to stamp DeadLetter.error_category at capture time so the dead-letter dashboard can
    filter by "what kind of failure is this" instead of by raw exception class. An explicit
    `.category` attribute on the exception always wins; otherwise a class-name map; else
    INTERNAL_BUG, which is the honest default for something we did not anticipate.
    """
    if exc is None:
        return ""
    explicit = getattr(exc, "category", "")
    if explicit in ErrorCategory.values:
        return explicit
    name = type(exc).__name__
    for fragment, category in _CATEGORY_BY_CLASS_FRAGMENT:
        if fragment.lower() in name.lower():
            return category
    return ErrorCategory.INTERNAL_BUG


def structured_error(code: str, category: str, safe_message: str,
                     retryable: bool | None = None, correlation_id: str = "") -> dict:
    """The standard error body. `retryable` derives from the category unless overridden."""
    if retryable is None:
        retryable = category in RETRYABLE_CATEGORIES
    return {
        "code": code,
        "category": str(category),
        "retryable": retryable,
        "safe_message": safe_message,
        "correlation_id": correlation_id or get_correlation_id(),
    }


# HTTP status → default category for DRF's own exceptions.
_STATUS_CATEGORY = {
    400: ErrorCategory.VALIDATION_ERROR,
    401: ErrorCategory.AUTHENTICATION_FAILURE,
    403: ErrorCategory.AUTHORIZATION_FAILURE,
    404: ErrorCategory.VALIDATION_ERROR,
    409: ErrorCategory.CONFLICT,
    429: ErrorCategory.RATE_LIMITED,
    502: ErrorCategory.TEMPORARY_EXTERNAL_FAILURE,
    503: ErrorCategory.TEMPORARY_EXTERNAL_FAILURE,
}


def drf_exception_handler(exc, context):
    """settings.REST_FRAMEWORK EXCEPTION_HANDLER (Phase 2, 2F).

    - Known DRF/APIException responses pass through with the structured fields ADDED.
    - Domain exceptions with a machine `code` (BookingError, Google*) keep their code.
    - Anything unhandled becomes a structured 500 (INTERNAL_BUG) instead of Django's raw
      error page — no stack trace ever reaches the client; the traceback goes to logs/Sentry
      under the returned correlation_id.
    """
    from rest_framework.response import Response
    from rest_framework.views import exception_handler as drf_default

    response = drf_default(exc, context)
    cid = get_correlation_id()

    if response is not None:
        if isinstance(response.data, dict):
            code = (response.data.get("code")
                    or getattr(exc, "code", None)
                    or getattr(getattr(exc, "detail", None), "code", None)
                    or "error")
            category = _STATUS_CATEGORY.get(response.status_code, ErrorCategory.INTERNAL_BUG)
            detail = response.data.get("detail") or response.data.get("error")
            safe = str(detail) if detail else "Request could not be completed."
            response.data.update(structured_error(str(code), category, safe,
                                                  correlation_id=cid))
        return response

    # Unhandled exception → structured 500. Log the full detail server-side only.
    logger.exception("Unhandled API exception (correlation_id=%s)", cid, exc_info=exc)
    body = structured_error("INTERNAL", ErrorCategory.INTERNAL_BUG,
                            "Something went wrong on our side. It has been logged.",
                            correlation_id=cid)
    body["error"] = body["safe_message"]  # keep the FE's existing {"error": ...} contract
    return Response(body, status=500)
