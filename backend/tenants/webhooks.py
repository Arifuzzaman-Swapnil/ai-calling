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
    webhooks = TenantWebhook.objects.filter(tenant=tenant, is_active=True)
    
    for wh in webhooks:
        if not wh.event_types or event_type in wh.event_types or "*" in wh.event_types:
            _dispatch_webhook(wh, event_type, payload)

def _dispatch_webhook(webhook: TenantWebhook, event_type: str, payload: dict):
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
