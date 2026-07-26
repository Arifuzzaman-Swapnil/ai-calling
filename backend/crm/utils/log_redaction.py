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
    r"(?i)\b(api[_-]?key|auth[_-]?token|secret|password|access[_-]?token|refresh[_-]?token"
    # Phase 3 remediation S7: a BARE `token=` was missed — only the prefixed spellings
    # matched — as were the credential names our own settings and providers actually use.
    r"|token|client[_-]?secret|private[_-]?key|signing[_-]?key|webhook[_-]?secret"
    r"|session[_-]?key|sid|credential)"
    r"(\s*[:=]\s*)[^\s,;'\"]+")

# Phase 3 remediation S5: a capability token carried in a URL PATH, not a query parameter.
# `Appointment.manage_url` is https://host/manage/<reschedule_token>, and that token is an
# unauthenticated bearer credential — the reschedule route runs with
# @authentication_classes([]), so whoever holds the URL can move or cancel the appointment.
# The kv rule above cannot see it because there is no `token=` to match. Any /manage/,
# /r/, /unsubscribe/ or /confirm/ path segment followed by a long opaque token is masked.
_URL_TOKEN_RE = re.compile(
    r"(?i)(https?://[^\s'\"]*?/(?:manage|reschedule|unsubscribe|confirm|r|invite|verify)/)"
    r"[A-Za-z0-9_\-]{8,}")

# The kv rule above needs a ':' or '=' separator. Connection errors do not use one — redis-py
# and psycopg both render "...using password sk-live-XXXX", which is precisely how the broker
# credential reached an anonymous HTTP response (S3). Kept as its own narrow phrase rule
# rather than letting _SECRET_KV_RE accept a bare space, which would mask the word after any
# occurrence of "secret" or "token" and shred ordinary log prose.
_PASSWORD_PHRASE_RE = re.compile(r"(?i)\b(using\s+password\s+)(\S+)")

# For structured data the KEY carries the signal, so the value can be masked wholesale
# regardless of what it looks like. `{"api_key": "sk-live-..."}` has no separator inside any
# single string, so the text rules above can never fire on it.
_SECRET_KEY_NAME_RE = re.compile(
    r"(?i)(api[_-]?key|auth[_-]?token|access[_-]?token|refresh[_-]?token|client[_-]?secret"
    r"|private[_-]?key|signing[_-]?key|webhook[_-]?secret|session[_-]?key"
    r"|^token$|^secret$|^password$|passwd|credential|authorization)")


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
    # URL-path tokens FIRST: the phone pass can chew through a long digit run inside a URL
    # and leave a partly-masked token that the path rule then no longer recognises.
    msg = _URL_TOKEN_RE.sub(lambda m: f"{m.group(1)}***", msg)
    msg = _PHONE_RE.sub(_mask, msg)
    msg = _EMAIL_RE.sub(_mask_email, msg)
    msg = _BEARER_RE.sub(lambda m: f"{m.group(1)}***", msg)
    msg = _AUTH_RE.sub(lambda m: f"{m.group(1)}***", msg)
    msg = _SECRET_KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", msg)
    msg = _PASSWORD_PHRASE_RE.sub(lambda m: f"{m.group(1)}***", msg)
    return msg


def redact_structure(value, _key: str = ""):
    """Redact recursively through dicts/lists, returning the same shape.

    `redact()` takes a string; audit metadata, dead-letter task payloads and activity
    exports are nested JSON. Before this, those paths either stringified the whole blob
    (losing structure) or — more often — shipped it raw while the UI labelled it
    "redacted". Keys are preserved and only values rewritten, so the shape an operator is
    reading stays intact.

    The key is threaded down because it carries information no string rule can recover:
    `{"api_key": "sk-live-AAAA"}` contains no `key=value` text for a regex to anchor on, so
    redacting the value in isolation finds nothing to mask. A secret-looking KEY means the
    value is masked outright whatever it looks like.
    """
    if isinstance(value, dict):
        return {k: redact_structure(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        # Inherit the parent key: {"tokens": ["a", "b"]} must mask the elements too.
        return [redact_structure(v, _key) for v in value]
    if _key and _SECRET_KEY_NAME_RE.search(_key):
        return "***" if value not in (None, "") else value
    if isinstance(value, str):
        return redact(value)
    return value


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
