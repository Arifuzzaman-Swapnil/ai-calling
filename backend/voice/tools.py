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
            "name": "resolve_datetime",
            "description": "Turn a spoken date/time phrase ('day after tomorrow at 2', 'next Monday "
                           "morning') into a concrete date + time. Call this BEFORE check_availability "
                           "whenever the caller uses a relative phrase instead of an exact date.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string", "description": "The caller's date/time phrase."}},
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_caller_timezone",
            "description": "Record the caller's timezone once they tell you it. Only needed when the "
                           "caller is NOT in the business's timezone. Pass their zone or city, e.g. "
                           "'Pacific', 'London', 'Chicago'. Call this before booking an out-of-zone caller.",
            "parameters": {
                "type": "object",
                "properties": {"timezone_or_city": {"type": "string", "description": "The caller's timezone or city."}},
                "required": ["timezone_or_city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "note_scheduling_constraint",
            "description": "Remember a caller's scheduling preference so every time you offer fits it. "
                           "Use when they rule a day out ('not Mondays'), restrict to a period of day "
                           "('mornings only'), set an earliest date, or LIFT a prior exclusion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "exclude_weekday": {"type": "string", "description": "A weekday to rule out, e.g. 'Monday'."},
                    "allow_weekday": {"type": "string", "description": "A previously-excluded weekday to allow again."},
                    "earliest_date": {"type": "string", "description": "Don't offer before this date (YYYY-MM-DD)."},
                    "time_of_day": {"type": "string", "description": "'morning', 'afternoon', 'evening', or 'any'."},
                },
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
            from crm.utils.validate import infer_timezone
            lead = Lead.objects.create(
                tenant=tenant, phone=e164,
                lead_source="test" if getattr(session, "is_test", False) else "manual",
                voice_consent=True,
                # Best-effort caller tz from the area code, like the web-intake path — otherwise an
                # inbound lead's tz is blank and silently treated as Eastern (worst for out-of-zone callers).
                timezone=infer_timezone(e164) or "",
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

def _business_tz(tenant) -> str:
    """The office/operating timezone — authoritative for working hours AND for what every offered
    slot MEANS. All times we offer and book are in THIS zone. (Interpreting the chosen time in the
    lead's area-code-inferred tz previously caused an offered-in-Eastern / booked-in-caller-tz
    wrong-instant bug when the two zones differed.)"""
    from django.conf import settings

    from voice import tenancy
    cfg = tenancy.config_for(tenant)
    return (cfg.timezone if cfg and getattr(cfg, "timezone", "") else settings.TIME_ZONE) or "America/New_York"


def _tz_event(lead):
    # BUSINESS tz (not the lead's) — the same zone get_slots used to OFFER the slot, so what we
    # book is the exact instant we offered. The caller's own tz is captured separately (confirmed_tz).
    return _business_tz(getattr(lead, "tenant", None)), _event_type_for_lead(lead)


_TZ_LABELS = {
    "America/New_York": "Eastern", "America/Chicago": "Central", "America/Denver": "Mountain",
    "America/Los_Angeles": "Pacific", "America/Phoenix": "Arizona",
    "America/Anchorage": "Alaska", "Pacific/Honolulu": "Hawaii",
}
# Spoken zone/city → IANA name, so the agent can confirm "what timezone are you in?" naturally.
_TZ_ALIASES = {
    "eastern": "America/New_York", "et": "America/New_York", "est": "America/New_York",
    "edt": "America/New_York", "new york": "America/New_York", "nyc": "America/New_York",
    "central": "America/Chicago", "ct": "America/Chicago", "cst": "America/Chicago",
    "chicago": "America/Chicago", "texas": "America/Chicago", "dallas": "America/Chicago",
    "mountain": "America/Denver", "mt": "America/Denver", "denver": "America/Denver",
    "pacific": "America/Los_Angeles", "pt": "America/Los_Angeles", "pst": "America/Los_Angeles",
    "california": "America/Los_Angeles", "los angeles": "America/Los_Angeles", "la": "America/Los_Angeles",
    "seattle": "America/Los_Angeles", "arizona": "America/Phoenix", "phoenix": "America/Phoenix",
    "alaska": "America/Anchorage", "hawaii": "Pacific/Honolulu",
}


def _tz_label(tz: str) -> str:
    return _TZ_LABELS.get(tz, (tz or "").split("/")[-1].replace("_", " ") or "local")


def _to_iana(spoken: str) -> str:
    """Map a caller's spoken zone/city to an IANA name; '' if unrecognized."""
    s = (spoken or "").strip().lower()
    if s in _TZ_ALIASES:
        return _TZ_ALIASES[s]
    try:
        from zoneinfo import ZoneInfo as _ZI
        _ZI(spoken)               # already a valid IANA name?
        return spoken
    except Exception:
        return ""


def _caller_local(dt, session) -> str:
    """A ' (…their-local-time…)' suffix when the caller's tz is confirmed, else ''."""
    ctz = getattr(session, "confirmed_tz", "")
    if not ctz:
        return ""
    try:
        local = dt.astimezone(ZoneInfo(ctz)).strftime("%I:%M %p").lstrip("0")
        return f" ({local} {_tz_label(ctz)} your time)"
    except Exception:
        return ""


_PERIOD_WINDOWS = {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 23)}


def _session_constraints(session):
    """(exclude_weekdays set | None, time_window tuple | None) from the caller's stated preferences."""
    ex = [int(d) for d in (getattr(session, "excluded_weekdays", []) or []) if isinstance(d, int) or str(d).isdigit()]
    tw = _PERIOD_WINDOWS.get((getattr(session, "time_of_day", "") or "").lower())
    return (set(ex) if ex else None), tw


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

    ex_wd, tw = _session_constraints(session)

    def _two_nearest(on_date=None):
        """The 2 closest openings — same day first if a date is given, else the soonest overall,
        honoring the caller's stated constraints (excluded weekdays / time of day). Falls back to
        UNCONSTRAINED if the constraints leave nothing, so we never say 'nothing available' wrongly."""
        if on_date:
            day = _day_slots(event_type, tz, on_date, tenant=tenant)
            if day:
                return day[:2]
        slots = scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=2,
                                     tenant=tenant, exclude_weekdays=ex_wd, time_window=tw)
        if not slots and (ex_wd or tw):
            slots = scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=2, tenant=tenant)
        return slots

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
    lead = get_lead(session)
    if not lead:
        return "I need the customer's phone number before booking."
    # Timezone gate — ONLY when the caller is demonstrably in a different zone than the business
    # (area-code tz differs). Local callers (blank/same-zone) never hit it, so booking completion is
    # never reduced for the common case. Test sessions bypass.
    biz_tz = _business_tz(getattr(lead, "tenant", None))
    caller_tz = (getattr(lead, "timezone", "") or "").strip()
    out_of_zone = bool(caller_tz) and caller_tz != biz_tz
    if not is_test and out_of_zone and not getattr(session, "tz_confirmed", False):
        return (f"Do NOT book yet — the caller's number suggests {_tz_label(caller_tz)} time but the "
                f"calendar runs on {_tz_label(biz_tz)} time. Say the time in {_tz_label(biz_tz)} time, "
                f"ask which timezone they're in, then call set_caller_timezone. Only book after that.")
    start = _compose_start_iso({"date": date, "time": time})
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
    when = appt.start_time.astimezone(ZoneInfo(tz)).strftime("%A %b %d at %I:%M %p") + f" {_tz_label(tz)}"
    if is_test:
        return f"RESERVED for {when} (test appointment saved; no real text/email is sent in test mode)."
    # RESERVED, not "booked/confirmed": the Google Calendar invite + Meet link are created off-call
    # (a moment later), so the agent must not claim the invite/Meet already exists.
    return (f"RESERVED for {when}{_caller_local(appt.start_time, session)}. Tell them they're all set "
            f"and a calendar invite plus a text and email confirmation are on the way. Do NOT say the "
            f"Google invite or Meet link exists yet.")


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

    tz = appt.timezone or _business_tz(getattr(lead, "tenant", None))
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


def _set_caller_timezone(session, timezone_or_city="", **_):
    """Record the caller's timezone (satisfies the booking gate for out-of-zone callers)."""
    iana = _to_iana(timezone_or_city)
    if not iana:
        return (f"I didn't recognize '{timezone_or_city}'. Ask for a US timezone or major city "
                f"(Eastern, Central, Mountain, Pacific, Arizona, Alaska, or Hawaii).")
    session.confirmed_tz = iana
    session.tz_confirmed = True
    from voice import state as _state
    _state.save(session)
    # Persist onto the lead so the OFF-CALL messaging layer (confirmation SMS/email + reminders)
    # can show the caller's local time next to the business time — otherwise the confirmation we
    # just did on the call is undone by a business-tz-only message.
    lead = get_lead(session)
    if lead and getattr(lead, "timezone", "") != iana:
        try:
            lead.timezone = iana
            lead.save(update_fields=["timezone", "updated_at"])
        except Exception:
            pass
    biz = _business_tz(_session_tenant(session))
    return (f"Timezone confirmed: {_tz_label(iana)}. Read the time back in BOTH {_tz_label(biz)} "
            f"(the calendar's zone) and their {_tz_label(iana)} time, then book.")


_WEEKDAY_NUM = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
                "friday": 4, "saturday": 5, "sunday": 6}


def _note_scheduling_constraint(session, exclude_weekday="", allow_weekday="",
                                earliest_date="", time_of_day="", **_):
    """Persist a caller's scheduling preference so every offered slot fits it (and lift it on change)."""
    changed = []
    ex = list(getattr(session, "excluded_weekdays", []) or [])
    wd = _WEEKDAY_NUM.get((exclude_weekday or "").strip().lower())
    if wd is not None and wd not in ex:
        ex.append(wd)
        changed.append(f"no {exclude_weekday.strip().title()}s")
    aw = _WEEKDAY_NUM.get((allow_weekday or "").strip().lower())
    if aw is not None and aw in ex:
        ex = [d for d in ex if d != aw]
        changed.append(f"{allow_weekday.strip().title()} is okay again")
    session.excluded_weekdays = ex
    if earliest_date.strip():
        session.earliest_date = earliest_date.strip()
        changed.append(f"not before {earliest_date.strip()}")
    tod = (time_of_day or "").strip().lower()
    if tod in _PERIOD_WINDOWS:
        session.time_of_day = tod
        changed.append(f"{tod} only")
    elif tod in ("any", "anytime", "none"):
        session.time_of_day = ""
        changed.append("any time of day")
    if not changed:
        return "No new constraint understood — ask them to clarify their scheduling preference."
    from voice import state as _state
    _state.save(session)
    return "Noted: " + ", ".join(changed) + ". From now on I'll only offer times that fit."


def _resolve_datetime(session, expression="", **_):
    """Turn a spoken date/time phrase into a concrete date (+ time) in the business zone, resolved
    in code rather than by the model's arithmetic. Call before check_availability for any relative
    phrase ('day after tomorrow', 'next Monday morning')."""
    from datetime import datetime as _dt

    from crm.services import datetime_resolver
    tz = _business_tz(_session_tenant(session))
    r = datetime_resolver.resolve_datetime(expression, tz=tz)
    if not r["date"]:
        return r["note"]
    out = f"'{expression}' is {r['weekday']} {r['date']}"
    if r["time_basis"] == "explicit":
        t12 = _dt.strptime(r["time"], "%H:%M").strftime("%I:%M %p").lstrip("0")
        out += f" at {t12} {_tz_label(tz)} time. Now check_availability for that date + time."
    elif r["time_basis"] == "ambiguous":
        out += ". The time isn't clear — ASK whether they mean AM or PM before checking."
    else:
        out += ". No specific time yet — ASK what time works, then check_availability."
    return out


def maybe_honor_dnc(session, text) -> bool:
    """Code-level do-not-call safety net. If the caller clearly asks not to be contacted, suppress
    the lead immediately (is_dnc + revoked consent + a Consent audit row via revoke_all) so
    compliance NEVER depends on the model remembering to call a tool. Idempotent; returns whether a
    request was detected. Note: `send_notification` only stashes a recap — it does NOT suppress —
    and the voice agent has no mark-dnc tool, so this is the real enforcement point."""
    from crm.utils.consent import looks_like_dnc, revoke_all

    if not looks_like_dnc(text):
        return False
    lead = get_lead(session)
    if lead is None:
        return True
    if not lead.is_dnc:
        try:
            revoke_all(lead, source="voice-dnc",
                       note=f"Caller asked not to be contacted: {str(text).strip()[:160]!r}")
        except Exception:
            logger.exception("DNC suppression failed for lead %s", getattr(lead, "id", "?"))
            return True
    note = "Caller requested DO NOT CALL — lead suppressed and removed from outreach."
    session.summary = (f"{getattr(session, 'summary', '')} {note}").strip()[:5000]
    return True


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
    "resolve_datetime": _resolve_datetime,
    "check_availability": _check_availability,
    "book_appointment": _book_appointment,
    "reschedule_appointment": _reschedule_appointment,
    "confirm_booking": _confirm_booking,
    "set_caller_timezone": _set_caller_timezone,
    "note_scheduling_constraint": _note_scheduling_constraint,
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
