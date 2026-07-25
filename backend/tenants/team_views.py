from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from django.utils import timezone
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.conf import settings

from .models import TenantInvite, TenantMembership
from .permissions import IsTenantAdmin

@api_view(["POST"])
@permission_classes([IsTenantAdmin])
def generate_invite(request):
    """Create a team invite and send an email."""
    tenant = request.user.memberships.first().tenant
    email = request.data.get("email")
    role = request.data.get("role", TenantMembership.Role.MEMBER)
    
    if not email:
        return Response({"error": "Email is required"}, status=400)
        
    invite = TenantInvite.objects.create(
        tenant=tenant,
        email=email,
        role=role,
        expires_at=timezone.now() + timedelta(days=7),
        created_by=request.user
    )
    
    invite_url = f"{settings.FRONTEND_URL}/invite/accept?token={invite.token}"
    
    send_mail(
        subject=f"You've been invited to join {tenant.name} on AI Calling",
        message=f"Click here to accept the invitation: {invite_url}",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=True,
    )
    
    return Response({"message": "Invite sent", "token": invite.token})

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def accept_invite(request):
    """Consume an invite token and join the tenant."""
    token = request.data.get("token")
    if not token:
        return Response({"error": "Token is required"}, status=400)
        
    try:
        invite = TenantInvite.objects.get(token=token, expires_at__gt=timezone.now())
    except (TenantInvite.DoesNotExist, ValueError, ValidationError):
        # token is a UUIDField — a malformed value raises ValidationError/ValueError on lookup,
        # not DoesNotExist. Treat any unparseable/unknown token as an invalid token (400, not 500).
        return Response({"error": "Invalid or expired token"}, status=400)
        
    if request.user.memberships.exists():
        return Response({"error": "You already belong to a tenant"}, status=400)
        
    TenantMembership.objects.create(
        tenant=invite.tenant,
        user=request.user,
        role=invite.role
    )
    invite.delete()
    return Response({"message": "Invite accepted"})

@api_view(["GET"])
@permission_classes([IsTenantAdmin])
def list_members(request):
    """List all members of the tenant."""
    tenant = request.user.memberships.first().tenant
    members = tenant.memberships.all()
    data = [{"id": m.id, "email": m.user.email, "role": m.role} for m in members]
    return Response({"members": data})
