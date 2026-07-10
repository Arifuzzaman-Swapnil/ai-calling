"""
Local calling-window guard (spec §3.1: "Do not call outside permitted local
calling hours"). Uses the lead's phone-area-code timezone when known.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone as dj_tz

from .validate import infer_timezone


def is_within_calling_window(lead) -> tuple[bool, str]:
    """
    Returns (allowed, reason). `allowed` False means do NOT dial right now.
    Window is [CALL_WINDOW_START_HOUR, CALL_WINDOW_END_HOUR) in the lead's local tz.
    """
    tz_name = lead.timezone or infer_timezone(lead.phone) or settings.TIME_ZONE
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo(settings.TIME_ZONE)

    now_local: datetime = dj_tz.now().astimezone(tz)
    start = settings.CALL_WINDOW_START_HOUR
    end = settings.CALL_WINDOW_END_HOUR

    if start <= now_local.hour < end:
        return True, f"within window ({now_local:%H:%M} {tz_name})"
    return False, f"outside calling window ({now_local:%H:%M} {tz_name}, allowed {start}:00-{end}:00)"


def get_next_morning(lead, now: datetime) -> datetime:
    """Returns a datetime for the next start of the calling window in the lead's local tz."""
    tz_name = lead.timezone or infer_timezone(lead.phone) or settings.TIME_ZONE
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo(settings.TIME_ZONE)

    now_local = now.astimezone(tz)
    start = settings.CALL_WINDOW_START_HOUR

    # If it's before the window today, set it to today's start hour.
    # Otherwise, set it to tomorrow's start hour.
    if now_local.hour < start:
        target = now_local.replace(hour=start, minute=0, second=0, microsecond=0)
    else:
        target = (now_local + timedelta(days=1)).replace(hour=start, minute=0, second=0, microsecond=0)
    
    return target.astimezone(now.tzinfo)
