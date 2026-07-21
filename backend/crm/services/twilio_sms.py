"""
SMS sending (spec §8, §10) — Twilio when configured, else **Telnyx** (same account/number
as voice, via POST /v2/messages).

`send_sms` is the low-level sender; it records a Message row regardless of outcome.
Consent is checked by the caller via crm.utils.consent.can_sms before calling here.

Note: sending SMS from a Telnyx number requires a **Messaging Profile** assigned to that
number in the Telnyx portal — without it the API call fails and the Message row is
recorded as "failed" (calls are unaffected).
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


def _twilio_configured() -> bool:
    t = settings.TWILIO
    return bool(t.get("ACCOUNT_SID") and t.get("AUTH_TOKEN") and t.get("FROM_NUMBER"))


def _telnyx_configured() -> bool:
    t = getattr(settings, "TELNYX", {})
    return bool(t.get("API_KEY") and t.get("FROM_NUMBER"))


def _send_via_telnyx(to: str, body: str) -> str:
    """Send an SMS through the Telnyx Messages API. Returns the provider message id."""
    import requests

    t = settings.TELNYX
    resp = requests.post(
        "https://api.telnyx.com/v2/messages",
        headers={"Authorization": f"Bearer {t['API_KEY']}", "Content-Type": "application/json"},
        json={"from": t["FROM_NUMBER"], "to": to, "text": body},
        timeout=15,
    )
    resp.raise_for_status()
    return ((resp.json() or {}).get("data", {}) or {}).get("id", "")


def send_sms(lead, *, kind: str, body: str, appointment=None) -> Message:
    """Send an SMS to a lead and log it. Twilio first, Telnyx fallback. Returns the row."""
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
        if _twilio_configured():
            # status_callback (Part P1.12): Twilio reports delivered/undelivered back to
            # /api/webhooks/sms-status/twilio, keyed by the MessageSid we store below.
            callback_kwargs = {}
            base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
            if base.startswith("https://"):
                callback_kwargs["status_callback"] = f"{base}/api/webhooks/sms-status/twilio"
            sent = _client().messages.create(
                to=lead.phone,
                from_=settings.TWILIO["FROM_NUMBER"],
                body=body,
                **callback_kwargs,
            )
            msg.provider_sid = getattr(sent, "sid", "") or ""
        elif _telnyx_configured():
            msg.provider_sid = _send_via_telnyx(lead.phone, body)
        else:
            raise RuntimeError("No SMS provider configured (Twilio or Telnyx)")
        msg.status = "sent"
    except Exception:
        # Redacted (Phase 2, 2F): the dashboard timeline shows a safe marker + correlation id;
        # the raw provider error stays in server logs.
        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        logger.exception("SMS send failed for lead %s (correlation_id=%s)", lead.id, cid)
        msg.status = "failed"
        msg.body = f"{body}\n\n[send failed — ref {cid[:12]}]"
    msg.save(update_fields=["provider_sid", "status", "body"])
    return msg
