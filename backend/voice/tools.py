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
            "name": "book_appointment",
            "description": "Book the chosen slot. Confirm the customer's name and email first, then pass them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Chosen date YYYY-MM-DD."},
                    "time": {"type": "string", "description": "Chosen time, e.g. '2:00 PM'."},
                    "name": {"type": "string", "description": "Customer's confirmed full name."},
                    "email": {"type": "string", "description": "Customer's confirmed email."},
                    "summary": {"type": "string", "description": "One line of what they want."},
                },
                "required": ["date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_booking",
            "description": "Finalize the just-booked appointment and send the text/email confirmation.",
            "parameters": {"type": "object", "properties": {}},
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


class _BookAppointmentArgs(_ToolArgs):
    date: str = ""
    time: str = ""
    name: str = ""
    email: str = ""
    summary: str = ""


class _ConfirmBookingArgs(_ToolArgs):
    pass


class _RescheduleAppointmentArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _SendNotificationArgs(_ToolArgs):
    summary: str = ""


class _LookupInfoArgs(_ToolArgs):
    query: str = ""


_ARG_SCHEMAS = {
    "check_availability": _CheckAvailabilityArgs,
    "book_appointment": _BookAppointmentArgs,
    "reschedule_appointment": _RescheduleAppointmentArgs,
    "confirm_booking": _ConfirmBookingArgs,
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


def _speak_when(dt, tz: str, lead=None) -> str:
    """'Friday Jul 17 at 11:00 AM EDT' + the caller's local equivalent when their
    timezone differs from the business timezone."""
    local = dt.astimezone(ZoneInfo(tz))
    out = f"{local.strftime('%A %b %d at %I:%M %p').replace(' 0', ' ')} {local.strftime('%Z')}"
    lead_tz = (getattr(lead, "timezone", "") or "") if lead is not None else ""
    if lead_tz and lead_tz != tz:
        try:
            theirs = dt.astimezone(ZoneInfo(lead_tz))
            out += (f" — that's {theirs.strftime('%I:%M %p').lstrip('0')} "
                    f"{theirs.strftime('%A')} in the caller's local time")
        except Exception:
            pass
    return out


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

    def _two_nearest(on_date=None):
        """The 2 closest openings — same day first if a date is given, else the soonest overall."""
        if on_date:
            day = _day_slots(event_type, tz, on_date, tenant=tenant)
            if day:
                return day[:2]
        return scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=2, tenant=tenant)

    def _offer(slots):
        return " or ".join(_speak_when(s, tz, lead) for s in slots)

    # A specific date AND time was requested → check exactly that slot.
    if date and hm:
        requested = f"{date}T{hm}:00"
        if scheduling.is_free(event_type, requested, tz, tenant=tenant):
            aware = datetime.fromisoformat(requested).replace(tzinfo=ZoneInfo(tz))
            when = _speak_when(aware, tz, lead)
            return f"{when} is AVAILABLE. Confirm it in one short sentence, then book it."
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


def _book_appointment(session, date="", time="", name="", email="", summary="", **_):
    is_test = getattr(session, "is_test", False)
    start = _compose_start_iso({"date": date, "time": time})
    lead = get_lead(session)
    if not lead:
        return "I need the customer's phone number before booking."
    if not start:
        return "I need both a date and a time to book."

    first = last = None
    if name:
        first, last = _split_name(name)
    tz, event_type = _tz_event(lead)
    try:
        # Single source of truth (shared with the REST path) — handles persisting the
        # confirmed name/email, the conflict-checked booking, and marking the lead booked.
        # is_test bookings are saved but excluded from real availability.
        appt = booking.book_for_lead(
            lead=lead, start=start, event_type=event_type, tz=tz,
            first_name=first, last_name=last,
            email=(normalize_email(email) if email else None),
            summary=(summary or None), is_test=is_test,
        )
    except scheduling.BookingError as exc:
        return f"That time isn't available ({exc}). Offer another slot."
    except Exception:
        logger.exception("voice booking failed")
        return "The booking didn't go through. Offer to try another time."

    session.appointment_id = appt.id
    from tenants import audit

    audit.log(
        "appointment.book", tenant=getattr(lead, "tenant", None),
        target_type="appointment", target_id=appt.id, lead_id=lead.id,
        is_test=is_test, via="voice_tool",
    )
    when = _speak_when(appt.start_time, tz, lead)
    if is_test:
        return f"BOOKED for {when} (test appointment saved; no real text/email is sent in test mode)."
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
                "instead (use check_availability + book_appointment).")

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
                                    limit=2, tenant=_session_tenant(session))
        if alts:
            offer = " or ".join(_speak_when(s, tz, lead) for s in alts)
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
    when = _speak_when(appt.start_time, tz, lead)
    return (f"RESCHEDULED to {when}. Confirm it in one short sentence — they'll get an "
            f"updated text and email.")


def _confirm_booking(session, **_):
    lead = get_lead(session)
    appt = lead.appointments.order_by("-created_at").first() if lead else None
    if not appt:
        return "No appointment to confirm yet."
    if getattr(session, "is_test", False):
        # Real appointment exists, but never message a real person during a test.
        return "The appointment is saved. (Test mode — no text/email was actually sent.)"
    from crm.tasks import notify_booking

    notify_booking(appt, kind="confirmation")
    return "Confirmation sent by text and email."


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
    "book_appointment": _book_appointment,
    "reschedule_appointment": _reschedule_appointment,
    "confirm_booking": _confirm_booking,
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
