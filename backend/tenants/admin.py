from django.contrib import admin

from .models import (
    AuditLog,
    KnowledgeSource,
    PlatformSetting,
    Subscription,
    Tenant,
    TenantConfig,
    TenantMembership,
    TenantPhoneNumber,
    UsageRecord,
    TenantWebhook,
)


class MembershipInline(admin.TabularInline):
    model = TenantMembership
    extra = 0


class ConfigInline(admin.StackedInline):
    model = TenantConfig
    extra = 0
    # Encrypted creds are write-only-ish; show masked status instead of raw values.
    exclude = ("twilio_auth_token",)


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "owner", "status", "subscription_status", "twilio_ready", "created_at")
    list_filter = ("status",)
    search_fields = ("name", "slug", "owner__username", "owner__email")
    inlines = [ConfigInline, MembershipInline]
    actions = ["action_suspend_tenant", "action_activate_tenant"]

    @admin.display(description="Billing Status")
    def subscription_status(self, obj):
        sub = getattr(obj, "subscription", None)
        if sub:
            return f"{sub.get_plan_display()} - {sub.get_status_display()}"
        return "None"

    @admin.display(boolean=True, description="Twilio")
    def twilio_ready(self, obj):
        return bool(getattr(obj, "config", None) and obj.config.twilio_configured)

    @admin.action(description="Suspend selected tenants")
    def action_suspend_tenant(self, request, queryset):
        updated = queryset.update(status=Tenant.Status.SUSPENDED)
        self.message_user(request, f"Suspended {updated} tenant(s).")

    @admin.action(description="Activate selected tenants")
    def action_activate_tenant(self, request, queryset):
        updated = queryset.update(status=Tenant.Status.ACTIVE)
        self.message_user(request, f"Activated {updated} tenant(s).")


@admin.register(KnowledgeSource)
class KnowledgeSourceAdmin(admin.ModelAdmin):
    list_display = ("tenant", "kind", "title", "status", "chunks", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("tenant__name", "url", "title")


@admin.register(TenantPhoneNumber)
class TenantPhoneNumberAdmin(admin.ModelAdmin):
    list_display = ("e164", "tenant")
    search_fields = ("e164", "tenant__name")


@admin.register(PlatformSetting)
class PlatformSettingAdmin(admin.ModelAdmin):
    list_display = ("openai_model", "embed_model", "openai_key_set", "updated_at")

    @admin.display(boolean=True, description="OpenAI key set")
    def openai_key_set(self, obj):
        return bool(obj.openai_api_key)


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("tenant", "plan", "status", "monthly_call_minutes", "monthly_sms", "current_period_end")
    list_filter = ("plan", "status")
    search_fields = ("tenant__name",)


@admin.register(UsageRecord)
class UsageRecordAdmin(admin.ModelAdmin):
    list_display = ("tenant", "kind", "quantity", "created_at")
    list_filter = ("kind",)
    search_fields = ("tenant__name",)
    readonly_fields = ("tenant", "kind", "quantity", "call_log", "created_at")

    def has_add_permission(self, request):
        return False


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "actor", "tenant", "target_type", "target_id", "ip")
    list_filter = ("action",)
    search_fields = ("action", "tenant__name", "actor__username", "target_id")
    readonly_fields = ("created_at", "action", "actor", "tenant", "target_type", "target_id", "ip", "metadata")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # append-only

@admin.register(TenantWebhook)
class TenantWebhookAdmin(admin.ModelAdmin):
    list_display = ("url", "tenant", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("tenant__name", "url")
