"""
Authentication helpers for inbound requests from Retell, Twilio, and Telnyx.

- Post-call webhooks (Retell): signed with X-Retell-Signature; verified via SDK.
- Custom-function calls: bearer token, constant-time compare.
- Inbound carrier webhooks (Twilio): signed with X-Twilio-Signature; verified via SDK.
- Call-events webhooks (Telnyx): Ed25519 over "{timestamp}|{body}"; verified via cryptography.
"""
import hmac
import logging
import os

from django.conf import settings

logger = logging.getLogger(__name__)


def verify_retell_webhook(request) -> bool:
    """Verify a Retell post-call webhook signature. Returns True if valid.

    Fail-CLOSED in production (Part P security fix): if no secret/signature is
    configured we reject when DEBUG is off, and only allow through in dev.
    """
    secret = settings.RETELL["WEBHOOK_SECRET"] or settings.RETELL["API_KEY"]
    signature = request.headers.get("X-Retell-Signature", "")
    if not secret or not signature:
        # Fail-OPEN only in dev when no signing secret is configured (consistent with the
        # Twilio/Telnyx verifiers). Once a secret is set, or in production, reject.
        if settings.DEBUG and not settings.RETELL["WEBHOOK_SECRET"]:
            logger.warning("Retell webhook signature not verified (dev, no secret configured)")
            return True
        logger.error("Rejecting Retell webhook: signing secret/signature missing")
        return False
    try:
        from retell import Retell

        return Retell.verify(
            request.body.decode("utf-8"),
            api_key=secret,
            signature=signature,
        )
    except Exception:
        logger.exception("Retell signature verification error")
        return False


def _unverified_twilio_allowed() -> bool:
    """Whether unsigned Twilio webhooks may be accepted (S0-4).

    This used to key off settings.DEBUG, which made the fail-open implicit and far wider than
    intended: it guards THREE views (messages_send, sms_status_webhook_twilio,
    recording_webhook_twilio), and CI runs with DJANGO_DEBUG=True and no auth token — so the
    whole test suite exercised the fail-open path and could never catch a forged callback.
    It is now an explicit opt-in that config.validation refuses in staging/production.
    """
    return bool(getattr(settings, "ALLOW_UNVERIFIED_TWILIO_WEBHOOKS", False))


def verify_twilio_webhook(request) -> bool:
    """Verify an inbound Twilio webhook signature.

    Fail-CLOSED by default. Local development without carrier credentials can opt in to
    accepting unsigned callbacks with ALLOW_UNVERIFIED_TWILIO_WEBHOOKS=True.
    """
    try:
        from twilio.request_validator import RequestValidator
    except ImportError:
        logger.warning("twilio package missing — cannot verify webhook signature")
        return _unverified_twilio_allowed()

    auth_token = getattr(settings, "TWILIO", {}).get("AUTH_TOKEN") or ""
    if not auth_token:
        if _unverified_twilio_allowed():
            return True
        logger.error("Rejecting Twilio webhook: TWILIO_AUTH_TOKEN not set and "
                     "ALLOW_UNVERIFIED_TWILIO_WEBHOOKS is off")
        return False

    validator = RequestValidator(auth_token)
    url = request.build_absolute_uri()
    signature = request.headers.get("X-Twilio-Signature", "")
    params = request.POST.dict() if request.method == "POST" else {}
    try:
        return validator.validate(url, params, signature)
    except Exception:
        logger.exception("Twilio signature validation error")
        return False


# Replay window (Phase 2, 2J): a Telnyx signature covers "{timestamp}|{body}", so enforcing
# timestamp freshness makes a captured webhook unreplayable after the window. Sized generous
# enough for legitimate carrier retries + clock skew (they re-deliver within minutes).
TELNYX_REPLAY_WINDOW_SECONDS = int(os.environ.get("TELNYX_REPLAY_WINDOW_SECONDS", "300"))


def verify_telnyx_signature(signature: str, timestamp: str, body: bytes) -> bool:
    """Pure Ed25519 check over "{timestamp}|{raw_body}" against settings.TELNYX["PUBLIC_KEY"],
    PLUS timestamp freshness (Phase 2, 2J): the signature was always verified but the signed
    timestamp was never checked, so a captured webhook could be replayed indefinitely.

    Framework-agnostic (takes the already-extracted header values + raw body) so it is shared
    by the Django webhook verifier below AND the FastAPI relay's sample-twiml guard, which
    speak to different request objects.
    Fail-OPEN in dev (no key configured); fail-CLOSED in production.
    """
    public_key = getattr(settings, "TELNYX", {}).get("PUBLIC_KEY") or ""
    if not public_key or not signature or not timestamp:
        if settings.DEBUG:
            return True
        logger.error("SECURITY: rejecting Telnyx request — public key/signature missing in production")
        return False
    # Replay guard: reject a signature older than the tolerance window even if it verifies, so a
    # captured webhook (hangup / recording-saved / SMS-status) can't be replayed indefinitely.
    try:
        import time as _time

        age = abs(_time.time() - int(timestamp))
        max_age = getattr(settings, "TELNYX", {}).get("WEBHOOK_TOLERANCE_SEC", 300)
        if age > max_age:
            logger.error("Rejecting Telnyx webhook: timestamp too old (%.0fs > %ss)", age, max_age)
            return False
    except (ValueError, TypeError):
        logger.error("Rejecting Telnyx webhook: unparseable timestamp %r", timestamp)
        return False
    try:
        import base64
        import time

        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        try:
            age = abs(time.time() - float(timestamp))
        except (TypeError, ValueError):
            logger.error("SECURITY: rejecting Telnyx request — malformed timestamp %r",
                         str(timestamp)[:32])
            return False
        if age > TELNYX_REPLAY_WINDOW_SECONDS:
            logger.error("SECURITY: rejecting Telnyx request — stale timestamp (%.0fs old, "
                         "replay window %ss)", age, TELNYX_REPLAY_WINDOW_SECONDS)
            return False

        signed = f"{timestamp}|".encode("utf-8") + body
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(
            base64.b64decode(signature), signed
        )
        return True
    except Exception:
        logger.exception("Telnyx signature verification error")
        return False


def verify_telnyx_webhook(request) -> bool:
    """Verify a Telnyx webhook signature on a Django request.

    Headers: `telnyx-signature-ed25519` (base64 sig) + `telnyx-timestamp` (unix). The
    public key comes from the Telnyx portal (settings.TELNYX["PUBLIC_KEY"], base64).
    """
    return verify_telnyx_signature(
        request.headers.get("telnyx-signature-ed25519", ""),
        request.headers.get("telnyx-timestamp", ""),
        request.body,
    )


def verify_function_token(request) -> bool:
    """Verify the shared bearer token on a custom-function call.

    Fail-CLOSED in production (Part P security fix): an unset token rejects when
    DEBUG is off, and is only allowed through in dev.

    Also the single enforcement point for the "function_endpoints" kill switch (Phase 2,
    2G): flipping that flag off 401s every fn_* surface at once without a deploy.
    """
    from tenants import flags

    if not flags.is_enabled("function_endpoints"):
        logger.error("Rejecting function call: function_endpoints disabled by operator")
        return False

    expected = settings.RETELL["FUNCTION_TOKEN"]
    if not expected:
        if settings.DEBUG:
            return True  # not enforced if unset (dev)
        logger.error("Rejecting function call: RETELL_FUNCTION_TOKEN unset in production")
        return False
    auth = request.headers.get("Authorization", "")
    provided = auth.replace("Bearer ", "").strip()
    return hmac.compare_digest(provided, expected)
