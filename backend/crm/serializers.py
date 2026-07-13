"""DRF serializers for inbound payloads and frontend read API."""
from rest_framework import serializers

from crm.models import (
    Appointment,
    CallLog,
    GoogleCalendarEvent,
    Lead,
    Message,
    ServiceInterest,
    Task,
    TimeOff,
)


class IntakeSerializer(serializers.Serializer):
    """Validates a website/CRM lead payload (spec §4, §14 POST /leads/intake)."""

    first_name = serializers.CharField(required=False, allow_blank=True, default="")
    last_name = serializers.CharField(required=False, allow_blank=True, default="")
    phone = serializers.CharField()
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    service_interest = serializers.ChoiceField(
        choices=ServiceInterest.choices, required=False, default=ServiceInterest.GENERAL
    )
    message = serializers.CharField(required=False, allow_blank=True, default="")
    lead_source = serializers.CharField(required=False, allow_blank=True, default="website_form")
    source_page = serializers.CharField(required=False, allow_blank=True, default="")
    property_id = serializers.CharField(required=False, allow_blank=True, default="")
    listing_url = serializers.CharField(required=False, allow_blank=True, default="")
    utm_source = serializers.CharField(required=False, allow_blank=True, default="")
    utm_campaign = serializers.CharField(required=False, allow_blank=True, default="")

    # consent (spec §17). Default False — we will NOT call without voice_consent.
    voice_consent = serializers.BooleanField(required=False, default=False)
    sms_consent = serializers.BooleanField(required=False, default=False)
    email_consent = serializers.BooleanField(required=False, default=False)

    # If True (and consent present), trigger the call immediately (spec §3).
    call_now = serializers.BooleanField(required=False, default=True)


class LeadSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Lead
        fields = (
            "id", "first_name", "last_name", "phone", "email",
            "service_interest", "status", "urgency_score", "disposition",
            "voice_consent", "sms_consent", "is_dnc", "created_at",
        )


# ─────────────────── read serializers (frontend) ───────────────────

class LeadListSerializer(serializers.ModelSerializer):
    """Row data for the leads table."""
    full_name = serializers.CharField(read_only=True)
    service_interest_display = serializers.CharField(source="get_service_interest_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Lead
        fields = (
            "id", "full_name", "first_name", "last_name", "phone", "email",
            "service_interest", "service_interest_display",
            "status", "status_display", "urgency_score", "disposition",
            "next_action", "is_dnc", "voice_consent", "sms_consent",
            "target_locations", "call_attempts", "created_at",
        )


class LeadEditSerializer(serializers.ModelSerializer):
    """Editable whitelist for the lead-edit form. EXCLUDES system/derived fields, `call_script`
    (its own PATCH endpoint) and `is_dnc` (only via lead_dnc + Consent audit) so a raw edit can
    never bypass those trails. Used with partial=True → every field optional."""
    class Meta:
        model = Lead
        fields = (
            "first_name", "last_name", "phone", "email",
            "service_interest", "message", "lead_source", "source_page",
            "property_id", "listing_url", "utm_source", "utm_campaign",
            "target_locations", "property_type", "budget_min", "budget_max",
            "timeline", "financing_status",
            "voice_consent", "sms_consent", "email_consent",
            "status", "urgency_score", "disposition", "next_action",
            "callback_datetime", "timezone",
        )


class LeadBinSerializer(LeadListSerializer):
    """Bin (trash) table row = the list row + who/when it was binned."""
    deleted_by_email = serializers.CharField(source="deleted_by.email", read_only=True)

    class Meta(LeadListSerializer.Meta):
        fields = LeadListSerializer.Meta.fields + ("deleted_at", "deleted_by_email")


class CallLogSerializer(serializers.ModelSerializer):
    disposition_display = serializers.CharField(source="get_disposition_display", read_only=True)
    analysis = serializers.SerializerMethodField()

    class Meta:
        model = CallLog
        fields = (
            "id", "retell_call_id", "provider", "call_type", "status", "disposition",
            "disposition_display", "summary", "transcript", "recording_url",
            "sentiment", "duration_seconds", "script", "created_at", "ended_at", "analysis",
        )

    def get_analysis(self, obj):
        """Post-call QA scores, if scoring ran for this call (enable_ai_scoring)."""
        try:
            a = obj.analysis
        except Exception:
            return None
        if a is None:
            return None
        return {
            "ai_score": a.ai_score,
            "hallucination_detected": a.hallucination_detected,
            "objection_handling_score": a.objection_handling_score,
            "improvement_suggestions": a.improvement_suggestions,
        }


class AppointmentSerializer(serializers.ModelSerializer):
    event_type_display = serializers.CharField(source="get_event_type_display", read_only=True)
    lead_name = serializers.CharField(source="lead.full_name", read_only=True)
    lead_phone = serializers.CharField(source="lead.phone", read_only=True)

    class Meta:
        model = Appointment
        fields = (
            "id", "lead", "lead_name", "lead_phone", "event_type", "event_type_display",
            "start_time", "timezone", "status", "notes", "meet_link", "is_test", "created_at",
        )


class MessageSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = Message
        fields = (
            "id", "channel", "kind", "kind_display", "destination",
            "body", "status", "created_at",
        )


class LeadDetailSerializer(serializers.ModelSerializer):
    """Full lead record with nested calls, appointments, and messages."""
    full_name = serializers.CharField(read_only=True)
    service_interest_display = serializers.CharField(source="get_service_interest_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    calls = CallLogSerializer(many=True, read_only=True)
    appointments = AppointmentSerializer(many=True, read_only=True)
    messages = MessageSerializer(many=True, read_only=True)

    class Meta:
        model = Lead
        fields = (
            "id", "full_name", "first_name", "last_name", "phone", "email",
            "service_interest", "service_interest_display", "message",
            "lead_source", "source_page", "property_id", "listing_url",
            "target_locations", "property_type", "budget_min", "budget_max",
            "timeline", "financing_status",
            "voice_consent", "sms_consent", "email_consent", "is_dnc",
            "status", "status_display", "urgency_score", "disposition",
            "next_action", "callback_datetime", "timezone", "call_attempts",
            "next_retry_at", "call_script", "call_script_updated_at",
            "created_at", "updated_at",
            "calls", "appointments", "messages",
        )


# ─────────────────────────── calendar serializers ───────────────────────────

class TaskSerializer(serializers.ModelSerializer):
    """Personal calendar task. `tenant`/`user` are set server-side, never from the client."""

    class Meta:
        model = Task
        fields = (
            "id", "title", "notes", "start", "end", "all_day",
            "is_done", "color", "created_at", "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate(self, attrs):
        start, end = attrs.get("start"), attrs.get("end")
        if start and end and end < start:
            raise serializers.ValidationError("end must be after start")
        return attrs


class TimeOffSerializer(serializers.ModelSerializer):
    """Day-off / vacation block. Blocks scheduling availability."""

    class Meta:
        model = TimeOff
        fields = ("id", "reason", "start", "end", "all_day", "created_at")
        read_only_fields = ("id", "created_at")

    def validate(self, attrs):
        start, end = attrs.get("start"), attrs.get("end")
        if start and end and end <= start:
            raise serializers.ValidationError("end must be after start")
        return attrs


class GoogleEventSerializer(serializers.ModelSerializer):
    """Read-only imported Google Calendar event."""

    class Meta:
        model = GoogleCalendarEvent
        fields = (
            "id", "google_event_id", "summary", "location", "html_link",
            "start", "end", "all_day", "status",
        )
