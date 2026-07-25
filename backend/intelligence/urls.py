"""Lead-intelligence routes (roadmap Phase 4). Mounted under /api/ by api/urls.py."""
from django.urls import path

from intelligence import views

urlpatterns = [
    # ── lead memory (P4-01 … P4-04) ──
    path("leads/<int:pk>/facts", views.lead_facts, name="lead-facts"),
    path("leads/<int:pk>/facts/<int:fact_id>", views.lead_fact_detail, name="lead-fact-detail"),
    path("leads/<int:pk>/memory", views.lead_memory, name="lead-memory"),

    # ── review queue (P4-05 / P4-08) ──
    path("review-queue", views.review_queue, name="review-queue"),
    path("review-queue/<int:pk>/resolve", views.review_resolve, name="review-resolve"),

    # ── campaigns ──
    path("settings/campaigns", views.CampaignListCreate.as_view(), name="campaigns"),
    path("settings/campaigns/<int:pk>", views.CampaignDetail.as_view(), name="campaign-detail"),
]
