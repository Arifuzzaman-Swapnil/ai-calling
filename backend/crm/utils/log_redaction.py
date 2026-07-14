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


def _mask(match: re.Match) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7:
        return raw  # too short to be a phone number — leave it
    return f"{raw[:3]}{'*' * max(0, len(digits) - 4)}{digits[-2:]}"


class PhoneRedactionFilter(logging.Filter):
    """Masks phone-number-looking sequences in the fully-formatted log message."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = _PHONE_RE.sub(_mask, msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass  # a broken filter must never suppress the log line itself
        return True
