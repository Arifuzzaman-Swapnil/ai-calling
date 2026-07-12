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
            "description": "Look up approved facts about the business, services, service area, contact "
                           "info, or standard answers. Use this if the user asks a question not covered by your prompt.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "The customer's question."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transfer_to_agent",
            "description": "Transfer the call to a live human agent. Use this if the caller is frustrated, explicitly asks to speak to a human, or needs complex real-estate advice outside your scope.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


# ─────────────────────────── lead resolution ───────────────────────────

def _session_tenant(session):
    from voice import tenancy

    return tenancy.resolve_tenant(getattr(session, "tenant_id", None))


def get_lead(session) -> Lead | None:
    """Resolve the session's lead by id, else by phone (create if needed), tenant-scoped.

    A binned (soft-deleted) lead reached on a live call is auto-restored: an actual conversation
    belongs on a visible record, not a hidden one that would silently keep receiving calls."""
    tenant = _session_tenant(session)
    lead = None
    if session.lead_id:
        lead = Lead.objects.filter(id=session.lead_id).first()
    if lead is None:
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
    if getattr(lead, "is_deleted", False):
        lead.restore()
        try:
            from tenants import audit
            audit.log("lead.restored", tenant=lead.tenant, target_type="lead",
                      target_id=lead.id, reason="auto: reached on a live call")
        except Exception:
            pass
    session.lead_id = lead.id
    return lead


# ─────────────────────────── handlers ───────────────────────────

def _tz_event(lead):
    return (lead.timezone or "America/New_York"), _event_type_for_lead(lead)


def _check_availability(session, date="", time="", **_):
    """Ask-first, then 2-alternatives scheduling. We never dump a long list of slots:
    - a specific date+time → check exactly that; if taken, offer only the 2 nearest;
    - no time yet → tell the agent to ASK the caller's preferred day+time (2 as fallback)."""
    lead = get_lead(session)
    tenant = _session_tenant(session)
    tz, event_type = _tz_event(lead) if lead else ("America/New_York", _event_type_for_lead(None))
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
        return " or ".join(f"{s.strftime('%A %b %d')} at {_fmt_time(s)}" for s in slots)

    # A specific date AND time was requested → check exactly that slot.
    if date and hm:
        requested = f"{date}T{hm}:00"
        if scheduling.is_free(event_type, requested, tz, tenant=tenant):
            when = datetime.fromisoformat(requested).strftime("%A %b %d at %I:%M %p")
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
    when = appt.start_time.astimezone(ZoneInfo(tz)).strftime("%A %b %d at %I:%M %p")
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

    tz = appt.timezone or (lead.timezone or "America/New_York")
    try:
        scheduling.reschedule_booking(appt, start, tz)
    except scheduling.BookingError:
        # Offer only the two closest alternatives (same policy as check_availability).
        now = djtz.now()
        alts = scheduling.get_slots(appt.event_type, tz, now, now + timedelta(days=10),
                                    limit=2, tenant=_session_tenant(session))
        if alts:
            offer = " or ".join(f"{s.strftime('%A %b %d')} at {_fmt_time(s)}" for s in alts)
            return (f"That new time isn't available. Apologize briefly and offer ONLY these two: "
                    f"{offer}.")
        return "That time isn't available and nothing is open soon. Offer a team follow-up."

    session.appointment_id = appt.id
    if not getattr(session, "is_test", False):
        from crm.tasks import notify_booking

        notify_booking(appt, kind="confirmation", email_kind="reschedule_confirm")
    when = appt.start_time.astimezone(ZoneInfo(tz)).strftime("%A %b %d at %I:%M %p")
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
        return ("No approved info found. Say you'll have the team confirm the details; "
                "do NOT invent facts.")
    return ("Answer ONLY from the approved info below; do not add anything. If it doesn't cover the "
            "question, offer to have the team confirm.\n\n" + ctx)


def _transfer_number_for(session):
    tenant = _session_tenant(session)
    number = getattr(tenant.config, "transfer_number", "") if tenant and hasattr(tenant, "config") else ""
    return tenant, number


def _transfer_to_agent(session, **_):
    """ARM a live-agent handoff. We do NOT redirect the call here — that would tear down the
    media stream before the agent speaks. Instead we flag the session; the transport
    (voice.realtime / voice.relay_server) performs the actual carrier redirect AFTER the
    handoff line has been spoken so the caller isn't cut off mid-sentence (perform_transfer)."""
    _, transfer_number = _transfer_number_for(session)
    if not transfer_number:
        return ("There is no live agent available to transfer to right now. Apologize briefly, "
                "offer to have the team call them back, and keep helping if you can.")
    if not getattr(session, "call_sid", None):
        return ("A live transfer isn't possible on this call. Offer to have the team call the "
                "caller back instead.")

    session.pending_transfer = True
    try:
        from voice import state
        state.save(session)
    except Exception:
        logger.exception("failed to persist pending_transfer for %s", getattr(session, "call_sid", "?"))
    # The model should SPEAK a short handoff line now; the redirect fires once it finishes.
    return ("Tell the caller in one short sentence that you're connecting them to a live broker "
            "now and to please hold one moment — then STOP talking. Do not ask anything else.")


def perform_transfer(session) -> bool:
    """Execute the actual carrier redirect for a session armed via transfer_to_agent.
    Called by the transport once the handoff line has been spoken. Sets session.transferred
    (→ Disposition.TRANSFERRED in postcall) on success. Never raises."""
    tenant, transfer_number = _transfer_number_for(session)
    call_sid = getattr(session, "call_sid", None)
    if not (transfer_number and call_sid):
        return False
    provider = getattr(session, "provider", "twilio")
    try:
        if provider == "telnyx":
            from crm.services import telephony_telnyx
            telephony_telnyx.transfer_call(call_sid, transfer_number, tenant=tenant)
        else:
            from crm.services import telephony
            telephony.transfer_call(call_sid, transfer_number, tenant=tenant)
    except Exception:
        logger.exception("perform_transfer failed for call %s", call_sid)
        return False

    session.transferred = True
    session.pending_transfer = False
    try:
        from voice import state
        state.save(session)
    except Exception:
        logger.exception("failed to persist transferred for %s", call_sid)
    return True


_HANDLERS = {
    "check_availability": _check_availability,
    "book_appointment": _book_appointment,
    "reschedule_appointment": _reschedule_appointment,
    "confirm_booking": _confirm_booking,
    "send_notification": _send_notification,
    "lookup_info": _lookup_info,
    "transfer_to_agent": _transfer_to_agent,
}


def run_tool(session, name: str, args: dict) -> str:
    """Dispatch a tool call. Returns a short string the LLM uses to phrase its reply."""
    handler = _HANDLERS.get(name)
    if not handler:
        return f"Unknown tool {name}."
    try:
        return handler(session, **(args or {}))
    except scheduling.BookingError as exc:
        logger.info("tool %s booking error: %s", name, exc)
        return f"That time isn't available ({exc}). Offer another time."
    except (ConnectionError, TimeoutError) as exc:
        logger.warning("tool %s network error: %s", name, exc)
        return "I'm having trouble reaching our system right now — let me try that again in a moment."
    except Exception:
        logger.exception("tool %s failed", name)
        return "Something went wrong with that step; let me try again."
