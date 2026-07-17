from django.urls import path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from tenants import admin_views, auth_views, config_views, kb_views, sandbox_views, sheets_views

urlpatterns = [
    path("auth/signup", auth_views.signup, name="signup"),
    path("auth/login", TokenObtainPairView.as_view(), name="login"),       # {username,password} -> {access,refresh}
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

    # Platform admin (Part P4-5) — staff only
    path("admin/tenants", admin_views.tenants_list, name="admin-tenants"),
    path("admin/tenants/<int:pk>", admin_views.tenant_detail, name="admin-tenant"),
    path("admin/tenants/<int:pk>/suspend", admin_views.tenant_suspend, name="admin-tenant-suspend"),
    path("admin/audit", admin_views.audit_feed, name="admin-audit"),
    path("admin/openai-key", admin_views.openai_key, name="admin-openai-key"),
]
