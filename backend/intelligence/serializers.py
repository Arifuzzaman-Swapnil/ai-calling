"""Read serializers for the lead-intelligence dashboard (roadmap P4-01…P4-06).

Deliberately read-shaped: writes go through `intelligence.services.facts`, never through a
serializer's `.save()`, because every fact write has to emit a timeline event and an audit
entry with old and new values. A ModelSerializer that could write LeadFact would be a second
write path with none of those guarantees.
"""
from rest_framework import serializers

from crm.models import Campaign
from intelligence.models import LeadFact, LeadMemoryEvent, MemoryReviewItem


class LeadFactSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField()
    source_call_id = serializers.IntegerField(read_only=True)
    superseded_by_id = serializers.IntegerField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)

    class Meta:
        model = LeadFact
        fields = [
            "id", "fact_key", "label", "category", "fact_value", "normalised_value",
            "knowledge_state", "source_type", "source_call_id", "evidence_text",
            "evidence_turn_id", "confidence", "explicitly_confirmed", "status",
            "superseded_by_id", "is_active", "first_seen_at", "last_confirmed_at",
            "created_at", "updated_at",
        ]
        read_only_fields = fields

    def get_label(self, obj):
        from intelligence.services.retrieval import _fact_label

        return _fact_label(obj.fact_key)


class LeadMemoryEventSerializer(serializers.ModelSerializer):
    call_id = serializers.IntegerField(read_only=True)
    fact_id = serializers.IntegerField(read_only=True)
    appointment_id = serializers.IntegerField(read_only=True)
    actor = serializers.SerializerMethodField()

    class Meta:
        model = LeadMemoryEvent
        fields = ["id", "event_type", "summary", "payload", "source_type", "call_id",
                  "fact_id", "appointment_id", "actor", "occurred_at", "created_at"]
        read_only_fields = fields

    def get_actor(self, obj):
        return obj.actor.email if obj.actor_id else None


class MemoryReviewItemSerializer(serializers.ModelSerializer):
    lead = serializers.SerializerMethodField()
    conflicting = serializers.SerializerMethodField()
    source_call_id = serializers.IntegerField(read_only=True)
    resolved_by = serializers.SerializerMethodField()

    class Meta:
        model = MemoryReviewItem
        fields = ["id", "kind", "status", "lead", "proposed", "conflicting",
                  "source_call_id", "evidence_text", "confidence", "resolution_note",
                  "resolved_by", "resolved_at", "created_at"]
        read_only_fields = fields

    def get_lead(self, obj):
        lead = obj.lead
        return {"id": lead.id, "name": lead.full_name or "(no name)", "phone": lead.phone}

    def get_conflicting(self, obj):
        """The value currently on file that the proposal disagrees with — without it the
        reviewer cannot actually adjudicate anything."""
        fact = obj.conflicting_fact
        if fact is None:
            return None
        return {
            "id": fact.id,
            "fact_key": fact.fact_key,
            "value": fact.fact_value or fact.normalised_value,
            "explicitly_confirmed": fact.explicitly_confirmed,
            "confidence": fact.confidence,
            "evidence_text": fact.evidence_text,
            "source_call_id": fact.source_call_id,
        }

    def get_resolved_by(self, obj):
        return obj.resolved_by.email if obj.resolved_by_id else None


class CampaignSerializer(serializers.ModelSerializer):
    lead_count = serializers.SerializerMethodField()

    class Meta:
        model = Campaign
        fields = ["id", "name", "description", "trigger_event", "is_active", "lead_count",
                  "created_at", "updated_at"]
        read_only_fields = ["id", "lead_count", "created_at", "updated_at"]

    def get_lead_count(self, obj):
        return getattr(obj, "lead_count", None)

    def validate_name(self, value):
        """Reject a duplicate name here rather than letting the DB constraint raise.

        `uniq_campaign_name_per_tenant` would otherwise surface as an unhandled
        IntegrityError → a 500 and "Something went wrong on our side", for the entirely
        ordinary user action of reusing a name. DRF's own UniqueTogetherValidator can't do
        this: `tenant` is set in `perform_create`, so it isn't in the incoming data.
        """
        name = (value or "").strip()
        if not name:
            raise serializers.ValidationError("A campaign name is required.")
        tenant = self.context["request"]._tenant if hasattr(
            self.context["request"], "_tenant") else None
        if tenant is None:
            from tenants.utils import require_tenant

            tenant = require_tenant(self.context["request"])
        clash = Campaign.objects.filter(tenant=tenant, name__iexact=name)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                f"A campaign called “{name}” already exists.")
        return name
