import hmac
import hashlib
import json
import requests
import logging
from django.conf import settings
from .models import TenantWebhook

logger = logging.getLogger(__name__)

def fire_webhook(tenant, event_type: str, payload: dict):
    """
    Fires registered webhooks for a tenant matching the event_type.
    Uses a celery task in production, but we can do it sync or spawn a thread for MVP.
    """
    import threading

    if tenant is None:
        return
    webhooks = list(TenantWebhook.objects.filter(tenant=tenant, is_active=True))
    for wh in webhooks:
        if not wh.event_types or event_type in wh.event_types or "*" in wh.event_types:
            # Deliver off the caller's thread so a slow/hanging endpoint never blocks call teardown.
            threading.Thread(target=_dispatch_webhook, args=(wh, event_type, payload), daemon=True).start()

def _dispatch_webhook(webhook: TenantWebhook, event_type: str, payload: dict):
    # SSRF guard: never POST to a private/loopback/link-local address (a tenant could point a
    # webhook at an internal service). Reuses the KB URL guard.
    from voice.url_guard import is_safe_public_url

    ok, reason = is_safe_public_url(webhook.url)
    if not ok:
        logger.error("Webhook %s blocked by SSRF guard: %s (%s)", event_type, webhook.url, reason)
        return

    data = json.dumps({
        "event_type": event_type,
        "payload": payload
    }).encode("utf-8")
    
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "AICalling-Webhook/1.0",
    }
    
    if webhook.secret:
        # Sign payload
        signature = hmac.new(
            webhook.secret.encode("utf-8"),
            data,
            hashlib.sha256
        ).hexdigest()
        headers["X-Hub-Signature-256"] = f"sha256={signature}"
        
    try:
        # In a real app we'd use celery with retries.
        resp = requests.post(webhook.url, data=data, headers=headers, timeout=10)
        resp.raise_for_status()
        logger.info(f"Webhook {event_type} delivered to {webhook.url} (status: {resp.status_code})")
    except requests.RequestException as e:
        logger.error(f"Webhook {event_type} failed to deliver to {webhook.url}: {e}")
