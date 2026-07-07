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
