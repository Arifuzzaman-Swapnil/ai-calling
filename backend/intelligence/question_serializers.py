"""Serializers for the question builder and answer views (P4-09, P4-11, P4-15, P4-16)."""
from rest_framework import serializers

from intelligence.questions import (
    CHOICE_TYPES,
    AIQuestion,
    AIQuestionRevision,
    AnswerType,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import conditions


class AIQuestionSerializer(serializers.ModelSerializer):
    condition_summary = serializers.SerializerMethodField()
    answer_count = serializers.SerializerMethodField()
    set_count = serializers.SerializerMethodField()
    requires_readback = serializers.BooleanField(read_only=True)

    class Meta:
        model = AIQuestion
        fields = [
            "id", "title", "question_text", "spoken_variations", "internal_key",
            "answer_type", "answer_options", "validation_rules",
            "is_required", "is_active", "is_archived", "display_order",
            "campaign", "call_type", "service_interest", "appointment_type",
            "ask_on_inbound", "ask_on_outbound", "condition_rules", "condition_summary",
            # P4-10 staleness. Deliberately NOT in AIQuestion.VERSIONED_FIELDS: changing the
            # re-confirm window alters when we ask, never what the caller hears, so it must
            # not burn a version and invalidate the answer snapshots taken under the old one.
            "stale_after_days",
            "requires_readback", "answer_count", "set_count",
            "version", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "version", "created_at", "updated_at",
                            "condition_summary", "requires_readback",
                            "answer_count", "set_count"]

    def get_condition_summary(self, obj):
        return conditions.describe(obj.condition_rules)

    def get_answer_count(self, obj):
        return getattr(obj, "answer_count", None)

    def get_set_count(self, obj):
        return getattr(obj, "set_count", None)

    def validate_internal_key(self, value):
        """The key is a join target for condition rules and analytics, so it has to be a
        stable identifier rather than free text — and unique within the tenant."""
        import re

        key = (value or "").strip().lower().replace(" ", "_").replace("-", "_")
        if not key:
            raise serializers.ValidationError("A key is required.")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", key):
            raise serializers.ValidationError(
                "Use lowercase letters, numbers and underscores, starting with a letter.")
        tenant = self._tenant()
        clash = AIQuestion.objects.filter(tenant=tenant, internal_key=key)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f"The key “{key}” is already in use.")
        return key

    def validate_condition_rules(self, value):
        errors = conditions.validate_rules(value)
        if errors:
            raise serializers.ValidationError(errors)
        return value or {}

    def validate(self, attrs):
        """Cross-field checks the individual validators cannot see."""
        answer_type = attrs.get("answer_type",
                                getattr(self.instance, "answer_type", AnswerType.SHORT_TEXT))
        options = attrs.get("answer_options",
                            getattr(self.instance, "answer_options", None) or [])

        # A choice question with no options cannot be answered — the agent would offer an
        # empty list and every reply would fail to match.
        if answer_type in CHOICE_TYPES and not options:
            raise serializers.ValidationError(
                {"answer_options": "A choice question needs at least one option."})

        rules = attrs.get("validation_rules",
                          getattr(self.instance, "validation_rules", None) or {})
        low, high = rules.get("min"), rules.get("max")
        if isinstance(low, (int, float)) and isinstance(high, (int, float)) and low > high:
            raise serializers.ValidationError(
                {"validation_rules": "The minimum cannot be greater than the maximum."})

        if not attrs.get("ask_on_inbound", getattr(self.instance, "ask_on_inbound", True)) \
                and not attrs.get("ask_on_outbound",
                                  getattr(self.instance, "ask_on_outbound", True)):
            raise serializers.ValidationError(
                "A question switched off for both inbound and outbound calls is never asked.")
        return attrs

    def _tenant(self):
        request = self.context.get("request")
        if request is None:
            return None
        from tenants.utils import require_tenant

        return require_tenant(request)


class AIQuestionRevisionSerializer(serializers.ModelSerializer):
    created_by = serializers.SerializerMethodField()

    class Meta:
        model = AIQuestionRevision
        fields = ["id", "version", "title", "question_text", "spoken_variations",
                  "answer_type", "answer_options", "validation_rules", "is_required",
                  "condition_rules", "reason", "created_by", "created_at"]
        read_only_fields = fields

    def get_created_by(self, obj):
        return obj.created_by.email if obj.created_by_id else None


class QuestionSetItemSerializer(serializers.ModelSerializer):
    question = AIQuestionSerializer(read_only=True)
    is_required = serializers.BooleanField(read_only=True)

    class Meta:
        model = QuestionSetItem
        fields = ["id", "question", "display_order", "required_override", "is_required"]
        read_only_fields = ["id", "question", "is_required"]


class QuestionSetSerializer(serializers.ModelSerializer):
    items = QuestionSetItemSerializer(many=True, read_only=True)
    question_count = serializers.SerializerMethodField()
    usage_count = serializers.SerializerMethodField()

    class Meta:
        model = QuestionSet
        fields = ["id", "name", "kind", "description", "version", "is_active",
                  "campaign", "service_interest", "call_type", "direction",
                  # P4-11 "assignment to campaigns or agents" — matched against
                  # TenantConfig.agent_name by selection.active_set_for.
                  "agent_name",
                  "items", "question_count", "usage_count", "created_at", "updated_at"]
        read_only_fields = ["id", "version", "items", "question_count", "usage_count",
                            "created_at", "updated_at"]

    def get_question_count(self, obj):
        return obj.items.count()

    def get_usage_count(self, obj):
        return obj.usage_count

    def validate_name(self, value):
        name = (value or "").strip()
        if not name:
            raise serializers.ValidationError("A name is required.")
        from tenants.utils import require_tenant

        tenant = require_tenant(self.context["request"])
        clash = QuestionSet.objects.filter(tenant=tenant, name__iexact=name)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f"A set called “{name}” already exists.")
        return name


class CallQuestionAnswerSerializer(serializers.ModelSerializer):
    """Deliberately exposes the SNAPSHOT fields alongside the live question.

    `question_text_snapshot` is what was asked; `question.question_text` is what the question
    says today. Showing both is the only way a reviewer can tell that an answer looks odd
    because the question has since been reworded (P4-13).
    """
    question_key = serializers.CharField(source="question.internal_key", read_only=True)
    question_title = serializers.CharField(source="question.title", read_only=True)
    question_current_text = serializers.CharField(source="question.question_text",
                                                  read_only=True)
    answer_type = serializers.CharField(source="question.answer_type", read_only=True)
    is_required = serializers.BooleanField(source="question.is_required", read_only=True)
    question_set_name = serializers.SerializerMethodField()
    edited_by = serializers.SerializerMethodField()
    is_stale_wording = serializers.SerializerMethodField()
    related_appointment = serializers.SerializerMethodField()

    class Meta:
        model = CallQuestionAnswer
        fields = [
            "id", "question", "question_key", "question_title", "question_current_text",
            "question_version", "question_text_snapshot", "spoken_question",
            "is_stale_wording", "answer_type", "is_required",
            "raw_answer", "normalised_answer", "answer_status", "confidence",
            "evidence_text", "transcript_turn_id", "explicitly_confirmed",
            "include_in_memory", "internal_note", "edited_by", "edited_at",
            "call_log", "question_set", "question_set_name", "related_appointment",
            "answered_at", "created_at", "updated_at",
        ]
        read_only_fields = [f for f in fields
                            if f not in ("include_in_memory", "internal_note")]

    def get_question_set_name(self, obj):
        return obj.question_set.name if obj.question_set_id else None

    def get_edited_by(self, obj):
        return obj.edited_by.email if obj.edited_by_id else None

    def get_is_stale_wording(self, obj):
        """True when the question has been reworded since this answer was given."""
        return bool(obj.question_id and obj.question_version != obj.question.version)

    def get_related_appointment(self, obj):
        """The booking this answer's call produced, if any (P4-15).

        Keyed on the SOURCE CALL rather than the lead: "the appointment this answer fed into"
        is the useful link, and a lead with several bookings would otherwise attach an
        unrelated one to every answer.
        """
        if not obj.call_log_id:
            return None
        appointment = (obj.call_log.appointments_booked
                       .order_by("-created_at").first())
        if appointment is None:
            return None
        return {
            "id": appointment.id,
            "event_type": appointment.get_event_type_display(),
            "start_time": (appointment.start_time.isoformat()
                           if appointment.start_time else None),
            "status": appointment.status,
        }
