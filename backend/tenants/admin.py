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
    VoiceSample,
)


class MembershipInline(admin.TabularInline):
    model = TenantMembership
    extra = 0


class ConfigInline(admin.StackedInline):
    model = TenantConfig
    extra = 0
    # Encrypted creds are never rendered (Phase 2, 2I): the change form previously showed
    # the DECRYPTED account SID and Google client secret. Configured-status is shown by
    # TenantAdmin.twilio_ready; replacement happens via the Settings API, not raw admin edits.
    exclude = ("twilio_auth_token", "twilio_account_sid", "google_client_secret")


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "owner", "status", "twilio_ready", "created_at")
    list_filter = ("status",)
    search_fields = ("name", "slug", "owner__username", "owner__email")
    inlines = [ConfigInline, MembershipInline]

    @admin.display(boolean=True, description="Twilio")
    def twilio_ready(self, obj):
        return bool(getattr(obj, "config", None) and obj.config.twilio_configured)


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


@admin.register(VoiceSample)
class VoiceSampleAdmin(admin.ModelAdmin):
    """Ops visibility into which curated voices have a generated preview sample
    (see `python manage.py generate_voice_samples`)."""
    list_display = ("provider", "voice_id", "has_audio", "generated_at")
    list_filter = ("provider",)
    search_fields = ("voice_id",)
    readonly_fields = ("generated_at",)

    @admin.display(boolean=True, description="Audio")
    def has_audio(self, obj):
        return bool(obj.audio_file)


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
