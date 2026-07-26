"""Lead-intelligence routes (roadmap Phase 4). Mounted under /api/ by api/urls.py."""
from django.urls import path

from intelligence import note_views, question_views, views

urlpatterns = [
    # ── custom AI questions (P4-09, P4-11) ──
    path("settings/questions", question_views.QuestionListCreate.as_view(), name="questions"),
    path("settings/questions/reorder", question_views.question_reorder,
         name="question-reorder"),
    path("settings/questions/preview", question_views.question_preview,
         name="question-preview"),
    path("settings/questions/<int:pk>", question_views.QuestionDetail.as_view(),
         name="question-detail"),
    path("settings/questions/<int:pk>/restore", question_views.question_restore,
         name="question-restore"),
    path("settings/questions/<int:pk>/revisions", question_views.question_revisions,
         name="question-revisions"),

    path("settings/question-sets", question_views.QuestionSetListCreate.as_view(),
         name="question-sets"),
    path("settings/question-sets/<int:pk>", question_views.QuestionSetDetail.as_view(),
         name="question-set-detail"),
    path("settings/question-sets/<int:pk>/items", question_views.question_set_items,
         name="question-set-items"),
    path("settings/question-sets/<int:pk>/duplicate", question_views.question_set_duplicate,
         name="question-set-duplicate"),
    path("settings/question-sets/<int:pk>/activate", question_views.question_set_activate,
         name="question-set-activate"),

    # ── collected answers (P4-15, P4-16) ──
    path("leads/<int:pk>/answers", question_views.lead_answers, name="lead-answers"),
    path("leads/<int:pk>/answers/<int:answer_id>", question_views.lead_answer_detail,
         name="lead-answer-detail"),
    path("calls/<int:pk>/questions", question_views.call_questions, name="call-questions"),

    # ── notes, briefs, analytics (P4-17, P4-19, P4-21) ──
    path("calls/<int:pk>/note", note_views.call_note, name="call-note"),
    path("appointments/<int:pk>/brief", note_views.appointment_brief,
         name="appointment-brief"),
    path("metrics/questions", note_views.question_metrics, name="question-metrics"),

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
