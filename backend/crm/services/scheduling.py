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
from django.db import IntegrityError, transaction
from django.utils import timezone as dj_tz

from crm.models import Appointment, EventType, TimeOff


class BookingError(Exception):
    """Raised when a slot can't be booked (taken / outside hours / bad input).

    Carries a machine-readable `code` alongside the human-readable message so callers
    (REST views, voice tools) can build a stable API contract instead of string-matching
    the message, which is free to reword."""

    def __init__(self, message: str, code: str = "booking_error"):
        super().__init__(message)
        self.code = code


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


def _cfg(tenant=None) -> dict:
    """Scheduling config: settings.SCHEDULING overridden by the tenant's Settings-page
    values (TenantConfig.open_hour/close_hour/workdays/min_lead_days/etc — Part P1.4) when
    set. Every availability path (get_slots, is_free, create_booking, reschedule_booking)
    goes through this, so a per-tenant policy change takes effect everywhere at once."""
    base = dict(getattr(settings, "SCHEDULING", {}))
    base.setdefault("MAX_BOOKING_WINDOW_DAYS", 90)
    base.setdefault("HOLIDAYS", [])
    cfg = getattr(tenant, "config", None) if tenant is not None else None
    if cfg is not None:
        if cfg.open_hour is not None:
            base["OPEN_HOUR"] = cfg.open_hour
        if cfg.close_hour is not None:
            base["CLOSE_HOUR"] = cfg.close_hour
        if cfg.workdays:
            base["WORKDAYS"] = cfg.workdays
        if cfg.min_lead_days is not None:
            base["MIN_LEAD_DAYS"] = cfg.min_lead_days
        if cfg.max_booking_window_days is not None:
            base["MAX_BOOKING_WINDOW_DAYS"] = cfg.max_booking_window_days
        if cfg.slot_step_minutes is not None:
            base["SLOT_STEP_MINUTES"] = cfg.slot_step_minutes
        if cfg.buffer_minutes is not None:
            base["LEAD_TIME_BUFFER_MINUTES"] = cfg.buffer_minutes
        if cfg.holidays:
            base["HOLIDAYS"] = cfg.holidays
    return base


def business_timezone(tenant=None) -> str:
    """The canonical scheduling timezone: TenantConfig.timezone else settings.TIME_ZONE.
    ALL availability math, interpretation of spoken times, and stored Appointment.timezone
    use this zone; a lead's own timezone is for display conversion only."""
    cfg = getattr(tenant, "config", None) if tenant is not None else None
    if cfg is not None and getattr(cfg, "timezone", ""):
        return cfg.timezone
    return settings.TIME_ZONE


def min_start(tenant=None) -> datetime:
    """Earliest bookable instant (spec: appointments start no earlier than the day after
    tomorrow, evaluated in the business timezone). Tunable via SCHED_MIN_LEAD_DAYS."""
    days = _cfg(tenant).get("MIN_LEAD_DAYS", 2)
    zone = _resolve_tz(business_timezone(tenant))
    today = dj_tz.now().astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return today + timedelta(days=days)


def duration_minutes(event_type: str, tenant=None) -> int:
    """Per-event-type duration: tenant override (TenantConfig.event_durations) first, then
    the built-in defaults, then the global fallback slot length."""
    cfg = getattr(tenant, "config", None) if tenant is not None else None
    if cfg is not None and cfg.event_durations and event_type in cfg.event_durations:
        return cfg.event_durations[event_type]
    return _DURATIONS.get(event_type, _cfg(tenant).get("DEFAULT_SLOT_MINUTES", 30))


def _resolve_tz(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz or settings.TIME_ZONE)
    except Exception:
        return ZoneInfo(settings.TIME_ZONE)


def _working_window(day_local: datetime, cfg: dict | None = None) -> tuple[datetime, datetime] | None:
    """(open, close) datetimes for a given local day, or None if a non-working day."""
    cfg = cfg if cfg is not None else _cfg()
    workdays = cfg.get("WORKDAYS", [0, 1, 2, 3, 4])  # Mon–Fri (Mon=0)
    if day_local.weekday() not in workdays:
        return None
    open_h = cfg.get("OPEN_HOUR", 9)
    close_h = cfg.get("CLOSE_HOUR", 18)
    open_dt = day_local.replace(hour=open_h, minute=0, second=0, microsecond=0)
    close_dt = day_local.replace(hour=close_h, minute=0, second=0, microsecond=0)
    return open_dt, close_dt


def _booked_intervals(start_utc: datetime, end_utc: datetime, tenant=None,
                      exclude_pk=None) -> list[tuple[datetime, datetime]]:
    """Existing booked appointments overlapping [start, end), as UTC (start, end) tuples.
    Scoped to `tenant` when given (Part P — avoid cross-tenant slot blocking). `exclude_pk`
    skips one appointment's own row — needed when re-checking availability for a RESCHEDULE
    of that same appointment, so it never appears to conflict with itself."""
    qs = Appointment.objects.filter(
        status="booked", is_test=False,
        start_time__lt=end_utc, start_time__gte=start_utc - timedelta(hours=4),
    ).only("start_time", "event_type")
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    intervals = []
    for appt in qs:
        if not appt.start_time:
            continue
        dur = duration_minutes(appt.event_type, tenant=tenant)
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
    [start, end). Without this, availability is computed from our own DB only, so the AI can book over
    an externally-created meeting already on the owner's calendar. Timed events only (all-day events
    are usually informational — birthdays/reminders — and genuine time off is modelled via TimeOff);
    cancelled excluded; tenant-scoped; a no-op when no Google account is connected (cache is empty)."""
    if tenant is None:
        return []
    from crm.models import GoogleCalendarEvent

    qs = (GoogleCalendarEvent.objects
          .filter(tenant=tenant, all_day=False, start__lt=end_utc, end__gt=start_utc)
          .exclude(status="cancelled")
          .only("start", "end"))
    return [(e.start, e.end) for e in qs if e.start and e.end]


def _busy_intervals(start_utc: datetime, end_utc: datetime, tenant=None,
                    exclude_pk=None) -> list[tuple[datetime, datetime]]:
    """All windows that make a slot unavailable: booked appointments + day-offs + the tenant's synced
    Google Calendar events (so we never double-book over the owner's real calendar)."""
    return (
        _booked_intervals(start_utc, end_utc, tenant=tenant, exclude_pk=exclude_pk)
        + _timeoff_intervals(start_utc, end_utc, tenant=tenant)
        + _google_intervals(start_utc, end_utc, tenant=tenant)
    )


def _overlaps(s: datetime, e: datetime, intervals: list[tuple[datetime, datetime]]) -> bool:
    return any(s < ie and e > is_ for (is_, ie) in intervals)


def _lock_tenant_bookings(tenant) -> None:
    """Serialize a tenant's concurrent bookings via a Postgres transaction advisory lock so the
    conflict re-check in create_booking/reschedule_booking is authoritative even for a still-free
    slot (Phase 2, 2B). No-op on SQLite. Must be called inside transaction.atomic()."""
    from crm.utils.pg_locks import advisory_xact_lock

    advisory_xact_lock("booking", getattr(tenant, "id", None) or 0)


_PERIOD_BOUNDS = {
    "morning": (0, 12),
    "afternoon": (12, 17),
    "evening": (17, 24),
}


def _slot_allowed_by_preferences(local_dt: datetime, *, excluded_weekdays=None,
                                 excluded_dates=None, preferred_weekdays=None,
                                 preferred_period=None, earliest_time=None,
                                 latest_time=None) -> bool:
    """A slot's LOCAL (business-tz) start must satisfy every caller-stated constraint
    (voice/state.py's Session preference fields — Part P1.2). All params are optional;
    an unset one imposes no restriction."""
    if excluded_weekdays and local_dt.weekday() in excluded_weekdays:
        return False
    if excluded_dates and local_dt.date().isoformat() in excluded_dates:
        return False
    if preferred_weekdays and local_dt.weekday() not in preferred_weekdays:
        return False
    if preferred_period:
        bounds = _PERIOD_BOUNDS.get(preferred_period)
        if bounds and not (bounds[0] <= local_dt.hour < bounds[1]):
            return False
    if earliest_time:
        try:
            h, m = (int(x) for x in earliest_time.split(":")[:2])
            if (local_dt.hour, local_dt.minute) < (h, m):
                return False
        except (ValueError, TypeError):
            pass
    if latest_time:
        try:
            h, m = (int(x) for x in latest_time.split(":")[:2])
            if (local_dt.hour, local_dt.minute) > (h, m):
                return False
        except (ValueError, TypeError):
            pass
    return True


def get_slots(event_type: str, tz: str, start_dt: datetime, end_dt: datetime,
              limit: int = 3, tenant=None, *, excluded_weekdays=None, excluded_dates=None,
              preferred_weekdays=None, preferred_period=None, earliest_time=None,
              latest_time=None) -> list[datetime]:
    """
    Return up to `limit` free start datetimes (tz-aware, in the lead's tz) between
    start_dt and end_dt, respecting working hours, a lead-time buffer, existing
    bookings, day-off (TimeOff) blocks, tenant holidays, and the tenant's maximum
    booking window. Tenant-scoped when given (Part P). The `excluded_*`/`preferred_*`
    kwargs thread in a caller's stated scheduling preferences (Part P1.2) — e.g. "not
    Monday" or "only afternoons" — so a corrected constraint is never silently dropped
    on the next availability check within the same call.
    """
    cfg = _cfg(tenant)
    zone = _resolve_tz(tz)
    dur = duration_minutes(event_type, tenant=tenant)
    step = cfg.get("SLOT_STEP_MINUTES", dur)
    buffer_min = cfg.get("LEAD_TIME_BUFFER_MINUTES", 120)
    holidays = set(cfg.get("HOLIDAYS", []))
    window_cap = min_start(tenant) + timedelta(days=cfg.get("MAX_BOOKING_WINDOW_DAYS", 90))

    earliest = max(start_dt, dj_tz.now() + timedelta(minutes=buffer_min), min_start(tenant))
    end_dt = min(end_dt, window_cap)
    booked = _busy_intervals(start_dt, end_dt, tenant=tenant)

    slots: list[datetime] = []
    day = earliest.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = end_dt.astimezone(zone)

    while day <= end_local and len(slots) < limit:
        if day.date().isoformat() in holidays:
            day += timedelta(days=1)
            continue
        window = _working_window(day, cfg)
        if window:
            open_dt, close_dt = window
            cursor = open_dt
            while cursor + timedelta(minutes=dur) <= close_dt and len(slots) < limit:
                cursor_utc = cursor.astimezone(ZoneInfo("UTC"))
                end_utc = cursor_utc + timedelta(minutes=dur)
                if cursor.astimezone(ZoneInfo("UTC")) >= earliest.astimezone(ZoneInfo("UTC")) \
                        and not _overlaps(cursor_utc, end_utc, booked) \
                        and _slot_allowed_by_preferences(
                            cursor, excluded_weekdays=excluded_weekdays,
                            excluded_dates=excluded_dates, preferred_weekdays=preferred_weekdays,
                            preferred_period=preferred_period, earliest_time=earliest_time,
                            latest_time=latest_time):
                    slots.append(cursor)
                cursor += timedelta(minutes=step)
        day += timedelta(days=1)
    return slots


def is_free(event_type: str, start, tz: str, tenant=None, exclude_pk=None) -> bool:
    """True if a specific requested start is bookable: future (past buffer), inside
    working hours, and not overlapping an existing booking or a day-off block.
    `exclude_pk` skips one appointment's own row — pass the appointment being rescheduled
    so a small adjustment near its own current time is never rejected as "conflicting"
    with itself."""
    start_dt = _parse_dt(start, tz)
    if start_dt is None:
        return False
    cfg = _cfg(tenant)
    dur = duration_minutes(event_type, tenant=tenant)
    buffer_min = cfg.get("LEAD_TIME_BUFFER_MINUTES", 120)

    s_utc = start_dt.astimezone(ZoneInfo("UTC"))
    e_utc = s_utc + timedelta(minutes=dur)
    if s_utc < (dj_tz.now() + timedelta(minutes=buffer_min)).astimezone(ZoneInfo("UTC")):
        return False
    if s_utc < min_start(tenant).astimezone(ZoneInfo("UTC")):
        return False  # policy: no same-day / next-day bookings (day-after-tomorrow rule)
    window_cap = min_start(tenant) + timedelta(days=cfg.get("MAX_BOOKING_WINDOW_DAYS", 90))
    if s_utc > window_cap.astimezone(ZoneInfo("UTC")):
        return False  # policy: nothing bookable beyond the tenant's max booking window

    local = start_dt.astimezone(_resolve_tz(tz))
    if local.date().isoformat() in set(cfg.get("HOLIDAYS", [])):
        return False
    window = _working_window(local, cfg)
    if not window:
        return False
    open_dt, close_dt = window
    if not (open_dt <= local and local + timedelta(minutes=dur) <= close_dt):
        return False

    return not _overlaps(s_utc, e_utc, _busy_intervals(s_utc - timedelta(hours=4), e_utc,
                                                       tenant=tenant, exclude_pk=exclude_pk))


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
        raise BookingError("invalid start time", code="invalid_start_time")

    tenant = getattr(lead, "tenant", None)
    dur = duration_minutes(event_type, tenant=tenant)
    start_utc = start_dt.astimezone(ZoneInfo("UTC"))
    end_utc = start_utc + timedelta(minutes=dur)
    if start_utc < min_start(tenant).astimezone(ZoneInfo("UTC")):
        raise BookingError("too soon — appointments start no earlier than the day after tomorrow",
                           code="too_soon")
    cap = min_start(tenant) + timedelta(days=_cfg(tenant).get("MAX_BOOKING_WINDOW_DAYS", 90))
    if start_utc > cap.astimezone(ZoneInfo("UTC")):
        raise BookingError("too far out — beyond the booking window", code="too_far_out")

    with transaction.atomic():
        # Serialize a tenant's concurrent bookings so the conflict re-check below is
        # authoritative (Phase 2, 2B). select_for_update alone is insufficient: when the slot is
        # still free there are NO overlapping booked rows to lock, so two concurrent connections
        # would both pass the re-check and both insert. The advisory lock (Postgres; no-op on
        # SQLite) closes that true-concurrency double-book race.
        _lock_tenant_bookings(tenant)

        # Lock any real booked rows overlapping this window (secondary guard once one exists).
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
            raise BookingError("slot already booked", code="slot_conflict")

        try:
            return Appointment.objects.create(
                tenant=tenant,
                lead=lead,
                event_type=event_type,
                start_time=start_utc,
                timezone=tz or settings.TIME_ZONE,
                notes=notes or "",
                status="booked",
                is_test=is_test,
                # Manage links stop working 30 days after the appointment (Phase 2, 2J) — long
                # enough for any legitimate reschedule, not valid forever if the email leaks.
                manage_token_expires_at=start_utc + timedelta(days=30),
            )
        except IntegrityError:
            # Lost the empty-slot race to a concurrent booking — the DB unique constraint
            # (uniq_booked_slot_per_tenant_event) is the backstop the row lock can't provide.
            raise BookingError("slot already booked", code="slot_conflict")


def reschedule_booking(appt, new_start, tz: str):
    """Move an existing appointment to new_start (conflict-checked). Raises BookingError.

    Wrapped in the same transaction.atomic/select_for_update pattern as create_booking
    (Part P1.4) — the plain is_free() pre-check below is still useful as a cheap early
    rejection, but the row lock + re-check inside the transaction is the actual guard
    against two concurrent reschedules (or a reschedule racing a fresh booking) both
    winning the same slot.
    """
    start_dt = _parse_dt(new_start, tz)
    if start_dt is None:
        raise BookingError("invalid start time", code="invalid_start_time")
    tenant = getattr(appt, "tenant", None)
    if not is_free(appt.event_type, start_dt, tz, tenant=tenant, exclude_pk=appt.pk):
        raise BookingError("slot not available", code="slot_conflict")

    dur = duration_minutes(appt.event_type, tenant=tenant)
    start_utc = start_dt.astimezone(ZoneInfo("UTC"))
    end_utc = start_utc + timedelta(minutes=dur)

    with transaction.atomic():
        # Same tenant-level serialization as create_booking (see there) — the row lock alone
        # can't prevent a concurrent reschedule/booking from both winning an empty slot.
        _lock_tenant_bookings(tenant)

        lock_qs = Appointment.objects.select_for_update().filter(
            status="booked", is_test=False,
            start_time__lt=end_utc, start_time__gte=start_utc - timedelta(hours=4),
        ).exclude(pk=appt.pk)
        if tenant is not None:
            lock_qs = lock_qs.filter(tenant=tenant)
        list(lock_qs)  # materialize to take the row locks

        if _overlaps(start_utc, end_utc,
                     _busy_intervals(start_utc - timedelta(hours=4), end_utc, tenant=tenant,
                                     exclude_pk=appt.pk)):
            raise BookingError("slot already booked", code="slot_conflict")

        appt.start_time = start_utc
        appt.timezone = tz or settings.TIME_ZONE
        appt.status = "booked"
        try:
            appt.save(update_fields=["start_time", "timezone", "status"])
        except IntegrityError:
            # Concurrent booking took this slot first (uniq_booked_slot_per_tenant_event).
            raise BookingError("slot already booked", code="slot_conflict")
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
