"""
PII redaction for log output (Part P2.8).

Phone numbers routinely flow through log messages (dial attempts, SMS sends, webhook
reconciliation) — this filter masks their middle digits BEFORE the record is emitted, so
aggregated/shipped logs don't become an unintentional PII store. Wired into
settings.LOGGING as a filter on the console handler.

Deliberately conservative: only sequences that look like real phone numbers (7+ digits,
optional +/separators) are touched, and the first/last two digits are kept so a specific
number can still be correlated across log lines without being readable.
"""
import logging
import re

# +, digits, and common separators; at least 7 digits total so ids/timestamps stay intact.
# `.` is deliberately NOT a separator: our logs write E.164 (+12025551234), and including
# it made long decimals (Celery task durations like 0.030000000000005s) look like phone
# numbers — caught live in test output, not hypothetically.
_PHONE_RE = re.compile(r"\+?\d[\d\-\s()]{5,}\d")

# Phase 2 (2K) — extended redaction: emails, bearer/authorization headers, and obvious
# secret-bearing key=value pairs must not reach shipped logs either.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# Two ordered passes: the bearer TOKEN first (so "Authorization: Bearer <tok>" masks the
# token, not the word "Bearer"), then any bare authorization header value.
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[^\s,;'\"]+")
_AUTH_RE = re.compile(r"(?i)\b(authorization\s*[:=]\s*)[^\s,;'\"]+")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|auth[_-]?token|secret|password|access[_-]?token|refresh[_-]?token)"
    r"(\s*[:=]\s*)[^\s,;'\"]+")


def _mask(match: re.Match) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7:
        return raw  # too short to be a phone number — leave it
    return f"{raw[:3]}{'*' * max(0, len(digits) - 4)}{digits[-2:]}"


def _mask_email(match: re.Match) -> str:
    local, _, domain = match.group(0).partition("@")
    return f"{local[:2]}***@{domain}"


def redact(msg: str) -> str:
    """Apply every redaction pass to a message string."""
    msg = _PHONE_RE.sub(_mask, msg)
    msg = _EMAIL_RE.sub(_mask_email, msg)
    msg = _BEARER_RE.sub(lambda m: f"{m.group(1)}***", msg)
    msg = _AUTH_RE.sub(lambda m: f"{m.group(1)}***", msg)
    msg = _SECRET_KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", msg)
    return msg


class PhoneRedactionFilter(logging.Filter):
    """Masks phones, emails, bearer tokens, and secret-looking key=value pairs in the
    fully-formatted log message (name kept for settings.LOGGING compatibility)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = redact(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass  # a broken filter must never suppress the log line itself
        return True
