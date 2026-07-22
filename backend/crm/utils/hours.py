"""
Local calling-window guard (spec §3.1: "Do not call outside permitted local
calling hours"). Uses the lead's phone-area-code timezone when known.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone as dj_tz

from .validate import infer_timezone


def is_within_calling_window(lead) -> tuple[bool, str]:
    """
    Returns (allowed, reason). `allowed` False means do NOT dial right now.
    Window is [CALL_WINDOW_START_HOUR, CALL_WINDOW_END_HOUR) in the lead's local tz.

    When the lead's timezone is UNKNOWN (no explicit tz and area-code inference fails), we do NOT
    guess Eastern — a West-Coast lead would be dialed 3 hours too early. Instead we require the time
    to be inside the window in BOTH the easternmost and westernmost US zones, so the call can't
    violate local calling hours wherever the lead actually is (TCPA-safe default).
    """
    start = settings.CALL_WINDOW_START_HOUR
    end = settings.CALL_WINDOW_END_HOUR

    tz_name = lead.timezone or infer_timezone(lead.phone)
    tz = None
    if tz_name:
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = None

    if tz is not None:
        now_local: datetime = dj_tz.now().astimezone(tz)
        if start <= now_local.hour < end:
            return True, f"within window ({now_local:%H:%M} {tz_name})"
        return False, f"outside calling window ({now_local:%H:%M} {tz_name}, allowed {start}:00-{end}:00)"

    # Unknown timezone → conservative: inside the window in both ET (latest local time → "too late"
    # bound) and PT (earliest local time → "too early" bound).
    now = dj_tz.now()
    east = now.astimezone(ZoneInfo("America/New_York"))
    west = now.astimezone(ZoneInfo("America/Los_Angeles"))
    if start <= west.hour < end and start <= east.hour < end:
        return True, f"within conservative window (ET {east:%H:%M} / PT {west:%H:%M}, tz unknown)"
    return False, (f"outside conservative calling window (ET {east:%H:%M} / PT {west:%H:%M}, "
                   f"tz unknown, allowed {start}:00-{end}:00 across US zones)")
