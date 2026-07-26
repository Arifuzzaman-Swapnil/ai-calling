"""
Single source of truth for "book a slot for a lead".

Both the live-voice path (voice/tools._finalize_appointment) and the REST function path
(api/views.fn_book_appointment) call `book_for_lead` so the persist-contact → create →
mark-booked sequence can never diverge again (the earlier divergence is what let test
bookings block real slots). Callers compute `start`/`event_type`/`tz` themselves and own
their response formatting; this owns the database writes.

hold_appointment_slot / finalize_appointment (Part P1.3) are the confirmation gate: no
Appointment is ever created without a hold being finalized first, and finalize only
succeeds after the caller has heard and confirmed a full read-back — see voice/tools.py's
_hold_appointment_slot / _finalize_appointment for the live-call side of this.
"""
import logging
from datetime import timedelta

from django.utils import timezone as djtz

from crm.models import Disposition, SlotHold, SlotHoldStatus
from crm.services import scheduling

logger = logging.getLogger(__name__)

HOLD_TTL_MINUTES = 10


def book_for_lead(*, lead, start, event_type: str, tz: str, first_name: str | None = None,
                  last_name: str | None = None, email: str | None = None,
                  summary: str | None = None, is_test: bool = False, call_log=None):
    """Persist any confirmed contact details, book the slot, mark the lead booked.

    Raises scheduling.BookingError if the slot is taken / invalid. `is_test` bookings are
    saved (so the test flow feels real) but never block real availability.

    `call_log` is optional and links the booking back to the call it came from (P4-18); every
    caller that has one should pass it, but a missing one only costs the source-call link.
    """
    fields: list[str] = []
    if first_name is not None:
        lead.first_name = first_name
        fields.append("first_name")
    if last_name is not None:
        lead.last_name = last_name
        fields.append("last_name")
    if email:
        lead.email = email
        fields.append("email")
    if fields:
        fields.append("updated_at")
        lead.save(update_fields=fields)

    # `summary` is the agent's recap of THIS booking. It used to be written over
    # `lead.message` — the lead's original enquiry — which destroyed the one piece of
    # context every later call and every rep briefing depends on (roadmap P4-03; audit
    # cross-cutting defect 2). The recap belongs to the appointment, not to the lead's
    # intake record, so it now lives only on Appointment.notes below.
    notes = ("[test] " if is_test else "") + (summary or lead.message or "")
    appt = scheduling.create_booking(
        lead=lead, start=start, event_type=event_type, tz=tz, notes=notes, is_test=is_test,
    )

    lead.status = "booked"
    lead.disposition = Disposition.BOOKED
    lead.save(update_fields=["status", "disposition", "updated_at"])

    # Phase 4 (P4-18/P4-19): attach the call's collected intelligence to the booking and
    # build the rep's brief. Best-effort and after the booking is committed — a briefing
    # problem must never cost a confirmed appointment.
    _attach_intelligence(appt, lead, call_log=call_log, is_test=is_test)
    return appt


def _attach_intelligence(appt, lead, *, call_log=None, is_test: bool = False) -> None:
    """Enrich the appointment and generate its preparation brief. Never raises.

    Skipped for test bookings: a sandbox "Test your agent" run should not produce a briefing
    that looks like a real meeting on someone's list.
    """
    if is_test:
        return
    try:
        from intelligence.services import briefs

        briefs.enrich_appointment(appt, call_log=call_log)
        brief = briefs.build_brief(appt)
        # P4-18 propagation. Order matters only in that both need the brief, and neither may
        # affect the booking — each swallows its own failures.
        briefs.notify_rep(appt, brief)
        briefs.fire_booked_webhook(appt, brief)
    except Exception:
        logger.exception("appointment intelligence failed for appointment %s", appt.pk)


def check_required_questions(lead, *, override: bool = False) -> tuple[bool, list[dict], str]:
    """Apply the tenant's required-question policy (P4-20).

    Returns (may_book, missing, policy). Only REQUIRE_ANSWERS can actually block, and even
    then an authorised override passes — the roadmap is explicit that a caller must never be
    trapped, and refusing to book someone who is ready to book because of a field nobody can
    fill in on the phone is the worst outcome available.

    Fails OPEN on any error: a bug in question configuration must not stop bookings.
    """
    default = (True, [], "allow_missing")
    try:
        from tenants.models import TenantConfig

        tenant = getattr(lead, "tenant", None)
        if tenant is None:
            return default
        config = TenantConfig.objects.filter(tenant=tenant).first()
        if config is None:
            return default
        policy = config.required_question_policy
        if policy == TenantConfig.RequiredQuestionPolicy.ALLOW_MISSING:
            return default

        from intelligence.services.briefs import missing_required

        missing = missing_required(lead)
        if not missing:
            return (True, [], policy)
        if policy != TenantConfig.RequiredQuestionPolicy.REQUIRE_ANSWERS:
            # book_and_notify / schedule_followup / assign_to_human all BOOK — they differ
            # only in what happens afterwards, which the brief and the rep notification carry.
            return (True, missing, policy)
        if override and config.allow_required_override:
            return (True, missing, policy)
        return (False, missing, policy)
    except Exception:
        logger.exception("required-question policy check failed for lead %s",
                         getattr(lead, "pk", "?"))
        return default


def hold_appointment_slot(*, lead, start, event_type: str, tz: str) -> SlotHold:
    """Soft-hold a slot: cheap availability pre-check now, but does NOT write the real
    Appointment — that only happens in finalize_appointment, after the caller has heard and
    confirmed the exact read-back. Raises scheduling.BookingError if the slot is unavailable
    or the start time doesn't parse.

    A lead has at most one ACTIVE hold at a time: picking a new time (the caller changing
    their mind mid-call) cancels any earlier hold rather than accumulating them, so a
    caller's own abandoned choice never keeps blocking a slot for someone else.
    """
    start_dt = scheduling._parse_dt(start, tz)
    if start_dt is None:
        raise scheduling.BookingError("invalid start time", code="invalid_start_time")
    tenant = getattr(lead, "tenant", None)
    if not scheduling.is_free(event_type, start_dt, tz, tenant=tenant):
        raise scheduling.BookingError("slot already booked", code="slot_conflict")

    SlotHold.objects.filter(lead=lead, status=SlotHoldStatus.ACTIVE).update(
        status=SlotHoldStatus.CANCELLED)

    from zoneinfo import ZoneInfo

    return SlotHold.objects.create(
        tenant=tenant, lead=lead, event_type=event_type,
        start_time=start_dt.astimezone(ZoneInfo("UTC")), timezone=tz,
        idempotency_key=f"hold:{lead.id}:{start_dt.isoformat()}:{djtz.now().timestamp()}",
        expires_at=djtz.now() + timedelta(minutes=HOLD_TTL_MINUTES),
        status=SlotHoldStatus.ACTIVE,
    )


def finalize_appointment(hold: SlotHold, *, first_name: str | None = None,
                         last_name: str | None = None, email: str | None = None,
                         summary: str | None = None, is_test: bool = False, call_log=None):
    """Convert an active, unexpired hold into a real Appointment. Delegates to
    book_for_lead, which runs create_booking's transactional row-lock + re-check — that is
    the actual double-book guard; the hold itself only prevented an unconfirmed request from
    ever reaching this point. Raises scheduling.BookingError if the hold expired, was already
    used, or the slot was lost to a competing finalize in the meantime.
    """
    if hold.status == SlotHoldStatus.FINALIZED:
        raise scheduling.BookingError("this slot was already booked", code="hold_already_used")
    if hold.status != SlotHoldStatus.ACTIVE:
        raise scheduling.BookingError("this hold is no longer active — pick a time again",
                                      code="hold_inactive")
    if hold.expires_at < djtz.now():
        hold.status = SlotHoldStatus.EXPIRED
        hold.save(update_fields=["status"])
        raise scheduling.BookingError("that hold expired — please pick a time again",
                                      code="hold_expired")

    appt = book_for_lead(
        lead=hold.lead, start=hold.start_time, event_type=hold.event_type, tz=hold.timezone,
        first_name=first_name, last_name=last_name, email=email, summary=summary,
        is_test=is_test, call_log=call_log,
    )
    hold.status = SlotHoldStatus.FINALIZED
    hold.appointment = appt
    hold.save(update_fields=["status", "appointment"])
    return appt
