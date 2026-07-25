"""
Django admin = the CRM dashboard (replaces Google Sheets).

Team sees leads, scores, dispositions, call transcripts, appointments, and can
manually trigger a call ("Call now / Re-engage") — spec §3 manual trigger, §13.
"""
from django import forms
from django.contrib import admin, messages
from django.utils.html import format_html

from .models import (
    Appointment,
    CallLog,
    Consent,
    DeadLetter,
    GoogleAccount,
    GoogleCalendarEvent,
    IdempotencyRecord,
    KnowledgeChunk,
    Lead,
    Message,
    SheetSource,
    Task,
    TimeOff,
)


class LeadAdminForm(forms.ModelForm):
    """Adds a non-model 'Call immediately' checkbox to the Lead add/edit form."""
    call_immediately = forms.BooleanField(
        required=False,
        label="Call immediately (trigger AI call on save)",
        help_text="On save, place an outbound Retell call now (subject to consent / hours / DNC).",
    )

    class Meta:
        model = Lead
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Default ON for new leads, OFF when editing an existing one.
        self.fields["call_immediately"].initial = self.instance.pk is None


class CallLogInline(admin.TabularInline):
    model = CallLog
    extra = 0
    can_delete = False
    fields = ("created_at", "call_type", "status", "disposition", "summary", "recording_link")
    readonly_fields = fields

    def recording_link(self, obj):
        if obj.recording_file:
            return format_html('<a href="{}" target="_blank">▶ recording</a>', obj.recording_file.url)
        if obj.recording_url:
            return format_html('<a href="{}" target="_blank">▶ recording (legacy)</a>', obj.recording_url)
        if obj.recording_status == "pending":
            return "processing…"
        return "—"

    recording_link.short_description = "Recording"


class AppointmentInline(admin.TabularInline):
    model = Appointment
    extra = 0
    fields = ("event_type", "start_time", "timezone", "status", "calcom_booking_id")
    readonly_fields = ("calcom_booking_id",)


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    can_delete = False
    fields = ("created_at", "kind", "channel", "destination", "status")
    readonly_fields = fields


class ConsentInline(admin.TabularInline):
    model = Consent
    extra = 0
    fields = ("created_at", "channel", "action", "source", "note")
    readonly_fields = ("created_at",)


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    form = LeadAdminForm
    list_display = (
        "full_name",
        "tenant",
        "phone",
        "service_interest",
        "status_badge",
        "urgency_score",
        "disposition",
        "next_action",
        "consent_flags",
        "created_at",
    )
    list_filter = ("tenant", "status", "urgency_score", "service_interest", "is_dnc", "lead_source")
    search_fields = ("first_name", "last_name", "phone", "email", "target_locations")
    readonly_fields = ("phone_hash", "call_attempts", "created_at", "updated_at")
    inlines = [CallLogInline, AppointmentInline, MessageInline, ConsentInline]
    actions = ["action_call_now"]

    fieldsets = (
        ("Identity", {"fields": ("first_name", "last_name", "phone", "email", "phone_hash")}),
        ("Intent / source", {"fields": (
            "service_interest", "message", "lead_source", "source_page",
            "property_id", "listing_url", "utm_source", "utm_campaign",
        )}),
        ("Qualification", {"fields": (
            "target_locations", "property_type", "budget_min", "budget_max",
            "timeline", "financing_status",
        )}),
        ("Consent", {"fields": ("voice_consent", "sms_consent", "email_consent", "is_dnc")}),
        ("Workflow / scoring", {"fields": (
            "status", "urgency_score", "disposition", "next_action",
            "callback_datetime", "timezone", "call_attempts",
        )}),
        ("AI call", {"fields": ("call_immediately",)}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if form.cleaned_data.get("call_immediately"):
            from .services.retell import trigger_outbound_call

            result = trigger_outbound_call(obj, call_type="qualify")
            if result.get("started"):
                self.message_user(request, f"📞 Call started for {obj}.", level=messages.SUCCESS)
            else:
                self.message_user(
                    request, f"Call not started: {result.get('reason', 'unknown')}",
                    level=messages.WARNING,
                )

    @admin.display(description="Name")
    def full_name(self, obj):
        return obj.full_name or "(no name)"

    @admin.display(description="Status")
    def status_badge(self, obj):
        colors = {
            "new": "#2563eb", "calling": "#9333ea", "contacted": "#0891b2",
            "booked": "#16a34a", "transferred": "#16a34a", "callback": "#ca8a04",
            "nurture": "#64748b", "closed": "#475569", "dnc": "#dc2626",
        }
        c = colors.get(obj.status, "#475569")
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:10px;'
            'font-size:11px;">{}</span>',
            c, obj.get_status_display(),
        )

    @admin.display(description="Consent")
    def consent_flags(self, obj):
        if obj.is_dnc:
            return format_html('<b style="color:#dc2626;">DNC</b>')
        flags = []
        if obj.voice_consent:
            flags.append("📞")
        if obj.sms_consent:
            flags.append("💬")
        if obj.email_consent:
            flags.append("✉")
        return " ".join(flags) or "—"

    @admin.action(description="Call now / Re-engage (trigger Retell)")
    def action_call_now(self, request, queryset):
        # Imported here to avoid a hard import at module load if Retell isn't configured.
        from .services.retell import trigger_outbound_call

        ok, skipped = 0, 0
        for lead in queryset:
            result = trigger_outbound_call(lead, call_type="re-engage")
            if result.get("started"):
                ok += 1
            else:
                skipped += 1
                self.message_user(
                    request,
                    f"Skipped {lead}: {result.get('reason', 'unknown')}",
                    level=messages.WARNING,
                )
        if ok:
            self.message_user(request, f"Started {ok} call(s).", level=messages.SUCCESS)
        if skipped and not ok:
            self.message_user(request, f"{skipped} call(s) skipped.", level=messages.INFO)


@admin.register(CallLog)
class CallLogAdmin(admin.ModelAdmin):
    list_display = ("retell_call_id", "tenant", "lead", "call_type", "status", "disposition", "duration_seconds", "created_at")
    list_filter = ("tenant", "status", "disposition", "call_type")
    search_fields = ("retell_call_id", "lead__phone", "lead__first_name", "lead__last_name")
    readonly_fields = [f.name for f in CallLog._meta.fields]


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("event_type", "tenant", "lead", "start_time", "status")
    list_filter = ("tenant", "status", "event_type")
    search_fields = ("lead__phone", "lead__first_name", "calcom_booking_id")


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("kind", "channel", "lead", "destination", "status", "created_at")
    list_filter = ("kind", "channel", "status")
    search_fields = ("lead__phone", "destination")


@admin.register(Consent)
class ConsentAdmin(admin.ModelAdmin):
    list_display = ("lead", "channel", "action", "source", "created_at")
    list_filter = ("channel", "action")
    search_fields = ("lead__phone",)


@admin.register(SheetSource)
class SheetSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "worksheet", "auto_call", "enabled", "last_row", "last_synced",
                    "service_account_configured")
    list_filter = ("enabled", "auto_call")
    # Never render the decrypted service-account JSON (Phase 2, 2I) — status boolean only.
    # Replacing the credential is done by pasting a new one via the dashboard/API.
    exclude = ("service_account_json",)
    readonly_fields = ("service_account_configured", "last_row", "last_synced", "created_at")
    actions = ["action_sync_now"]

    @admin.display(boolean=True, description="Service account configured")
    def service_account_configured(self, obj):
        return bool(obj.service_account_json)

    @admin.action(description="Sync now (import new rows → optional AI call)")
    def action_sync_now(self, request, queryset):
        from .services.sheets_sync import sync_source

        for source in queryset:
            try:
                r = sync_source(source)
                self.message_user(
                    request,
                    f"{source.name}: created {r['created']}, called {r['called']}, skipped {r['skipped']}.",
                    level=messages.SUCCESS,
                )
            except Exception as exc:
                self.message_user(request, f"{source.name}: sync failed — {exc}", level=messages.ERROR)


@admin.register(KnowledgeChunk)
class KnowledgeChunkAdmin(admin.ModelAdmin):
    list_display = ("source", "title", "short_text", "created_at")
    list_filter = ("source",)
    search_fields = ("text", "title", "source")
    readonly_fields = ("source", "title", "text", "created_at")

    @admin.display(description="Text")
    def short_text(self, obj):
        return (obj.text[:90] + "…") if len(obj.text) > 90 else obj.text

    def has_add_permission(self, request):
        return False  # built by `manage.py ingest_knowledge`


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "tenant", "start", "all_day", "is_done", "created_at")
    list_filter = ("is_done", "all_day", "tenant")
    search_fields = ("title", "notes")
    date_hierarchy = "start"


@admin.register(TimeOff)
class TimeOffAdmin(admin.ModelAdmin):
    list_display = ("reason", "user", "tenant", "start", "end", "all_day")
    list_filter = ("all_day", "tenant")
    search_fields = ("reason",)
    date_hierarchy = "start"


@admin.register(GoogleAccount)
class GoogleAccountAdmin(admin.ModelAdmin):
    list_display = ("email", "user", "tenant", "sync_enabled", "last_synced", "connected_at")
    list_filter = ("sync_enabled", "tenant")
    search_fields = ("email",)
    # Secrets never rendered (Phase 2, 2I): "readonly" still DISPLAYS the decrypted value —
    # exclude the token fields entirely and show configured-status booleans instead.
    exclude = ("access_token", "refresh_token")
    readonly_fields = ("tokens_configured", "token_expiry", "scopes",
                       "last_synced", "last_error", "connected_at")

    @admin.display(boolean=True, description="OAuth tokens stored")
    def tokens_configured(self, obj):
        return bool(obj.access_token or obj.refresh_token)


@admin.register(GoogleCalendarEvent)
class GoogleCalendarEventAdmin(admin.ModelAdmin):
    list_display = ("summary", "user", "start", "end", "all_day", "status")
    list_filter = ("all_day", "status", "tenant")
    search_fields = ("summary", "location")
    date_hierarchy = "start"

    def has_add_permission(self, request):
        return False  # imported from Google Calendar


@admin.register(DeadLetter)
class DeadLetterAdmin(admin.ModelAdmin):
    """Dead-letter visibility (Phase 2, 2F): searchable, tenant-scoped, correlated to an
    error code. Replay/discard via `manage.py replay_dead_letters` (authorized, logged) —
    not via admin edits."""
    list_display = ("task_name", "status", "error_code", "tenant", "correlation_id",
                    "created_at", "replayed_at")
    list_filter = ("status", "task_name", "tenant")
    search_fields = ("task_name", "error_code", "error_message", "correlation_id")
    date_hierarchy = "created_at"
    readonly_fields = [f.name for f in DeadLetter._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(IdempotencyRecord)
class IdempotencyRecordAdmin(admin.ModelAdmin):
    """Duplicate-prevention ledger visibility (Phase 2, 2E): ops can see per-operation
    duplicate/replay activity, find stuck PROCESSING leases, and inspect stored results.
    Read-only — repairs go through the authorized management commands, not hand-edits."""
    list_display = ("operation", "idempotency_key", "status", "tenant", "result_type",
                    "result_id", "response_code", "created_at", "locked_until", "expires_at")
    list_filter = ("operation", "status", "tenant")
    search_fields = ("idempotency_key", "result_id", "error_code")
    date_hierarchy = "created_at"
    readonly_fields = [f.name for f in IdempotencyRecord._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
