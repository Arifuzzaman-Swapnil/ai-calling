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
from tenants.voices import TELNYX_VALID_IDS, TELNYX_VOICES, VALID_IDS, VOICES


def _config(request) -> TenantConfig:
    tenant = require_tenant(request)
    cfg, _ = TenantConfig.objects.get_or_create(tenant=tenant)
    return cfg


# ─────────────────────────── agent (prompt + voice) ───────────────────────────

class AgentConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantConfig
        fields = [
            "agent_name", "business_name", "agent_prompt", "welcome_greeting",
            "tts_voice", "telnyx_tts_voice", "enabled_languages",
            # restored (Wave 3): recording disclosure, onboarding facts, QA-scoring gate, branding
            "recording_disclosure", "business_facts", "enable_ai_scoring",
            "logo_url", "primary_color", "email_footer", "custom_domain",
            "brain_provider",  # T3.3: workspace-default reasoning brain ("" = inherit platform default)
        ]

    def validate_brain_provider(self, v):
        if v and v not in ("openai", "gemini"):
            raise serializers.ValidationError("Must be '', 'openai', or 'gemini'.")
        return v

    def validate_tts_voice(self, v):
        if v and v not in VALID_IDS:
            raise serializers.ValidationError("Unknown voice id.")
        return v

    def validate_telnyx_tts_voice(self, v):
        if v and v not in TELNYX_VALID_IDS:
            raise serializers.ValidationError("Unknown voice id.")
        return v

    def validate_enabled_languages(self, v):
        from voice.languages import is_known

        if not isinstance(v, list):
            raise serializers.ValidationError("Must be a list of language codes, e.g. ['en','es'].")
        bad = [x for x in v if not is_known(x)]
        if bad:
            raise serializers.ValidationError(f"Unknown language code(s): {bad}")
        return v


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def agent_settings(request):
    cfg = _config(request)
    if request.method == "PATCH":
        s = AgentConfigSerializer(cfg, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
    return Response(AgentConfigSerializer(cfg).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def voices(request):
    """Curated voice catalog for both providers, plus which one is active for this tenant
    (drives which list + which TenantConfig field the Settings picker edits)."""
    from django.conf import settings as dj

    return Response({
        "twilio": VOICES,
        "telnyx": TELNYX_VOICES,
        "active_provider": dj.VOICE.get("PROVIDER", "twilio"),
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def voice_sample(request, provider, voice_id):
    """Stream the pre-recorded real-carrier preview clip for one curated voice
    (see tenants.models.VoiceSample / the `generate_voice_samples` command)."""
    from django.http import FileResponse

    from tenants.models import VoiceSample

    sample = VoiceSample.objects.filter(provider=provider, voice_id=voice_id).first()
    if not sample or not sample.audio_file:
        return Response({"error": "no sample generated for this voice yet"}, status=status.HTTP_404_NOT_FOUND)
    return FileResponse(sample.audio_file.open("rb"), content_type="audio/mpeg")


# ─────────────────────────── telephony (Twilio, secrets) ───────────────────────────

def _mask(s: str) -> str:
    if not s:
        return ""
    return s[:2] + "•" * max(0, len(s) - 6) + s[-4:] if len(s) > 6 else "•" * len(s)


def _twilio_status(cfg, validate=False):
    from django.conf import settings as dj

    tnx = getattr(dj, "TELNYX", {})
    # Telnyx is configured if the tenant set its own creds OR the global env provides them.
    telnyx_ready = cfg.telnyx_configured or bool(
        tnx.get("API_KEY") and tnx.get("FROM_NUMBER") and tnx.get("TEXML_APP_ID")
    )
    out = {
        "configured": cfg.twilio_configured,
        "from_number": cfg.twilio_from_number,
        "account_sid_masked": _mask(cfg.twilio_account_sid),
        "valid": None,
        # Active voice provider (platform-level VOICE_PROVIDER) + Telnyx readiness, so the
        # Settings UI can show which carrier is live and whether Telnyx is configured.
        "provider": dj.VOICE.get("PROVIDER", "twilio"),
        "telnyx_configured": telnyx_ready,
        # Per-tenant Telnyx credentials (secret masked; ids shown so the tenant can confirm).
        "telnyx_from_number": cfg.telnyx_from_number or tnx.get("FROM_NUMBER", ""),
        "telnyx_api_key_masked": _mask(cfg.telnyx_api_key),
        "telnyx_texml_app_id": cfg.telnyx_texml_app_id,
        "telnyx_account_sid": cfg.telnyx_account_sid,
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
        # Per-tenant Telnyx: API key is write-only (only overwrite on a non-empty value);
        # the from-number / app-id / account-sid are plain and may be cleared.
        if data.get("telnyx_api_key"):
            cfg.telnyx_api_key = data["telnyx_api_key"].strip()
        if "telnyx_from_number" in data:
            cfg.telnyx_from_number = (data.get("telnyx_from_number") or "").strip()
        if "telnyx_texml_app_id" in data:
            cfg.telnyx_texml_app_id = (data.get("telnyx_texml_app_id") or "").strip()
        if "telnyx_account_sid" in data:
            cfg.telnyx_account_sid = (data.get("telnyx_account_sid") or "").strip()
        cfg.save()
        from tenants import audit

        audit.log("settings.telephony", request=request, tenant=cfg.tenant,
                  from_number=cfg.twilio_from_number)
        return Response(_twilio_status(cfg, validate=True))
    return Response(_twilio_status(cfg, validate=request.query_params.get("validate") == "1"))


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
