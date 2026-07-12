"""Signup + me endpoints (Part P). Login/refresh use simplejwt's built-in views."""
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from tenants.serializers import SignupSerializer
from tenants.utils import tenant_for_user


@api_view(["POST"])
@permission_classes([AllowAny])
def signup(request):
    s = SignupSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    user = s.save()
    refresh = RefreshToken.for_user(user)
    tenant = tenant_for_user(user)
    from tenants import audit

    audit.log("tenant.signup", request=request, tenant=tenant, actor=user, target_type="tenant",
              target_id=tenant.id if tenant else "")
    return Response(
        {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "user": {"email": user.email},
            "tenant": {"name": tenant.name, "slug": tenant.slug},
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    from tenants.utils import require_tenant
    try:
        tenant = require_tenant(request)
    except Exception:
        tenant = None
        
    membership = request.user.memberships.first()
    return Response({
        "email": request.user.email,
        "is_staff": request.user.is_staff,
        # Tenant role (owner/admin/member) — the frontend gates the admin-only Bin on this,
        # matching the backend IsTenantAdmin guard (NOT platform is_staff).
        "role": membership.role if membership else None,
        "tenant": {"name": tenant.name, "slug": tenant.slug} if tenant else None,
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def impersonate(request):
    """Agency admin swaps to a sub-account."""
    from tenants.models import Tenant
    target_tenant_id = request.data.get("tenant_id")
    if not target_tenant_id:
        return Response({"error": "Missing tenant_id"}, status=400)
        
    my_tenant = tenant_for_user(request.user)
    if not my_tenant or not my_tenant.is_agency:
        return Response({"error": "You are not an agency admin"}, status=403)
        
    target_tenant = Tenant.objects.filter(id=target_tenant_id, parent_agency=my_tenant).first()
    if not target_tenant:
        return Response({"error": "Sub-account not found"}, status=404)
        
    refresh = RefreshToken.for_user(request.user)
    refresh["impersonate_tenant_id"] = target_tenant.id
    
    return Response(
        {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "tenant": {"name": target_tenant.name, "slug": target_tenant.slug},
        }
    )
