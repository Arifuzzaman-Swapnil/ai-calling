"""Signup + me endpoints (Part P). Login/refresh use simplejwt's built-in views."""
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from tenants.serializers import SignupSerializer
from tenants.utils import tenant_for_user


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])
def signup(request):
    """Account creation, throttled per-surface (Phase 2, 2J — scope set below)."""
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
    tenant = tenant_for_user(request.user)
    return Response({
        "email": request.user.email,
        "is_staff": request.user.is_staff,
        "tenant": {"name": tenant.name, "slug": tenant.slug} if tenant else None,
    })


# ScopedRateThrottle reads throttle_scope off the DRF view class api_view() builds (.cls).
signup.cls.throttle_scope = "signup"
