from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated
from tenants.utils import require_tenant
from crm.models import Campaign, CampaignStep, LeadEnrollment


class CampaignSerializer(serializers.ModelSerializer):
    class Meta:
        model = Campaign
        fields = ["id", "name", "description", "trigger_event", "is_active", "created_at"]


class CampaignListCreate(generics.ListCreateAPIView):
    serializer_class = CampaignSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return Campaign.objects.filter(tenant=require_tenant(self.request))
        
    def perform_create(self, serializer):
        serializer.save(tenant=require_tenant(self.request))


class CampaignDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CampaignSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return Campaign.objects.filter(tenant=require_tenant(self.request))


class CampaignStepSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignStep
        fields = ["id", "campaign", "name", "step_type", "config", "next_step_success", "next_step_failure", "is_start_node"]


class CampaignStepListCreate(generics.ListCreateAPIView):
    serializer_class = CampaignStepSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        campaign_id = self.request.query_params.get("campaign")
        qs = CampaignStep.objects.filter(campaign__tenant=require_tenant(self.request))
        if campaign_id:
            qs = qs.filter(campaign_id=campaign_id)
        return qs


class CampaignStepDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CampaignStepSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return CampaignStep.objects.filter(campaign__tenant=require_tenant(self.request))
