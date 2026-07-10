from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from rest_framework_simplejwt.views import TokenRefreshView
from django.contrib.auth import views as auth_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("tenants.urls")),
    path("api/", include("api.urls")),
    
    # Auth endpoints
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    
    # Password Reset (Django built-in views)
    path("api/password_reset/", auth_views.PasswordResetView.as_view(), name="password_reset"),
    path("api/password_reset/done/", auth_views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path("api/reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("api/reset/done/", auth_views.PasswordResetCompleteView.as_view(), name="password_reset_complete"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
