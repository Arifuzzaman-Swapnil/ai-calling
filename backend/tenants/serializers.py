"""Auth + signup serializers (Part P)."""
import re

from django.contrib.auth.models import User
from django.db import transaction
from django.utils.text import slugify
from rest_framework import serializers

from tenants.models import PLAN_LIMITS, Subscription, Tenant, TenantConfig, TenantMembership


def _unique_slug(name: str) -> str:
    base = slugify(name) or "tenant"
    slug, i = base, 1
    while Tenant.objects.filter(slug=slug).exists():
        i += 1
        slug = f"{base}-{i}"
    return slug


class SignupSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(min_length=8, write_only=True)
    business_name = serializers.CharField(max_length=160)

    def validate_email(self, v):
        if User.objects.filter(username=v).exists() or User.objects.filter(email=v).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return v

    @transaction.atomic
    def create(self, data):
        user = User.objects.create_user(
            username=data["email"], email=data["email"], password=data["password"]
        )
        tenant = Tenant.objects.create(
            owner=user, name=data["business_name"], slug=_unique_slug(data["business_name"])
        )
        TenantMembership.objects.create(tenant=tenant, user=user, role=TenantMembership.Role.OWNER)
        # Seed the agent prompt from the bundled real-estate template.
        from pathlib import Path

        from django.conf import settings

        prompt = ""
        p = Path(settings.BASE_DIR) / "knowledge" / "agent_prompt_realestate.md"
        if p.exists():
            prompt = re.sub(r"Jahid Khan", data["business_name"], p.read_text(encoding="utf-8"))
        TenantConfig.objects.create(
            tenant=tenant, business_name=data["business_name"], agent_prompt=prompt
        )
        Subscription.objects.create(
            tenant=tenant,
            plan=Subscription.Plan.FREE,
            status=Subscription.Status.TRIALING,
            monthly_call_minutes=PLAN_LIMITS["free"]["call_minutes"],
            monthly_sms=PLAN_LIMITS["free"]["sms"],
        )
        return user


class MeSerializer(serializers.Serializer):
    email = serializers.EmailField(source="user.email")
    tenant_name = serializers.CharField()
    tenant_slug = serializers.CharField()
