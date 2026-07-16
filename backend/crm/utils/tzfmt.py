"""
Format a booking time for the customer. Appointments are stored/operated in the BUSINESS
timezone, but an out-of-zone caller confirmed the time relative to their own zone — so the
confirmation SMS/email and reminders must show BOTH, e.g.
    "Tuesday Jul 15, 2:00 PM Eastern (11:00 AM Pacific your time)"
Otherwise the timezone-confirmation done on the call is undone by a business-tz-only message.
"""
from zoneinfo import ZoneInfo

_LABELS = {
    "America/New_York": "Eastern", "America/Chicago": "Central", "America/Denver": "Mountain",
    "America/Los_Angeles": "Pacific", "America/Phoenix": "Arizona",
    "America/Anchorage": "Alaska", "Pacific/Honolulu": "Hawaii",
}


def tz_label(tz: str) -> str:
    return _LABELS.get(tz, (tz or "").split("/")[-1].replace("_", " ") or "local")


def _in(dt, tz: str):
    try:
        return dt.astimezone(ZoneInfo(tz))
    except Exception:
        return dt


def format_when(start_time, business_tz: str, caller_tz: str = "", *, with_date: bool = True) -> str:
    """Booking time in the business zone, plus the caller's local time when it's a different zone."""
    biz = business_tz or "America/New_York"
    local = _in(start_time, biz)
    fmt = "%A %b %d, %I:%M %p" if with_date else "%I:%M %p"
    base = local.strftime(fmt).replace(" 0", " ").lstrip("0") + f" {tz_label(biz)}"
    if caller_tz and caller_tz != biz:
        cl = _in(start_time, caller_tz).strftime("%I:%M %p").replace(" 0", " ").lstrip("0")
        base += f" ({cl} {tz_label(caller_tz)} your time)"
    return base
