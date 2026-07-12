"""
Per-tenant Settings endpoints (Part P2-2). The signed-in tenant configures its own
agent prompt, voice, and Twilio credentials. Secrets are write-only (never echoed):
GET returns masked status; PATCH only updates a secret when a non-empty value is sent.
"""
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from tenants.models import TenantConfig
from tenants.utils import require_tenant
from tenants.voices import VALID_IDS, VOICES


def _config(request) -> TenantConfig:
    tenant = require_tenant(request)
    cfg, _ = TenantConfig.objects.get_or_create(tenant=tenant)
    return cfg


# ─────────────────────────── agent (prompt + voice) ───────────────────────────

class AgentConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantConfig
        fields = ["agent_name", "business_name", "agent_prompt", "welcome_greeting", "tts_voice", "voice_mode", "vad_silence_ms", "business_facts"]

    def validate_tts_voice(self, v):
        if v and v not in VALID_IDS:
            raise serializers.ValidationError("Unknown voice id.")
        return v


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def agent_settings(request):
    cfg = _config(request)
    if request.method == "PATCH":
        before_facts = cfg.business_facts
        s = AgentConfigSerializer(cfg, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        cfg.refresh_from_db()
        # Keep the agent's knowledge in sync: if the business facts changed, re-ingest them
        # (chunk + embed) so the next call reflects the edit. Best-effort — never block the save.
        if "business_facts" in request.data and cfg.business_facts != before_facts:
            try:
                from voice.ingest import rebuild_knowledge
                rebuild_knowledge(cfg.tenant, include_default_files=False)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("KB re-ingest after settings change failed")
    return Response(AgentConfigSerializer(cfg).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def voices(request):
    return Response({"voices": VOICES})


# ─────────────────────────── telephony (Twilio, secrets) ───────────────────────────

def _mask(s: str) -> str:
    if not s:
        return ""
    return s[:2] + "•" * max(0, len(s) - 6) + s[-4:] if len(s) > 6 else "•" * len(s)


def _twilio_status(cfg, validate=False):
    from django.conf import settings as dj

    tnx = getattr(dj, "TELNYX", {})
    out = {
        "configured": cfg.twilio_configured,
        "from_number": cfg.twilio_from_number,
        "account_sid_masked": _mask(cfg.twilio_account_sid),
        "valid": None,
        # Active voice provider (platform-level VOICE_PROVIDER) + Telnyx readiness, so the
        # Settings UI can show which carrier is live and whether Telnyx is configured.
        "provider": dj.VOICE.get("PROVIDER", "twilio"),
        "telnyx_configured": bool(
            (cfg.telnyx_api_key and cfg.telnyx_from_number and cfg.telnyx_texml_app_id) or
            (tnx.get("API_KEY") and tnx.get("FROM_NUMBER") and tnx.get("TEXML_APP_ID"))
        ),
        "telnyx_from_number": cfg.telnyx_from_number or tnx.get("FROM_NUMBER", ""),
        "telnyx_api_key_masked": _mask(cfg.telnyx_api_key) if cfg.telnyx_api_key else ("<from env>" if tnx.get("API_KEY") else ""),
        "telnyx_texml_app_id": cfg.telnyx_texml_app_id or tnx.get("TEXML_APP_ID", ""),
        "telnyx_account_sid": cfg.telnyx_account_sid or tnx.get("ACCOUNT_SID", ""),
        "public_base_configured": bool(dj.VOICE.get("PUBLIC_BASE")),
    }
    if validate and cfg.twilio_configured:
        try:
            from twilio.rest import Client

            Client(cfg.twilio_account_sid, cfg.twilio_auth_token).api.accounts(
                cfg.twilio_account_sid
            ).fetch()
            out["valid"] = True
        except Exception:
            out["valid"] = False
    return out


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def telephony_settings(request):
    cfg = _config(request)
    if request.method == "PATCH":
        data = request.data
        # Secrets: only overwrite when a non-empty value is provided (write-only).
        if data.get("twilio_account_sid"):
            cfg.twilio_account_sid = data["twilio_account_sid"].strip()
        if data.get("twilio_auth_token"):
            cfg.twilio_auth_token = data["twilio_auth_token"].strip()
        if "twilio_from_number" in data:
            cfg.twilio_from_number = (data.get("twilio_from_number") or "").strip()
        if "transfer_number" in data:
            cfg.transfer_number = (data.get("transfer_number") or "").strip()
            
        # Telnyx
        if data.get("telnyx_api_key"):
            cfg.telnyx_api_key = data["telnyx_api_key"].strip()
        if "telnyx_from_number" in data:
            cfg.telnyx_from_number = (data.get("telnyx_from_number") or "").strip()
        if "telnyx_texml_app_id" in data:
            cfg.telnyx_texml_app_id = (data.get("telnyx_texml_app_id") or "").strip()
        if "telnyx_account_sid" in data:
            cfg.telnyx_account_sid = (data.get("telnyx_account_sid") or "").strip()
        if "telnyx_tts_voice" in data:
            cfg.telnyx_tts_voice = (data.get("telnyx_tts_voice") or "").strip()
            
        cfg.save()
        from tenants import audit

        audit.log("settings.telephony", request=request, tenant=cfg.tenant,
                  from_number=cfg.twilio_from_number)
        return Response(_twilio_status(cfg, validate=True))
    return Response(_twilio_status(cfg, validate=request.query_params.get("validate") == "1"))

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def telephony_test(request):
    """Dispatch a test call or SMS to verify credentials."""
    cfg = _config(request)
    if not cfg.twilio_configured:
        return Response({"error": "Twilio not configured"}, status=400)
        
    action = request.data.get("action", "call")
    to_number = request.data.get("to_number")
    
    if not to_number:
        return Response({"error": "to_number is required"}, status=400)
        
    try:
        from twilio.rest import Client
        client = Client(cfg.twilio_account_sid, cfg.twilio_auth_token)
        
        if action == "sms":
            client.messages.create(
                body=f"Test message from {cfg.business_name or 'AI Calling'}",
                from_=cfg.twilio_from_number,
                to=to_number
            )
        else:
            client.calls.create(
                twiml='<Response><Say>This is a test call.</Say></Response>',
                from_=cfg.twilio_from_number,
                to=to_number
            )
        return Response({"message": f"Test {action} dispatched"})
    except Exception as e:
        return Response({"error": str(e)}, status=400)

# ─────────────────────────── Google Calendar (per-tenant OAuth app) ───────────────────────────

def _google_status(request, cfg):
    from crm.models import GoogleAccount
    from crm.services import google_calendar

    tenant = cfg.tenant
    account = GoogleAccount.objects.filter(tenant=tenant, user=request.user).first()
    return {
        "configured": google_calendar.is_configured(tenant),
        "client_id_masked": _mask(cfg.google_client_id),
        "has_secret": bool(cfg.google_client_secret),
        "redirect_uri": google_calendar.redirect_uri(),
        "connected": bool(account),
        "connected_email": account.email if account else "",
    }


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def google_settings(request):
    """Per-tenant Google OAuth app credentials (pasted from Google Cloud Console).
    Secrets are write-only: PATCH only updates when a non-empty value is sent."""
    cfg = _config(request)
    if request.method == "PATCH":
        data = request.data
        if data.get("google_client_id") is not None:
            cfg.google_client_id = (data.get("google_client_id") or "").strip()
        if data.get("google_client_secret"):
            cfg.google_client_secret = data["google_client_secret"].strip()
        cfg.save()
        from tenants import audit

        audit.log("settings.google", request=request, tenant=cfg.tenant)
    return Response(_google_status(request, cfg))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def google_test(request):
    """Verify Google Calendar sync."""
    cfg = _config(request)
    from crm.services import google_calendar
    from crm.models import GoogleAccount
    
    account = GoogleAccount.objects.filter(tenant=cfg.tenant, user=request.user).first()
    if not account:
        return Response({"error": "Not connected to Google"}, status=400)
        
    try:
        google_calendar.fetch_events(cfg.tenant, account, days=1)
        return Response({"message": "Calendar connection is valid"})
    except Exception as e:
        return Response({"error": str(e)}, status=400)


# ─────────────────────────── scheduling ───────────────────────────

class SchedulingSerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantConfig
        fields = ["timezone", "open_hour", "close_hour"]


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def scheduling_settings(request):
    cfg = _config(request)
    if request.method == "PATCH":
        s = SchedulingSerializer(cfg, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
    return Response(SchedulingSerializer(cfg).data)

# ─────────────────────────── Industry Templates (Phase 5) ───────────────────────────

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def apply_template(request):
    """Apply an industry template to the tenant."""
    from tenants.fixtures import INDUSTRY_TEMPLATES
    from crm.models import AgentPrompt
    
    cfg = _config(request)
    template_id = request.data.get("template_id")
    
    if template_id not in INDUSTRY_TEMPLATES:
        return Response({"error": "Unknown template"}, status=400)
        
    tpl = INDUSTRY_TEMPLATES[template_id]
    cfg.primary_color = tpl["primary_color"]
    cfg.welcome_greeting = tpl["welcome_greeting"]
    cfg.save()
    
    AgentPrompt.objects.filter(tenant=cfg.tenant).update(is_active=False)
    for p in tpl["prompts"]:
        AgentPrompt.objects.create(
            tenant=cfg.tenant,
            name=p["name"],
            content=p["content"],
            weight=p["weight"],
            is_active=True,
            version=1
        )
        
    return Response({"status": "ok", "message": f"Applied {tpl['name']} template"})
