"""Phone/email normalization and timezone inference (spec §3.1, §13.1)."""
import phonenumbers
from phonenumbers import timezone as pn_timezone


def normalize_phone(raw: str, default_region: str = "US") -> str | None:
    """Return E.164 (e.g. +17182061340) or None if not parseable/valid."""
    if not raw:
        return None
    try:
        num = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(num):
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def canonical_phone(raw: str, default_region: str = "US") -> str | None:
    """One canonical spelling of a number, for KEYS that must match across call sites.

    Differs from `normalize_phone` in one deliberate way: it does not require
    `is_valid_number`. That check rejects more than bad input — reserved 555 ranges, area
    codes newer than the bundled metadata, unusual country formats. `normalize_phone` is
    right for "should we dial this?", where refusing is safe. It is the wrong test for
    "what key does this number get?", where refusing means a suppression cannot be stored
    at all — and silently failing to block a number is far worse than storing an odd one.

    Parsing without validating still unifies every written form of the same line:
    "(212) 555-0123", "212-555-0123" and "+1 212 555 0123" all come back "+12125550123".
    Returns None only when there is no plausible phone number in the input.
    """
    if not raw:
        return None
    try:
        num = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        return None
    # `parse` is lenient enough to accept "12" as a national number, so it cannot be the
    # only guard. Seven digits is the shortest real subscriber number; below that the input
    # is a typo or a stray id, and storing it as a suppression would be noise that reads
    # like protection.
    if len(str(num.national_number)) < 7:
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def infer_timezone(e164_phone: str) -> str | None:
    """Best-effort IANA timezone from a phone number's area code."""
    if not e164_phone:
        return None
    try:
        num = phonenumbers.parse(e164_phone, None)
    except phonenumbers.NumberParseException:
        return None
    zones = pn_timezone.time_zones_for_number(num)
    # Filter the library's "unknown" sentinel.
    zones = [z for z in zones if z and z != "Etc/Unknown"]
    return zones[0] if zones else None


def normalize_email(raw: str) -> str:
    return (raw or "").strip().lower()
