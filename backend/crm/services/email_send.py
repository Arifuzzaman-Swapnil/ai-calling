"""
Email sending (spec §10). Mirrors twilio_sms.send_sms: always records a Message row,
sends via Django's configured EMAIL_BACKEND (console in dev, SMTP in prod).
Consent (email_consent) is checked by the caller / task before calling here.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMessage

from crm.models import Message

logger = logging.getLogger(__name__)


def send_email(lead, *, kind: str, subject: str, body: str, appointment=None) -> Message:
    """Send an email to a lead and log it as a Message(channel=email). Returns the row."""
    msg = Message.objects.create(
        tenant=getattr(lead, "tenant", None),
        lead=lead,
        appointment=appointment,
        channel=Message.Channel.EMAIL,
        kind=kind if kind in dict(Message.Kind.choices) else Message.Kind.CONFIRMATION,
        destination=lead.email,
        body=body,
        status="queued",
    )
    if not lead.email:
        msg.status = "failed"
        msg.body = f"{body}\n\n[no email on file]"
        msg.save(update_fields=["status", "body"])
        return msg
    try:
        EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[lead.email],
        ).send(fail_silently=False)
        msg.status = "sent"
    except Exception:
        # Redacted (Phase 2, 2F): safe marker + correlation id in the stored body; the raw
        # SMTP/provider error stays in server logs.
        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        logger.exception("Email send failed for lead %s (correlation_id=%s)", lead.id, cid)
        msg.status = "failed"
        msg.body = f"{body}\n\n[send failed — ref {cid[:12]}]"
    msg.save(update_fields=["status", "body"])
    return msg
