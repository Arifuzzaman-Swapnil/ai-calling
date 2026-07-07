"""
Twilio SMS integration (spec §8, §10).

`send_sms` is the low-level sender; it records a Message row regardless of outcome.
Consent is checked by the caller via crm.utils.consent.can_sms before calling here.
"""
import logging

from django.conf import settings

from crm.models import Message

logger = logging.getLogger(__name__)


def _client():
    from twilio.rest import Client  # lazy import

    sid = settings.TWILIO["ACCOUNT_SID"]
    token = settings.TWILIO["AUTH_TOKEN"]
    if not (sid and token):
        raise RuntimeError("Twilio credentials are not configured")
    return Client(sid, token)


def send_sms(lead, *, kind: str, body: str, appointment=None) -> Message:
    """Send an SMS to a lead and log it. Returns the Message row."""
    msg = Message.objects.create(
        tenant=getattr(lead, "tenant", None),
        lead=lead,
        appointment=appointment,
        channel=Message.Channel.SMS,
        kind=kind,
        destination=lead.phone,
        body=body,
        status="queued",
    )
    try:
        sent = _client().messages.create(
            to=lead.phone,
            from_=settings.TWILIO["FROM_NUMBER"],
            body=body,
        )
        msg.provider_sid = getattr(sent, "sid", "") or ""
        msg.status = "sent"
    except Exception as exc:
        logger.exception("Twilio send failed for lead %s", lead.id)
        msg.status = "failed"
        msg.body = f"{body}\n\n[error: {exc}]"
    msg.save(update_fields=["provider_sid", "status", "body"])
    return msg
