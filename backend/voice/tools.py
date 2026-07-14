"""
OpenAI tool (function-calling) definitions + handlers for the voice agent.

These are the SAME four capabilities the Retell agent had — but here they run as
OpenAI tools and call our existing services directly (no HTTP self-call). Pure reuse
of crm.services.scheduling + booking/lead logic. All handlers are SYNC (the agent
runs them inside a threadpool from the async WS server).
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone as djtz
from pydantic import BaseModel, ConfigDict, ValidationError

# Reuse the helpers + mappers already written for the REST function views.
from api.views import (
    _compose_start_iso,
    _day_slots,
    _event_type_for_lead,
    _fmt_time,
    _norm_time,
    _pretty_date,
    _split_name,
)
from crm.models import Lead
from crm.services import booking, scheduling
from crm.utils.validate import normalize_email, normalize_phone

logger = logging.getLogger(__name__)


# ─────────────────────────── tool schemas (OpenAI) ───────────────────────────

OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Check whether a requested date/time is open, or list a day's open times. "
                           "Always call before claiming a time is free.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Date as YYYY-MM-DD."},
                    "time": {"type": "string", "description": "Time like '2:00 PM'. Omit to list the whole day."},
                },
                "required": ["date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_scheduling_preferences",
            "description": "Record a scheduling constraint the caller just stated, so every future "
                           "availability check respects it. Call this the moment they say something "
                           "like 'not Monday', 'only afternoons', 'nothing before 2pm', or state their "
                           "own timezone/location. Only pass the field(s) they actually mentioned.",
            "parameters": {
                "type": "object",
                "properties": {
                    "exclude_weekday": {"type": "string", "description": "A weekday to AVOID, e.g. 'Monday'."},
                    "exclude_date": {"type": "string", "description": "A specific date to avoid, YYYY-MM-DD."},
                    "prefer_weekday": {"type": "string", "description": "A weekday the caller WANTS, e.g. 'Friday'."},
                    "preferred_period": {"type": "string", "description": "'morning', 'afternoon', or 'evening'."},
                    "earliest_time": {"type": "string", "description": "Nothing before this time, 24h HH:MM, business timezone."},
                    "latest_time": {"type": "string", "description": "Nothing after this time, 24h HH:MM, business timezone."},
                    "caller_timezone": {"type": "string", "description": "The caller's own IANA timezone if "
                                        "they stated where they are or what timezone they mean, e.g. "
                                        "'Asia/Dhaka', 'America/Los_Angeles'."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clear_scheduling_preference",
            "description": "Remove a previously recorded scheduling constraint when the caller changes "
                           "their mind, e.g. 'actually Monday works now'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {"type": "string", "description": "Which preference to clear: "
                              "'excluded_weekdays', 'excluded_dates', 'preferred_weekdays', "
                              "'preferred_period', 'earliest_time', 'latest_time', or 'all'."},
                },
                "required": ["field"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hold_appointment_slot",
            "description": "Hold the chosen date/time — this does NOT book it yet. Call this after the "
                           "caller names ONE specific day and time. You MUST then read the full date and "
                           "time back and get an explicit yes before calling finalize_appointment.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Chosen date YYYY-MM-DD."},
                    "time": {"type": "string", "description": "Chosen time, e.g. '2:00 PM'."},
                },
                "required": ["date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finalize_appointment",
            "description": "Actually book the held slot. Call this ONLY after reading the full date and "
                           "time back and the caller explicitly said yes. Confirm the customer's name and "
                           "email first, then pass them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Customer's confirmed full name."},
                    "email": {"type": "string", "description": "Customer's confirmed email."},
                    "summary": {"type": "string", "description": "One line of what they want."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reschedule_appointment",
            "description": "Move the caller's existing upcoming appointment to a new date/time "
                           "(returning callers). Ask their preferred new day + time first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "New date YYYY-MM-DD."},
                    "time": {"type": "string", "description": "New time, e.g. '2:00 PM'."},
                },
                "required": ["date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_notification",
            "description": "Save a summary/recap of the call for the team. Call once near the end.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string", "description": "Full recap of the conversation."}},
                "required": ["summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_info",
            "description": "Look up approved facts about Jahid, his services, service area, contact "
                           "info, property search, or scheduling from the knowledge base. Call this "
                           "BEFORE answering any factual question; answer only from what it returns.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "The customer's question."}},
                "required": ["query"],
            },
        },
    },
]


# ─────────────────────────── tool argument validation ───────────────────────────
# The LLM's function-calling JSON is untrusted input (it's model output, not a fixed
# contract) — a malformed field (wrong type, garbage nesting) must never reach a handler
# as a raw kwarg. Extra keys are ignored rather than rejected: a stray field the model
# adds shouldn't fail an otherwise-fine call.

class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _CheckAvailabilityArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _UpdateSchedulingPreferencesArgs(_ToolArgs):
    exclude_weekday: str = ""
    exclude_date: str = ""
    prefer_weekday: str = ""
    preferred_period: str = ""
    earliest_time: str = ""
    latest_time: str = ""
    caller_timezone: str = ""


class _ClearSchedulingPreferenceArgs(_ToolArgs):
    field: str = ""


class _HoldAppointmentSlotArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _FinalizeAppointmentArgs(_ToolArgs):
    name: str = ""
    email: str = ""
    summary: str = ""


class _RescheduleAppointmentArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _SendNotificationArgs(_ToolArgs):
    summary: str = ""


class _LookupInfoArgs(_ToolArgs):
    query: str = ""


_ARG_SCHEMAS = {
    "check_availability": _CheckAvailabilityArgs,
    "update_scheduling_preferences": _UpdateSchedulingPreferencesArgs,
    "clear_scheduling_preference": _ClearSchedulingPreferenceArgs,
    "hold_appointment_slot": _HoldAppointmentSlotArgs,
    "finalize_appointment": _FinalizeAppointmentArgs,
    "reschedule_appointment": _RescheduleAppointmentArgs,
    "send_notification": _SendNotificationArgs,
    "lookup_info": _LookupInfoArgs,
}


# ─────────────────────────── lead resolution ───────────────────────────

def _session_tenant(session):
    from voice import tenancy

    return tenancy.resolve_tenant(getattr(session, "tenant_id", None))


def get_lead(session) -> Lead | None:
    """Resolve the session's lead by id, else by phone (create if needed), tenant-scoped."""
    tenant = _session_tenant(session)
    if session.lead_id:
        qs = Lead.objects.filter(id=session.lead_id)
        if tenant is not None:
            qs = qs.filter(tenant=tenant)
        lead = qs.first()
        if lead:
            return lead
    e164 = normalize_phone(session.phone) if session.phone else None
    if not e164:
        return None
    qs = Lead.objects.filter(phone=e164)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    lead = qs.order_by("-created_at").first()
    if not lead:
        lead = Lead.objects.create(
            tenant=tenant, phone=e164,
            lead_source="test" if getattr(session, "is_test", False) else "manual",
            voice_consent=True,
        )
    session.lead_id = lead.id
    return lead


# ─────────────────────────── handlers ───────────────────────────

def _tz_event(lead):
    """(business timezone, event type). Spoken times are interpreted and booked in the
    BUSINESS timezone — the lead's own timezone is used only to also tell them their
    local equivalent (see _speak_when). Prevents a far-tz caller's '11 AM' from booking
    a middle-of-the-night appointment for the business."""
    tenant = getattr(lead, "tenant", None) if lead is not None else None
    return scheduling.business_timezone(tenant), _event_type_for_lead(lead)


def _speak_when(dt, tz: str, lead=None, session=None) -> str:
    """'Friday Jul 17 at 11:00 AM Eastern Time' + the caller's local equivalent when their
    timezone differs from the business timezone. Always a named zone ("Eastern Time"),
    never a bare offset or a DST-ambiguous abbreviation like "EST" (Part P1.1). The
    caller's own timezone prefers session.caller_timezone (explicitly stated this call,
    highest confidence) over the lead's on-file timezone (inferred from area code at
    intake, can be wrong) when both are available."""
    from crm.services.datetime_resolver import spoken_zone_name

    local = dt.astimezone(ZoneInfo(tz))
    out = (f"{local.strftime('%A %b %d at %I:%M %p').replace(' 0', ' ')} "
           f"{spoken_zone_name(tz, at=dt)}")
    caller_tz = (getattr(session, "caller_timezone", "") or "") if session is not None else ""
    lead_tz = caller_tz or ((getattr(lead, "timezone", "") or "") if lead is not None else "")
    if lead_tz and lead_tz != tz:
        try:
            theirs = dt.astimezone(ZoneInfo(lead_tz))
            out += (f" — that's {theirs.strftime('%I:%M %p').lstrip('0')} "
                    f"{theirs.strftime('%A')} in the caller's local time")
        except Exception:
            pass
    return out


def _preference_kwargs(session) -> dict:
    """The caller's currently-active scheduling constraints (Part P1.2), ready to splat
    into any scheduling.get_slots call so a stated exclusion/preference is never silently
    dropped on a later availability check within the same call."""
    return {
        "excluded_weekdays": list(getattr(session, "excluded_weekdays", []) or []),
        "excluded_dates": list(getattr(session, "excluded_dates", []) or []),
        "preferred_weekdays": list(getattr(session, "preferred_weekdays", []) or []),
        "preferred_period": getattr(session, "preferred_period", "") or None,
        "earliest_time": getattr(session, "earliest_time", "") or None,
        "latest_time": getattr(session, "latest_time", "") or None,
    }


def _check_availability(session, date="", time="", **_):
    """Ask-first, then 2-alternatives scheduling. We never dump a long list of slots:
    - a specific date+time → check exactly that; if taken, offer only the 2 nearest;
    - no time yet → tell the agent to ASK the caller's preferred day+time (2 as fallback)."""
    lead = get_lead(session)
    tenant = _session_tenant(session)
    tz, event_type = (_tz_event(lead) if lead
                      else (scheduling.business_timezone(tenant), _event_type_for_lead(None)))
    date = (date or "").strip()
    hm = _norm_time(time or "")
    now = djtz.now()
    prefs = _preference_kwargs(session)

    if date:
        from crm.services.datetime_resolver import validate_date_string

        ok, reason = validate_date_string(date, tenant=tenant)
        if not ok:
            return (f"That date doesn't look right ({reason}). Use the dated calendar above — "
                    f"never guess a date — and ask the caller to confirm which day they mean.")

    def _two_nearest(on_date=None):
        """The 2 closest openings — same day first if a date is given, else the soonest overall."""
        if on_date:
            day = _day_slots(event_type, tz, on_date, tenant=tenant)
            if day:
                return day[:2]
        return scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=2,
                                    tenant=tenant, **prefs)

    def _offer(slots):
        return " or ".join(_speak_when(s, tz, lead, session=session) for s in slots)

    # A specific date AND time was requested → check exactly that slot.
    if date and hm:
        requested = f"{date}T{hm}:00"
        if scheduling.is_free(event_type, requested, tz, tenant=tenant):
            aware = datetime.fromisoformat(requested).replace(tzinfo=ZoneInfo(tz))
            when = _speak_when(aware, tz, lead, session=session)
            return f"{when} is AVAILABLE. Confirm it in one short sentence, then hold it."
        alts = _two_nearest(date)
        if alts:
            return (f"{hm} on {_pretty_date(date)} is not available. Apologize briefly and offer ONLY "
                    f"these two closest times, then let them choose: {_offer(alts)}.")
        return "That time isn't open and nothing is available soon. Offer to have the team follow up."

    # No specific time yet → ASK for their preferred day+time (never read a list). Give 2 only as a
    # fallback if they explicitly ask what's open.
    alts = _two_nearest(date or None)
    fallback = f" If they insist on options, offer only: {_offer(alts)}." if alts else ""
    if date:
        return f"They named a day ({_pretty_date(date)}) but no time. Ask what time that day suits them.{fallback}"
    return f"No day or time chosen yet. Ask the caller what day and time works best — do not read a list.{fallback}"


def _spoken(slots):
    return "; ".join(f"{s.strftime('%A %b %d')} at {_fmt_time(s)}" for s in slots) if slots \
        else "no open slots soon"


def _weekday_from_name(name: str) -> int | None:
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    name = (name or "").strip().lower()
    return names.index(name) if name in names else None


def _update_scheduling_preferences(session, exclude_weekday="", exclude_date="",
                                   prefer_weekday="", preferred_period="", earliest_time="",
                                   latest_time="", caller_timezone="", **_):
    """Record a caller-stated scheduling constraint on the session (Part P1.2) — every
    subsequent check_availability/hold_appointment_slot call respects it until cleared."""
    noted = []
    if exclude_weekday:
        wd = _weekday_from_name(exclude_weekday)
        if wd is not None and wd not in session.excluded_weekdays:
            session.excluded_weekdays.append(wd)
            noted.append(f"no {exclude_weekday}")
    if exclude_date:
        if exclude_date not in session.excluded_dates:
            session.excluded_dates.append(exclude_date)
            noted.append(f"not {exclude_date}")
    if prefer_weekday:
        wd = _weekday_from_name(prefer_weekday)
        if wd is not None and wd not in session.preferred_weekdays:
            session.preferred_weekdays.append(wd)
            noted.append(f"prefer {prefer_weekday}")
    if preferred_period:
        session.preferred_period = preferred_period.strip().lower()
        noted.append(f"{session.preferred_period}s only")
    if earliest_time:
        session.earliest_time = _norm_time(earliest_time) or earliest_time
        noted.append(f"not before {session.earliest_time}")
    if latest_time:
        session.latest_time = _norm_time(latest_time) or latest_time
        noted.append(f"not after {session.latest_time}")
    if caller_timezone:
        from crm.services.datetime_resolver import is_valid_zone

        if is_valid_zone(caller_timezone):
            session.caller_timezone = caller_timezone
            session.caller_timezone_source = "stated"
            noted.append(f"caller timezone {caller_timezone}")
    if not noted:
        return "No recognizable preference in that — ask the caller to clarify."
    return f"Noted: {', '.join(noted)}. Every availability check will now respect this."


def _clear_scheduling_preference(session, field="", **_):
    """Undo a previously recorded preference (Part P1.2) — e.g. the caller says 'actually
    Monday works now'. `field='all'` resets every preference on the session."""
    resettable = {
        "excluded_weekdays": [], "excluded_dates": [], "preferred_weekdays": [],
        "preferred_period": "", "earliest_time": "", "latest_time": "",
    }
    field = (field or "").strip().lower()
    if field == "all":
        for attr, default in resettable.items():
            setattr(session, attr, default)
        return "Cleared all scheduling preferences."
    if field not in resettable:
        return f"Unknown preference '{field}' — nothing changed."
    setattr(session, field, resettable[field])
    return f"Cleared: {field}."


def _hold_appointment_slot(session, date="", time="", **_):
    """Soft-hold the caller's chosen slot — does NOT book it. The agent must read the full
    date/time back and get an explicit yes before calling finalize_appointment (Part P1.3);
    this tool's own return text says so, so the model can't skip straight to booking."""
    lead = get_lead(session)
    if not lead:
        return "I need the customer's phone number before holding a time."
    tenant = _session_tenant(session)
    if date:
        from crm.services.datetime_resolver import validate_date_string

        ok, reason = validate_date_string(date, tenant=tenant)
        if not ok:
            return (f"That date doesn't look right ({reason}). Use the dated calendar above "
                    f"and confirm the exact date with the caller before holding it.")
    start = _compose_start_iso({"date": date, "time": time})
    if not start:
        return "I need both a date and a time to hold."

    tz, event_type = _tz_event(lead)
    try:
        hold = booking.hold_appointment_slot(lead=lead, start=start, event_type=event_type, tz=tz)
    except scheduling.BookingError as exc:
        return f"That time isn't available ({exc}). Offer another slot from check_availability."
    except Exception:
        logger.exception("voice hold failed")
        return "Couldn't hold that slot. Try check_availability again."

    session.slot_hold_id = hold.id
    when = _speak_when(hold.start_time, tz, lead, session=session)
    return (f"HELD (not booked yet) for {when}. Repeat the FULL date and time back to the "
            f"caller word for word and ask them to confirm — only call finalize_appointment "
            f"after they explicitly say yes.")


def _finalize_appointment(session, name="", email="", summary="", **_):
    """Convert the active hold into a real, confirmed Appointment (Part P1.3) — the ONLY
    way an Appointment is ever created from a live call. Fails cleanly (structured
    BookingError) if the hold expired, was already used, or lost the slot to a competing
    finalize — see crm.services.booking.finalize_appointment for the transactional guard."""
    lead = get_lead(session)
    hold_id = getattr(session, "slot_hold_id", None)
    if not lead or not hold_id:
        return "There's no held time to finalize — call hold_appointment_slot first."

    from crm.models import SlotHold, SlotHoldStatus

    hold = SlotHold.objects.filter(id=hold_id, lead=lead, status=SlotHoldStatus.ACTIVE).first()
    if not hold:
        return "That hold isn't active anymore — call hold_appointment_slot again with the time."

    first = last = None
    if name:
        first, last = _split_name(name)
    is_test = getattr(session, "is_test", False)
    try:
        appt = booking.finalize_appointment(
            hold, first_name=first, last_name=last,
            email=(normalize_email(email) if email else None),
            summary=(summary or None), is_test=is_test,
        )
    except scheduling.BookingError as exc:
        return f"I couldn't finalize that ({exc}). Offer to check availability again."
    except Exception:
        logger.exception("voice finalize failed")
        return "The booking didn't go through. Offer to try another time."

    session.appointment_id = appt.id
    session.slot_hold_id = None
    from tenants import audit

    audit.log(
        "appointment.book", tenant=getattr(lead, "tenant", None),
        target_type="appointment", target_id=appt.id, lead_id=lead.id,
        is_test=is_test, via="voice_tool",
    )
    when = _speak_when(appt.start_time, hold.timezone, lead, session=session)
    if is_test:
        return f"BOOKED for {when} (test appointment saved; no real text/email is sent in test mode)."
    if not is_test:
        from crm.tasks import notify_booking

        notify_booking(appt, kind="confirmation")
    return f"BOOKED for {when}. Tell the customer it's confirmed and they'll get a text and email."


def _reschedule_appointment(session, date="", time="", **_):
    """Move the caller's next upcoming booked appointment (returning-caller flow)."""
    lead = get_lead(session)
    if not lead:
        return "I couldn't find the caller's record. Ask for the phone number they booked with."
    appt = (lead.appointments.filter(status="booked", start_time__gte=djtz.now())
            .order_by("start_time").first())
    if not appt:
        return ("No upcoming appointment found for this caller. Offer to book a NEW one "
                "instead (use check_availability + hold_appointment_slot + finalize_appointment).")

    start = _compose_start_iso({"date": date, "time": time})
    if not start:
        return "I need the new date and time to reschedule."

    tz = scheduling.business_timezone(getattr(appt, "tenant", None))
    try:
        scheduling.reschedule_booking(appt, start, tz)
    except scheduling.BookingError:
        # Offer only the two closest alternatives (same policy as check_availability).
        now = djtz.now()
        alts = scheduling.get_slots(appt.event_type, tz, now, now + timedelta(days=10),
                                    limit=2, tenant=_session_tenant(session),
                                    **_preference_kwargs(session))
        if alts:
            offer = " or ".join(_speak_when(s, tz, lead, session=session) for s in alts)
            return (f"That new time isn't available. Apologize briefly and offer ONLY these two: "
                    f"{offer}.")
        return "That time isn't available and nothing is open soon. Offer a team follow-up."

    session.appointment_id = appt.id
    from tenants import audit

    audit.log(
        "appointment.reschedule", tenant=getattr(appt, "tenant", None),
        target_type="appointment", target_id=appt.id, lead_id=lead.id, via="voice_tool",
    )
    if not getattr(session, "is_test", False):
        from crm.tasks import notify_booking

        notify_booking(appt, kind="confirmation", email_kind="reschedule_confirm")
    when = _speak_when(appt.start_time, tz, lead, session=session)
    return (f"RESCHEDULED to {when}. Confirm it in one short sentence — they'll get an "
            f"updated text and email.")


def _send_notification(session, summary="", **_):
    # Stash the agent's end-of-call recap on the session; postcall.save_call folds it into the
    # single CallLog for this call. (Previously each call created a NEW "notification" CallLog —
    # the agent calls this repeatedly per call, which spammed duplicate rows on the lead.)
    if summary:
        session.summary = str(summary)[:5000]
    return "Noted."


def _lookup_info(session, query="", **_):
    from voice import rag

    ctx = rag.context_for(query or "", tenant=_session_tenant(session))
    if not ctx:
        return ("No approved info found. Say you'll have Jahid or the team confirm the details; "
                "do not guess.")
    return ("Answer ONLY from the approved info below; do not add anything. If it doesn't cover the "
            "question, offer to have the team confirm.\n\n" + ctx)


_HANDLERS = {
    "check_availability": _check_availability,
    "update_scheduling_preferences": _update_scheduling_preferences,
    "clear_scheduling_preference": _clear_scheduling_preference,
    "hold_appointment_slot": _hold_appointment_slot,
    "finalize_appointment": _finalize_appointment,
    "reschedule_appointment": _reschedule_appointment,
    "send_notification": _send_notification,
    "lookup_info": _lookup_info,
}


def run_tool(session, name: str, args: dict) -> str:
    """Dispatch a tool call. Returns a short string the LLM uses to phrase its reply."""
    handler = _HANDLERS.get(name)
    if not handler:
        return f"Unknown tool {name}."

    schema = _ARG_SCHEMAS.get(name)
    validated_args = {}
    if schema is not None:
        try:
            validated_args = schema.model_validate(args or {}).model_dump()
        except ValidationError as exc:
            logger.warning("tool %s received malformed arguments (raw=%r): %s", name, args, exc)
            return "I didn't quite catch that — could you repeat the day and time?"

    try:
        return handler(session, **validated_args)
    except scheduling.BookingError as exc:
        logger.info("tool %s booking error: %s", name, exc)
        return f"That time isn't available ({exc}). Offer another time."
    except (ConnectionError, TimeoutError) as exc:
        logger.warning("tool %s network error: %s", name, exc)
        return "I'm having trouble reaching our system right now — let me try that again in a moment."
    except Exception:
        logger.exception("tool %s failed", name)
        return "Something went wrong with that step; let me try again."
