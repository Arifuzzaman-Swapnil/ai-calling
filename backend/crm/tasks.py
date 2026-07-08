"""
Async tasks: outbound retry sequence + appointment reminders (spec §3.1, §10).

When CELERY_ENABLED=False these run eagerly (synchronously), so the scaffold works
with no Redis/worker. In prod, run a Celery worker + beat and schedule reminders
relative to appointment start times.
"""
import logging

from celery import shared_task

from crm.models import Appointment, Lead, Message
from crm.services.twilio_sms import send_sms
from crm.utils.consent import can_email, can_sms
from templates_sms.messages import render

logger = logging.getLogger(__name__)


@shared_task
def send_sms_task(lead_id: int, kind: str, ctx: dict, appointment_id: int | None = None):
    """Consent-gated, quota-gated SMS send used by all messaging flows."""
    lead = Lead.objects.filter(id=lead_id).first()
    if not lead:
        return
    allowed, reason = can_sms(lead)
    if not allowed:
        logger.info("SMS skipped for lead %s: %s", lead_id, reason)
        return
    from tenants import usage

    tenant = getattr(lead, "tenant", None)
    ok, quota_reason = usage.within_sms_quota(tenant)
    if not ok:
        logger.info("SMS blocked for lead %s (tenant %s): %s", lead_id,
                    getattr(tenant, "slug", None), quota_reason)
        return
    appointment = Appointment.objects.filter(id=appointment_id).first() if appointment_id else None
    body = render(kind, ctx)
    send_sms(lead, kind=kind, body=body, appointment=appointment)
    usage.record(tenant, "sms", 1)


@shared_task
def send_email_task(lead_id: int, kind: str, ctx: dict, appointment_id: int | None = None):
    """Consent-gated email send (confirmation / reminder / reschedule)."""
    from crm.emails import render as render_email
    from crm.services.email_send import send_email

    lead = Lead.objects.filter(id=lead_id).first()
    if not lead:
        return
    allowed, reason = can_email(lead)
    if not allowed:
        logger.info("Email skipped for lead %s: %s", lead_id, reason)
        return
    appointment = Appointment.objects.filter(id=appointment_id).first() if appointment_id else None
    subject, body = render_email(kind, ctx)
    send_email(lead, kind=kind, subject=subject, body=body, appointment=appointment)
    from tenants import usage

    usage.record(getattr(lead, "tenant", None), "email", 1)


def notify_booking(appointment, *, kind="confirmation", email_kind=None):
    """
    Fire the SMS + email for a booking event (confirmation / reschedule / cancel).
    Central helper so every booking path sends both channels consistently.

    Also the single hook for Google Calendar two-way sync: if the tenant's Google account
    is connected, the booking is pushed as a Calendar event with a **Google Meet link**
    (create on first confirmation, patch on reschedule), and the link is included in the
    messages so both the lead and the user can join.
    """
    lead = appointment.lead

    # ── Google Calendar push + Meet link (best-effort, never blocks messaging) ──
    if not getattr(appointment, "is_test", False):
        try:
            from crm.services import google_calendar

            account = google_calendar.account_for_tenant(appointment.tenant)
            if account is not None:
                if appointment.google_event_id and email_kind == "reschedule_confirm":
                    google_calendar.patch_event_time(account, appointment)
                elif not appointment.google_event_id:
                    google_calendar.create_meet_event(account, appointment)
        except Exception:
            logger.exception("Google Calendar push failed for appointment %s", appointment.id)

    # Format the time in the APPOINTMENT's timezone (not server UTC).
    when = ""
    if appointment.start_time:
        try:
            from zoneinfo import ZoneInfo

            local = appointment.start_time.astimezone(ZoneInfo(appointment.timezone or "America/New_York"))
        except Exception:
            local = appointment.start_time
        when = local.strftime("%A %b %d, %I:%M %p").replace(" 0", " ")

    ctx = {
        "first_name": lead.first_name,
        "event_type": appointment.get_event_type_display(),
        "when": when,
        "manage_url": appointment.manage_url,
        "reschedule_url": appointment.manage_url,
        "meet_link": appointment.meet_link or "",
    }
    # SMS uses Message.Kind values; email may use the same or a special key.
    sms_kind = kind if kind in dict(Message.Kind.choices) else Message.Kind.CONFIRMATION
    send_sms_task(lead.id, sms_kind, ctx, appointment.id)
    send_email_task(lead.id, email_kind or kind, ctx, appointment.id)


@shared_task
def sync_sheets_task():
    """Periodic Google Sheet import (wire to Celery beat for live sync)."""
    from crm.services.sheets_sync import sync_all

    return sync_all()


# No-answer retry backoff (spec §3.1): attempt 2 → +12m, attempt 3 → +24h.
_RETRY_BACKOFF_SECONDS = {2: 12 * 60, 3: 24 * 60 * 60}


def schedule_retry(lead_id: int, attempt: int):
    """Enqueue the next no-answer retry with an escalating delay. With CELERY_ENABLED=False
    the task runs eagerly (the countdown is ignored in dev); in prod it honors the delay."""
    countdown = _RETRY_BACKOFF_SECONDS.get(attempt, 12 * 60)
    retry_call_task.apply_async(args=[lead_id, attempt], countdown=countdown)


@shared_task
def retry_call_task(lead_id: int, attempt: int):
    """
    Outbound retry sequence (spec §3.1): immediate → +12m → +24h → SMS/email.
    Enqueue the next step from the post-call handler on a no-answer disposition.
    """
    from crm.services.retell import trigger_outbound_call

    lead = Lead.objects.filter(id=lead_id).first()
    if not lead or lead.is_dnc:
        return
    if attempt > 3:
        # Exhausted voice attempts → switch to SMS follow-up.
        send_sms_task(lead_id, Message.Kind.NO_ANSWER, {"first_name": lead.first_name})
        return
    trigger_outbound_call(lead, call_type="follow-up")
