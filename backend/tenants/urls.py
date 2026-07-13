from django.urls import path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from tenants import admin_views, auth_views, config_views, kb_views, sheets_views, test_views, team_views, onboarding_views, template_views, campaign_views, prompt_views

urlpatterns = [
    path("auth/signup", auth_views.signup, name="signup"),
    path("auth/login", TokenObtainPairView.as_view(), name="login"),
    path("auth/token", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh", TokenRefreshView.as_view(), name="token_refresh"),
    path("auth/impersonate", auth_views.impersonate, name="impersonate"),
    path("auth/me", auth_views.me, name="me"),

    # Per-tenant Settings (Part P2-2)
    path("settings/agent", config_views.agent_settings, name="settings-agent"),
    path("settings/voices", config_views.voices, name="settings-voices"),
    path("settings/telephony", config_views.telephony_settings, name="settings-telephony"),
    path("settings/telephony/test", config_views.telephony_test, name="settings-telephony-test"),
    path("settings/scheduling", config_views.scheduling_settings, name="settings-scheduling"),
    path("settings/google", config_views.google_settings, name="settings-google"),
    path("settings/google/test", config_views.google_test, name="settings-google-test"),
    path("settings/apply-template", config_views.apply_template, name="settings-apply-template"),

    # Per-tenant Google Sheet lead sources (auto-polled by the scheduler)
    path("settings/sheets", sheets_views.sheets, name="sheets"),
    path("settings/sheets/<int:pk>", sheets_views.sheet_delete, name="sheet-delete"),
    path("settings/sheets/<int:pk>/sync", sheets_views.sheet_sync, name="sheet-sync"),

    # Per-tenant knowledge base (Part P3-3)
    path("settings/knowledge", kb_views.knowledge, name="kb-list"),
    path("settings/knowledge/rebuild", kb_views.knowledge_rebuild, name="kb-rebuild"),
    path("settings/knowledge/test", kb_views.knowledge_test, name="kb-test"),
    path("settings/knowledge/<int:pk>", kb_views.knowledge_delete, name="kb-delete"),

    # In-browser "Test your agent" (Part P3-4)
    path("agent/test/start", test_views.test_start, name="test-start"),
    path("agent/test/turn", test_views.test_turn, name="test-turn"),
    path("agent/test/end", test_views.test_end, name="test-end"),

    # Platform admin (Part P4-5) — staff only
    path("admin/tenants", admin_views.tenants_list, name="admin-tenants"),
    path("admin/tenants/<int:pk>", admin_views.tenant_detail, name="admin-tenant"),
    path("admin/tenants/<int:pk>/suspend", admin_views.tenant_suspend, name="admin-tenant-suspend"),
    path("admin/audit", admin_views.audit_feed, name="admin-audit"),
    path("admin/openai-key", admin_views.openai_key, name="admin-openai-key"),
    
    # Team & RBAC (Phase 3)
    path("team/invites", team_views.generate_invite, name="team-generate-invite"),
    path("team/invites/accept", team_views.accept_invite, name="team-accept-invite"),
    path("team/members", team_views.list_members, name="team-list-members"),
    
    # Onboarding
    path("onboarding/wizard", onboarding_views.submit_wizard, name="onboarding-wizard"),
    
    # Templates
    path("settings/templates", template_views.MessageTemplateListCreate.as_view(), name="template-list"),
    path("settings/templates/<int:pk>", template_views.MessageTemplateDetail.as_view(), name="template-detail"),
    path("settings/templates/preview", template_views.preview_template, name="template-preview"),
    path("settings/templates/test", template_views.test_send_template, name="template-test"),
    
    # Prompt versioning + A/B (admin only)
    path("settings/prompts", prompt_views.AgentPromptListCreate.as_view(), name="prompts"),
    path("settings/prompts/report", prompt_views.prompt_report, name="prompt-report"),
    path("settings/prompts/<int:pk>", prompt_views.AgentPromptDetail.as_view(), name="prompt-detail"),
    path("settings/prompts/<int:pk>/activate", prompt_views.activate_prompt, name="prompt-activate"),
    path("settings/prompts/<int:pk>/deactivate", prompt_views.deactivate_prompt, name="prompt-deactivate"),

    # Campaigns
    path("settings/campaigns", campaign_views.CampaignListCreate.as_view(), name="campaign-list"),
    path("settings/campaigns/<int:pk>", campaign_views.CampaignDetail.as_view(), name="campaign-detail"),
    path("settings/campaigns/steps", campaign_views.CampaignStepListCreate.as_view(), name="campaign-step-list"),
    path("settings/campaigns/steps/<int:pk>", campaign_views.CampaignStepDetail.as_view(), name="campaign-step-detail"),
]
