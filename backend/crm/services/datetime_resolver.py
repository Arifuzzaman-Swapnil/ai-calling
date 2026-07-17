"""
Structured datetime resolution (Part P1.1).

Three distinct timezones are in play on every call, and conflating them is the source of
most scheduling bugs: the BUSINESS timezone (where every Appointment is actually booked —
see scheduling.business_timezone), the CALLER's own timezone (what they mean when they say
"my time"), and UTC (storage). This module resolves the caller timezone with explicit
provenance (source + confidence) instead of silently defaulting, and renders spoken zone
names that are never a bare offset and never mislabel DST (e.g. "Eastern Time", not "EST",
which is wrong for half the year).
"""
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from crm.services import scheduling

# IANA zone -> spoken name (US-only for now; extend as tenants expand elsewhere). Falls back
# to a generic "<abbreviation> time" derived from the zone itself when not in this table, so
# an unlisted zone still never renders as a bare offset.
_SPOKEN_ZONE_NAMES = {
    "America/New_York": "Eastern Time",
    "America/Chicago": "Central Time",
    "America/Denver": "Mountain Time",
    "America/Phoenix": "Arizona Time",  # no DST
    "America/Los_Angeles": "Pacific Time",
    "America/Anchorage": "Alaska Time",
    "Pacific/Honolulu": "Hawaii Time",
}


def spoken_zone_name(tz: str, at=None) -> str:
    """A speakable zone name — "Eastern Time", never "EST"/"EDT" or a raw offset."""
    if tz in _SPOKEN_ZONE_NAMES:
        return _SPOKEN_ZONE_NAMES[tz]
    try:
        from django.utils import timezone as djtz

        at = at or djtz.now()
        return f"{at.astimezone(ZoneInfo(tz)).strftime('%Z')} Time"
    except Exception:
        return tz


def is_valid_zone(tz: str) -> bool:
    if not tz:
        return False
    try:
        ZoneInfo(tz)
        return True
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return False


@dataclass
class CallerTimezone:
    tz: str
    source: str        # "stated" | "inferred" | "default"
    confidence: str     # "high" | "medium" | "low"

    @property
    def spoken(self) -> str:
        return spoken_zone_name(self.tz)


def resolve_caller_timezone(*, stated: str = "", lead=None) -> CallerTimezone:
    """Resolve the caller's own timezone with provenance, in priority order:

    1. Explicitly stated THIS call (highest confidence) — the model extracts an IANA zone
       from what the caller actually said (e.g. "I'm in Dhaka" -> "Asia/Dhaka"); this
       function just validates it's a real zone, it doesn't do the NLU itself.
    2. Already on file for this lead (crm.utils.validate.infer_timezone ran at intake from
       the phone number's area code) — medium confidence, can be wrong (ported numbers,
       VOIP, area code doesn't match where the person actually lives).
    3. Default to the business timezone — low confidence: this means we don't actually know
       the caller's timezone, not that we've confirmed it matches the business's.
    """
    if stated and is_valid_zone(stated):
        return CallerTimezone(tz=stated, source="stated", confidence="high")
    lead_tz = (getattr(lead, "timezone", "") or "") if lead is not None else ""
    if lead_tz and is_valid_zone(lead_tz):
        return CallerTimezone(tz=lead_tz, source="inferred", confidence="medium")
    tenant = getattr(lead, "tenant", None) if lead is not None else None
    return CallerTimezone(tz=scheduling.business_timezone(tenant), source="default",
                          confidence="low")


def resolve_business_timezone(tenant=None) -> str:
    return scheduling.business_timezone(tenant)


def validate_date_string(date_str: str, *, tenant=None, max_window_days: int | None = None):
    """Reject a tool-provided date before it reaches any DB work: must parse as YYYY-MM-DD,
    must not be in the past (business-tz "today"), and must not be further out than the
    tenant's booking window. Returns (True, "") or (False, reason) — the reason is meant to
    be relayed back to the model so it re-derives the date from the injected calendar
    instead of the call silently proceeding on a hallucinated/miscalculated date."""
    from datetime import date as date_cls
    from datetime import timedelta

    from django.utils import timezone as djtz

    try:
        parsed = date_cls.fromisoformat(date_str)
    except (ValueError, TypeError):
        return False, "not a valid YYYY-MM-DD date"

    tz = scheduling.business_timezone(tenant)
    today = djtz.now().astimezone(ZoneInfo(tz)).date()
    if parsed < today:
        return False, "that date is in the past"

    window = max_window_days
    if window is None:
        window = scheduling._cfg(tenant).get("MAX_BOOKING_WINDOW_DAYS", 90)
    if parsed > today + timedelta(days=window):
        return False, f"that date is more than {window} days out"

    return True, ""
