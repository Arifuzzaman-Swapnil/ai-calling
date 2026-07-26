from rest_framework import generics, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.template import Context, Template
from tenants.utils import require_tenant
from crm.models import MessageTemplate


class MessageTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = MessageTemplate
        fields = ["id", "name", "kind", "channel", "body_template", "is_active", "created_at"]


class MessageTemplateListCreate(generics.ListCreateAPIView):
    serializer_class = MessageTemplateSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return MessageTemplate.objects.filter(tenant=require_tenant(self.request))
        
    def perform_create(self, serializer):
        serializer.save(tenant=require_tenant(self.request))


class MessageTemplateDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = MessageTemplateSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return MessageTemplate.objects.filter(tenant=require_tenant(self.request))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def preview_template(request):
    """Render a Django template string with dummy context."""
    body = request.data.get("body_template", "")
    context_data = {
        "first_name": "Hailey",
        "event_type": "consultation",
        "when": "Tomorrow at 2:00 PM",
        "reschedule_url": "https://example.com/reschedule",
        "booking_url": "https://example.com/book",
        "next_step": "we'll follow up shortly"
    }
    
    try:
        t = Template(body)
        rendered = t.render(Context(context_data))
        return Response({"preview": rendered})
    except Exception as e:
        return Response({"error": f"Template error: {e}"}, status=400)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def test_send_template(request):
    """Send a test SMS to the provided number using Twilio."""
    tenant = require_tenant(request)
    body = request.data.get("rendered_body", "")
    to_number = request.data.get("to_number")
    
    if not to_number or not body:
        return Response({"error": "Missing phone number or body"}, status=400)

    # Operator kill switches run FIRST (Phase 3 remediation S4). This route reaches
    # Twilio directly rather than through `can_sms`, so it was the one live send path the
    # SMS kill and the platform emergency stop did not cover — flipping `messaging=false`
    # during an incident stopped every campaign and left this endpoint sending. Same
    # ordering as crm/utils/consent.can_sms: `messaging` is the outer switch, `sms` the
    # per-channel one, and `emergency_stop` gates both inside flags.is_enabled.
    from tenants import flags

    if not flags.is_enabled("messaging", tenant=tenant):
        return Response({"error": "Messaging is disabled by the operator."}, status=409)
    if not flags.is_enabled("sms", tenant=tenant):
        return Response({"error": "SMS is disabled by the operator."}, status=409)

    # Compliance gate: never test-send to a suppressed / do-not-contact number.
    from crm.models import SuppressedNumber
    from crm.utils.validate import normalize_phone

    e164 = normalize_phone(to_number)
    if e164 and SuppressedNumber.is_suppressed(e164, tenant=tenant):
        return Response({"error": "That number is on the do-not-contact / suppression list."}, status=409)

    try:
        from tenants.models import TenantConfig
        from twilio.rest import Client
        cfg = TenantConfig.objects.get(tenant=tenant)
        
        if not cfg.twilio_configured:
            return Response({"error": "Twilio not configured"}, status=400)
            
        client = Client(cfg.twilio_account_sid, cfg.twilio_auth_token)
        client.messages.create(
            body=body,
            from_=cfg.twilio_from_number,
            to=to_number
        )
        return Response({"message": "Test SMS sent"})
    except Exception as e:
        return Response({"error": str(e)}, status=400)
