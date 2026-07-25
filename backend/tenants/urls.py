from django.urls import path
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from tenants import (
    admin_views, auth_views, config_views, kb_views, onboarding_views, prompt_views,
    sandbox_views, sheets_views, team_views, template_views,
)


class ThrottledLoginView(TokenObtainPairView):
    """Login with a dedicated brute-force throttle (Phase 2, 2J) — previously only the
    generic anon 60/min applied to credential guessing."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

urlpatterns = [
    path("auth/signup", auth_views.signup, name="signup"),
    path("auth/login", ThrottledLoginView.as_view(), name="login"),        # {username,password} -> {access,refresh}
    path("auth/refresh", TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/me", auth_views.me, name="me"),

    # Per-tenant Settings (Part P2-2)
    path("settings/agent", config_views.agent_settings, name="settings-agent"),
    path("settings/voices", config_views.voices, name="settings-voices"),
    path("settings/voices/<str:provider>/<str:voice_id>/sample", config_views.voice_sample, name="settings-voice-sample"),
    path("settings/telephony", config_views.telephony_settings, name="settings-telephony"),
    path("settings/scheduling", config_views.scheduling_settings, name="settings-scheduling"),
    path("settings/google", config_views.google_settings, name="settings-google"),

    # Per-tenant Google Sheet lead sources (auto-polled by the scheduler)
    path("settings/sheets", sheets_views.sheets, name="sheets"),
    path("settings/sheets/<int:pk>", sheets_views.sheet_delete, name="sheet-delete"),
    path("settings/sheets/<int:pk>/sync", sheets_views.sheet_sync, name="sheet-sync"),

    # Per-tenant knowledge base (Part P3-3)
    path("settings/knowledge", kb_views.knowledge, name="kb-list"),
    path("settings/knowledge/rebuild", kb_views.knowledge_rebuild, name="kb-rebuild"),
    path("settings/knowledge/<int:pk>", kb_views.knowledge_delete, name="kb-delete"),

    # In-browser "Test your agent" (Part P3-4) — sandbox_views, NOT tests (renamed from
    # test_views.py, which collided with Django's test*.py test-discovery glob).
    path("agent/test/start", sandbox_views.test_start, name="test-start"),
    path("agent/test/turn", sandbox_views.test_turn, name="test-turn"),
    path("agent/test/end", sandbox_views.test_end, name="test-end"),

    # Prompt versioning + A/B (tenant admin only)
    path("prompts", prompt_views.AgentPromptListCreate.as_view(), name="prompts"),
    path("prompts/report", prompt_views.prompt_report, name="prompts-report"),
    path("prompts/<int:pk>", prompt_views.AgentPromptDetail.as_view(), name="prompt-detail"),
    path("prompts/<int:pk>/activate", prompt_views.activate_prompt, name="prompt-activate"),
    path("prompts/<int:pk>/deactivate", prompt_views.deactivate_prompt, name="prompt-deactivate"),

    # Team invites (tenant admin: invite → accept → list members)
    path("team/invite", team_views.generate_invite, name="team-invite"),
    path("team/invite/accept", team_views.accept_invite, name="team-invite-accept"),
    path("team/members", team_views.list_members, name="team-members"),

    # Message templates (tenant SMS/email templates — CRUD + preview + test-send)
    path("templates", template_views.MessageTemplateListCreate.as_view(), name="templates"),
    path("templates/preview", template_views.preview_template, name="template-preview"),
    path("templates/test-send", template_views.test_send_template, name="template-test-send"),
    path("templates/<int:pk>", template_views.MessageTemplateDetail.as_view(), name="template-detail"),

    # Platform admin (Part P4-5) — staff only
    path("admin/tenants", admin_views.tenants_list, name="admin-tenants"),
    path("admin/tenants/<int:pk>", admin_views.tenant_detail, name="admin-tenant"),
    path("admin/tenants/<int:pk>/suspend", admin_views.tenant_suspend, name="admin-tenant-suspend"),
    path("admin/audit", admin_views.audit_feed, name="admin-audit"),
    path("admin/openai-key", admin_views.openai_key, name="admin-openai-key"),
    # Feature flags / kill switches + per-number suppression (Phase 2, 2G).
    path("admin/flags", admin_views.feature_flags, name="admin-flags"),
    path("admin/suppress-number", admin_views.suppress_number, name="admin-suppress-number"),

    # ── merge-recovery Wave 3: prompt governance, message templates, team, onboarding ──
    path("settings/prompts", prompt_views.AgentPromptListCreate.as_view(), name="prompts"),
    path("settings/prompts/report", prompt_views.prompt_report, name="prompt-report"),
    path("settings/prompts/<int:pk>", prompt_views.AgentPromptDetail.as_view(), name="prompt-detail"),
    path("settings/prompts/<int:pk>/activate", prompt_views.activate_prompt, name="prompt-activate"),
    path("settings/prompts/<int:pk>/deactivate", prompt_views.deactivate_prompt, name="prompt-deactivate"),

    path("settings/templates", template_views.MessageTemplateListCreate.as_view(), name="template-list"),
    path("settings/templates/<int:pk>", template_views.MessageTemplateDetail.as_view(), name="template-detail"),
    path("settings/templates/preview", template_views.preview_template, name="template-preview"),
    path("settings/templates/test", template_views.test_send_template, name="template-test"),

    path("team/invites", team_views.generate_invite, name="team-generate-invite"),
    path("team/invites/accept", team_views.accept_invite, name="team-accept-invite"),
    path("team/members", team_views.list_members, name="team-list-members"),

    path("onboarding/wizard", onboarding_views.submit_wizard, name="onboarding-wizard"),
]
