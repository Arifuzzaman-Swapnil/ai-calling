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
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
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


# ─────────────── natural-language spoken-date resolution (restored) ───────────────
# Resolves phrases like "next monday", "day after tomorrow at 2pm", "in 3 days" to a concrete
# date + time in the BUSINESS timezone, in backend code rather than trusting the model's
# arithmetic. Conservative about TIME: a bare "at 2" / a period word is flagged, never pinned.
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
             "friday": 4, "saturday": 5, "sunday": 6}
_WD_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _resolve_date(e: str, today):
    """Map a lowercase phrase to a concrete date (in business tz), or None if unresolved."""
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", e)   # already an ISO date
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass
    if "day after tomorrow" in e:
        return today + timedelta(days=2)
    if "tomorrow" in e:
        return today + timedelta(days=1)
    if "today" in e or "tonight" in e:
        return today
    m = re.search(r"in (\d+)\s*days?", e) or re.search(r"(\d+)\s*days? from (?:now|today)", e)
    if m:
        return today + timedelta(days=int(m.group(1)))
    m = re.search(r"in (\d+)\s*weeks?", e) or re.search(r"(\d+)\s*weeks? from (?:now|today)", e)
    if m:
        return today + timedelta(weeks=int(m.group(1)))
    for name, wd in _WEEKDAYS.items():
        if re.search(rf"\b{name}\b", e):
            days_ahead = (wd - today.weekday()) % 7   # 0..6, 0 == today
            if re.search(rf"\bnext\b[^.]*\b{name}\b", e) or f"next {name}" in e:
                days_to_sunday = 6 - today.weekday()
                if days_ahead == 0 or days_ahead <= days_to_sunday:
                    days_ahead += 7
            return today + timedelta(days=days_ahead)
    if "week after next" in e:
        return today + timedelta(days=14)
    if "next week" in e:
        return today + timedelta(days=7)
    if "next month" in e:
        try:
            from dateutil.relativedelta import relativedelta
            return today + relativedelta(months=1)
        except Exception:
            return today + timedelta(days=30)
    return None


def _resolve_time(e: str):
    """(hhmm | None, basis) where basis is 'explicit' | 'ambiguous' | 'absent'."""
    from api.views import _norm_time

    m = re.search(r"\b(\d{1,2}:\d{2}\s*(?:am|pm|a\.m\.|p\.m\.)?|\d{1,2}\s*(?:am|pm|a\.m\.|p\.m\.))\b", e)
    if m:
        raw = m.group(1)
        norm = _norm_time(raw)
        if norm:
            if not re.search(r"am|pm", raw) and ":" in raw and int(norm.split(":")[0]) < 8:
                return None, "ambiguous"
            return norm, "explicit"
    if re.search(r"\b(morning|afternoon|evening|noon|midday|night)\b", e):
        return None, "ambiguous"
    if re.search(r"\bat\s+\d{1,2}\b", e):   # "at 2" with no am/pm
        return None, "ambiguous"
    return None, "absent"


def resolve_datetime(expression: str, *, tz: str, now: datetime | None = None) -> dict:
    """Turn a spoken date/time phrase into {date, time, weekday, tz, time_basis,
    requires_timezone_confirmation, resolved_phrase, note}. `now` defaults to the current time."""
    from django.utils import timezone as djtz

    zone = ZoneInfo(tz)
    now_local = (now or djtz.now()).astimezone(zone)
    today = now_local.date()
    e = (expression or "").strip().lower()

    date = _resolve_date(e, today)
    time_str, basis = _resolve_time(e)
    weekday = _WD_NAMES[date.weekday()] if date else None

    if date is None:
        note = "Could not resolve the date — ask the caller for a specific day."
    elif basis == "absent":
        note = f"{weekday} {date.isoformat()} — no specific time yet. Ask for a clock time."
    elif basis == "ambiguous":
        note = f"{weekday} {date.isoformat()} — the time is ambiguous. Ask whether it's AM or PM."
    else:
        note = f"{weekday} {date.isoformat()} at {time_str} (business time)."

    return {
        "date": date.isoformat() if date else None,
        "time": time_str,
        "weekday": weekday,
        "tz": tz,
        "time_basis": basis,
        "requires_timezone_confirmation": True,
        "resolved_phrase": expression,
        "note": note,
    }
