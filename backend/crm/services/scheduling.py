"""
Native scheduling — our own calendar (replaces Cal.com). Spec §9.

Availability is computed from a working-hours config (settings.SCHEDULING) minus any
already-booked Appointments. Bookings are written straight to the Appointment table,
with a conflict re-check to prevent double-booking. No external API.

Interface used by the Retell function views:
  - get_slots(event_type, tz, start_dt, end_dt, limit)  → list[datetime] (free starts)
  - create_booking(lead, start, event_type, tz, notes)  → Appointment (raises BookingError)
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone as dj_tz

from crm.models import Appointment, EventType, TimeOff


class BookingError(Exception):
    """Raised when a slot can't be booked (taken / outside hours / bad input)."""


# Per-event-type duration (minutes). Falls back to settings default.
_DURATIONS = {
    EventType.BUYER: 45,
    EventType.SELLER: 45,
    EventType.RENTAL: 30,
    EventType.INVESTOR: 45,
    EventType.MORTGAGE: 20,
    EventType.FORECLOSURE: 20,
    EventType.GENERAL: 30,
}


def _cfg() -> dict:
    return getattr(settings, "SCHEDULING", {})


def duration_minutes(event_type: str) -> int:
    return _DURATIONS.get(event_type, _cfg().get("DEFAULT_SLOT_MINUTES", 30))


def _resolve_tz(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz or settings.TIME_ZONE)
    except Exception:
        return ZoneInfo(settings.TIME_ZONE)


def _working_window(day_local: datetime) -> tuple[datetime, datetime] | None:
    """(open, close) datetimes for a given local day, or None if a non-working day."""
    cfg = _cfg()
    workdays = cfg.get("WORKDAYS", [0, 1, 2, 3, 4])  # Mon–Fri (Mon=0)
    if day_local.weekday() not in workdays:
        return None
    open_h = cfg.get("OPEN_HOUR", 9)
    close_h = cfg.get("CLOSE_HOUR", 18)
    open_dt = day_local.replace(hour=open_h, minute=0, second=0, microsecond=0)
    close_dt = day_local.replace(hour=close_h, minute=0, second=0, microsecond=0)
    return open_dt, close_dt


def _booked_intervals(start_utc: datetime, end_utc: datetime, tenant=None) -> list[tuple[datetime, datetime]]:
    """Existing booked appointments overlapping [start, end), as UTC (start, end) tuples.
    Scoped to `tenant` when given (Part P — avoid cross-tenant slot blocking)."""
    qs = Appointment.objects.filter(
        status="booked", is_test=False,
        start_time__lt=end_utc, start_time__gte=start_utc - timedelta(hours=4),
    ).only("start_time", "event_type")
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    intervals = []
    for appt in qs:
        if not appt.start_time:
            continue
        dur = duration_minutes(appt.event_type)
        intervals.append((appt.start_time, appt.start_time + timedelta(minutes=dur)))
    return intervals


def _timeoff_intervals(start_utc: datetime, end_utc: datetime, tenant=None) -> list[tuple[datetime, datetime]]:
    """Active day-off / vacation windows overlapping [start, end), as UTC tuples.
    Day-offs BLOCK availability (a user is away). Tenant-scoped when given."""
    qs = TimeOff.objects.filter(start__lt=end_utc, end__gt=start_utc).only("start", "end")
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    return [(t.start, t.end) for t in qs]


def _google_intervals(start_utc: datetime, end_utc: datetime, tenant=None) -> list[tuple[datetime, datetime]]:
    """Busy windows from the tenant's SYNCED Google Calendar (the owner's real calendar) overlapping
    [start, end). This is what stops the AI from booking over an externally-created meeting — without
    it, availability is computed from our own DB only. Timed events only: all-day events are usually
    informational (birthdays/reminders), and genuine time off is modelled via TimeOff. Tenant-scoped;
    a no-op for tenants with no Google account connected (their event cache is empty)."""
    if tenant is None:
        return []
    from crm.models import GoogleCalendarEvent

    qs = (GoogleCalendarEvent.objects
          .filter(tenant=tenant, all_day=False, start__lt=end_utc, end__gt=start_utc)
          .exclude(status="cancelled")
          .only("start", "end"))
    return [(e.start, e.end) for e in qs if e.start and e.end]


def _busy_intervals(start_utc: datetime, end_utc: datetime, tenant=None) -> list[tuple[datetime, datetime]]:
    """All windows that make a slot unavailable: our booked appointments + day-offs + the tenant's
    synced Google Calendar events (so we never double-book over the owner's real calendar)."""
    return (
        _booked_intervals(start_utc, end_utc, tenant=tenant)
        + _timeoff_intervals(start_utc, end_utc, tenant=tenant)
        + _google_intervals(start_utc, end_utc, tenant=tenant)
    )


def _overlaps(s: datetime, e: datetime, intervals: list[tuple[datetime, datetime]]) -> bool:
    return any(s < ie and e > is_ for (is_, ie) in intervals)


def get_slots(event_type: str, tz: str, start_dt: datetime, end_dt: datetime,
              limit: int = 3, tenant=None, exclude_weekdays=None, time_window=None) -> list[datetime]:
    """
    Return up to `limit` free start datetimes (tz-aware, in the business tz) between
    start_dt and end_dt, respecting working hours, a lead-time buffer, existing
    bookings, and day-off (TimeOff) blocks. Tenant-scoped when given (Part P).

    Optional in-call constraints (Phase 1B): `exclude_weekdays` = set of Mon=0..Sun=6 to skip
    (e.g. the caller can't do Mondays); `time_window` = (open_hour, close_hour) to narrow to a
    period of the day (morning/afternoon/evening). Both default to no constraint.
    """
    cfg = _cfg()
    zone = _resolve_tz(tz)
    dur = duration_minutes(event_type)
    step = cfg.get("SLOT_STEP_MINUTES", dur)
    buffer_min = cfg.get("LEAD_TIME_BUFFER_MINUTES", 120)
    exclude = set(exclude_weekdays or ())

    earliest = max(start_dt, dj_tz.now() + timedelta(minutes=buffer_min))
    booked = _busy_intervals(start_dt, end_dt, tenant=tenant)

    slots: list[datetime] = []
    day = earliest.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = end_dt.astimezone(zone)

    while day <= end_local and len(slots) < limit:
        if exclude and day.weekday() in exclude:  # caller ruled this weekday out
            day += timedelta(days=1)
            continue
        window = _working_window(day)
        if window:
            open_dt, close_dt = window
            if time_window:  # narrow to a period of the day; if it falls outside hours, 0 slots that day
                lo, hi = time_window
                open_dt = open_dt.replace(hour=max(open_dt.hour, lo), minute=0)
                close_dt = close_dt.replace(hour=min(close_dt.hour, hi), minute=0)
            cursor = open_dt
            while cursor + timedelta(minutes=dur) <= close_dt and len(slots) < limit:
                cursor_utc = cursor.astimezone(ZoneInfo("UTC"))
                end_utc = cursor_utc + timedelta(minutes=dur)
                if cursor.astimezone(ZoneInfo("UTC")) >= earliest.astimezone(ZoneInfo("UTC")) \
                        and not _overlaps(cursor_utc, end_utc, booked):
                    slots.append(cursor)
                cursor += timedelta(minutes=step)
        day += timedelta(days=1)
    return slots


def is_free(event_type: str, start, tz: str, tenant=None) -> bool:
    """True if a specific requested start is bookable: future (past buffer), inside
    working hours, and not overlapping an existing booking or a day-off block."""
    start_dt = _parse_dt(start, tz)
    if start_dt is None:
        return False
    dur = duration_minutes(event_type)
    buffer_min = _cfg().get("LEAD_TIME_BUFFER_MINUTES", 120)

    s_utc = start_dt.astimezone(ZoneInfo("UTC"))
    e_utc = s_utc + timedelta(minutes=dur)
    if s_utc < (dj_tz.now() + timedelta(minutes=buffer_min)).astimezone(ZoneInfo("UTC")):
        return False

    local = start_dt.astimezone(_resolve_tz(tz))
    window = _working_window(local)
    if not window:
        return False
    open_dt, close_dt = window
    if not (open_dt <= local and local + timedelta(minutes=dur) <= close_dt):
        return False

    return not _overlaps(s_utc, e_utc, _busy_intervals(s_utc - timedelta(hours=4), e_utc, tenant=tenant))


def create_booking(*, lead, start, event_type: str, tz: str, notes: str = "",
                   is_test: bool = False) -> Appointment:
    """
    Book `start` for `lead`. `start` may be a tz-aware datetime or ISO string.
    Re-checks the slot is free, then writes an Appointment. Raises BookingError on conflict.

    The conflict re-check + insert run inside a single transaction with `select_for_update`
    on the overlapping rows, so two concurrent calls can't both win the same slot (the second
    blocks on the lock, then fails the re-check). `is_test` bookings are saved but never block
    availability (see `_booked_intervals`).
    """
    start_dt = _parse_dt(start, tz)
    if start_dt is None:
        raise BookingError("invalid start time")

    dur = duration_minutes(event_type)
    start_utc = start_dt.astimezone(ZoneInfo("UTC"))
    end_utc = start_utc + timedelta(minutes=dur)
    tenant = getattr(lead, "tenant", None)

    with transaction.atomic():
        # Lock real booked rows overlapping this window so concurrent bookings serialize.
        # (No-op on SQLite; enforced on Postgres in production.)
        lock_qs = Appointment.objects.select_for_update().filter(
            status="booked", is_test=False,
            start_time__lt=end_utc, start_time__gte=start_utc - timedelta(hours=4),
        )
        if tenant is not None:
            lock_qs = lock_qs.filter(tenant=tenant)
        list(lock_qs)  # materialize to take the row locks

        # Conflict re-check (double-book guard + day-off block), tenant-scoped.
        if _overlaps(start_utc, end_utc,
                     _busy_intervals(start_utc - timedelta(hours=4), end_utc, tenant=tenant)):
            raise BookingError("slot already booked")

        return Appointment.objects.create(
            tenant=tenant,
            lead=lead,
            event_type=event_type,
            start_time=start_utc,
            timezone=tz or settings.TIME_ZONE,
            notes=notes or "",
            status="booked",
            is_test=is_test,
        )


def reschedule_booking(appt, new_start, tz: str):
    """Move an existing appointment to new_start (conflict-checked). Raises BookingError."""
    start_dt = _parse_dt(new_start, tz)
    if start_dt is None:
        raise BookingError("invalid start time")
    if not is_free(appt.event_type, start_dt, tz, tenant=getattr(appt, "tenant", None)):
        raise BookingError("slot not available")
    appt.start_time = start_dt.astimezone(ZoneInfo("UTC"))
    appt.timezone = tz or settings.TIME_ZONE
    appt.status = "booked"
    appt.save(update_fields=["start_time", "timezone", "status"])
    return appt


def cancel_booking(appt):
    """Mark an appointment cancelled (frees the slot for others)."""
    appt.status = "cancelled"
    appt.save(update_fields=["status"])
    return appt


def _parse_dt(value, tz: str) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_resolve_tz(tz))
    return dt
