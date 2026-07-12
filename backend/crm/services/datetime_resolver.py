"""
Resolve a spoken date/time phrase ("day after tomorrow at 2", "next Monday morning") into a
concrete date + time, in BACKEND CODE rather than trusting the model's arithmetic.

Anchored in the BUSINESS timezone so the resolved weekday matches the 14-day calendar the prompt
already injects (that table stays authoritative for in-range dates; this resolver's real value is
robustness + phrases beyond 14 days). Deliberately conservative about TIME: a bare "at 2" or a
period word ("afternoon") is NOT pinned to a clock time — it is flagged so the agent asks.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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
            # "next <weekday>": never today, and never a week early. If the weekday is still ahead
            # THIS week (or is today), jump to the following week; if it already passed this week
            # the upcoming instance IS next week's, so keep it. "this <weekday>"/bare = the upcoming.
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
    """(hhmm | None, basis) where basis is 'explicit' | 'ambiguous' | 'absent'.
    Only an unambiguous clock time is 'explicit'; a period word or a bare number is 'ambiguous'
    (ask AM/PM), never silently picked."""
    from api.views import _norm_time

    m = re.search(r"\b(\d{1,2}:\d{2}\s*(?:am|pm|a\.m\.|p\.m\.)?|\d{1,2}\s*(?:am|pm|a\.m\.|p\.m\.))\b", e)
    if m:
        raw = m.group(1)
        norm = _norm_time(raw)
        if norm:
            # Bare 'H:MM' with no am/pm and H<8 almost certainly meant the afternoon — don't assume.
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
        "requires_timezone_confirmation": True,   # voice handler overrides from live session state
        "resolved_phrase": expression,
        "note": note,
    }
