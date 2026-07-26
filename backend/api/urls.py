from django.urls import include, path

from api import (
    billing, dashboard_views, dead_letter_views, health_views, log_views, recording_views, views,
)

urlpatterns = [
    # Phase 4 — lead facts, memory timeline, review queue, campaigns. Kept in the
    # intelligence app's own urls.py so the Phase 4/5/6 route growth doesn't accrete here.
    path("", include("intelligence.urls")),

    path("health", views.health, name="health"),
    # Liveness / readiness / dependency split (Phase 2, 2K). /api/health stays the stable
    # liveness alias for existing probes.
    path("health/live", views.health_live, name="health-live"),
    path("health/ready", views.health_ready, name="health-ready"),
    path("health/dependencies", views.health_dependencies, name="health-dependencies"),
    path("health/workers", views.health_workers, name="health-workers"),
    # Operator health dashboard (Phase 3, P3-04). Staff-only, four-state, always 200 —
    # deliberately NOT folded into /health/dependencies, which anything may be polling and
    # which must not start performing the storage write this one does.
    path("health/overview", health_views.health_overview, name="health-overview"),

    # ── dead-letter queue (Phase 3, P3-05) — staff only ──
    path("admin/dead-letters", dead_letter_views.dead_letter_list, name="dead-letters"),
    path("admin/dead-letters/bulk", dead_letter_views.dead_letter_bulk, name="dead-letters-bulk"),
    path("admin/dead-letters/<int:pk>", dead_letter_views.dead_letter_detail, name="dead-letter-detail"),
    path("admin/dead-letters/<int:pk>/replay", dead_letter_views.dead_letter_replay, name="dead-letter-replay"),
    path("admin/dead-letters/<int:pk>/discard", dead_letter_views.dead_letter_discard, name="dead-letter-discard"),
    path("admin/dead-letters/<int:pk>/review", dead_letter_views.dead_letter_review, name="dead-letter-review"),
    path("meta", views.meta, name="meta"),  # release identity (Phase 2, 2M)

    # ── Retell / intake (write) ──
    path("leads/intake", views.leads_intake, name="leads-intake"),
    path("calls/start", views.calls_start, name="calls-start"),
    path("webhooks/retell", views.retell_webhook, name="retell-webhook"),
    path("webhooks/telnyx", views.telnyx_webhook, name="telnyx-webhook"),
    path("webhooks/sms-status/twilio", views.sms_status_webhook_twilio, name="sms-status-webhook-twilio"),
    path("webhooks/sms-status/telnyx", views.sms_status_webhook_telnyx, name="sms-status-webhook-telnyx"),
    path("webhooks/recording/twilio", views.recording_webhook_twilio, name="recording-webhook-twilio"),
    path("webhooks/recording/telnyx", views.recording_webhook_telnyx, name="recording-webhook-telnyx"),
    path("voice/sample-twiml", views.sample_twiml, name="voice-sample-twiml"),
    path("functions/check-availability", views.fn_check_availability, name="fn-check-availability"),
    path("functions/book-appointment", views.fn_book_appointment, name="fn-book-appointment"),
    path("functions/appointment-booking", views.fn_appointment_booking, name="fn-appointment-booking"),
    path("functions/send-notification", views.fn_send_notification, name="fn-send-notification"),
    path("functions/log-callback", views.fn_log_callback, name="fn-log-callback"),
    path("functions/mark-dnc", views.fn_mark_dnc, name="fn-mark-dnc"),
    path("messages/send", views.messages_send, name="messages-send"),

    # ── Frontend read / action API (Part C-1) ──
    path("leads", views.LeadListView.as_view(), name="leads-list"),
    path("leads/<int:pk>", views.LeadDetailView.as_view(), name="lead-detail"),
    path("leads/<int:pk>/restore", views.lead_restore, name="lead-restore"),
    path("leads/<int:pk>/purge", views.lead_purge, name="lead-purge"),
    path("leads/<int:pk>/call", views.lead_call, name="lead-call"),
    path("leads/<int:pk>/dnc", views.lead_dnc, name="lead-dnc"),
    path("leads/<int:pk>/script", views.lead_script, name="lead-script"),
    path("leads/<int:pk>/script/generate", views.lead_script_generate, name="lead-script-generate"),
    path("leads/<int:pk>/message", views.lead_send_message, name="lead-message"),
    path("calls/<int:pk>/recording", views.call_recording, name="call-recording"),
    # Phase 3, P3-07. Both POST: a DELETE verb on the streaming GET above would mix a media
    # stream with a destructive action, and some proxies strip DELETE bodies — which would
    # silently drop the typed confirmation.
    path("calls/<int:pk>/recording/retry", recording_views.recording_retry,
         name="call-recording-retry"),
    path("calls/<int:pk>/recording/delete", recording_views.recording_delete,
         name="call-recording-delete"),

    # ── in-app logs viewer (system / activity / calls) ──
    path("logs/system", log_views.system_logs, name="logs-system"),
    path("logs/activity", log_views.activity_logs, name="logs-activity"),
    path("logs/calls", log_views.call_logs, name="logs-calls"),
    # Phase 3, P3-06: cross-service call trace + filtered CSV export.
    path("logs/calls/<int:pk>/timeline", log_views.call_timeline, name="logs-call-timeline"),
    path("logs/export", log_views.export_logs, name="logs-export"),

    # ── dashboards: live calls, conversion funnel, CSV export ──
    path("calls/live", dashboard_views.live_calls, name="live-calls"),
    path("metrics/funnel", dashboard_views.funnel_metrics, name="funnel-metrics"),
    path("metrics/by-brain", dashboard_views.metrics_by_brain, name="metrics-by-brain"),
    path("exports", dashboard_views.export_csv, name="exports"),

    # ── Stripe billing (refuses cleanly when STRIPE_SECRET_KEY is unset) ──
    path("billing/checkout", billing.checkout_session, name="billing-checkout"),
    path("billing/portal", billing.customer_portal, name="billing-portal"),
    path("webhooks/stripe", billing.stripe_webhook, name="stripe-webhook"),

    path("appointments", views.AppointmentListCreateView.as_view(), name="appointments"),
    path("availability", views.availability, name="availability"),
    path("metrics", views.metrics, name="metrics"),

    # ── calendar: tasks, day-off, unified feed (Part C-2) ──
    path("calendar", views.calendar_feed, name="calendar-feed"),
    path("tasks", views.TaskListCreateView.as_view(), name="tasks"),
    path("tasks/<int:pk>", views.TaskDetailView.as_view(), name="task-detail"),
    path("timeoff", views.TimeOffListCreateView.as_view(), name="timeoff"),
    path("timeoff/<int:pk>", views.TimeOffDetailView.as_view(), name="timeoff-detail"),

    # ── Google Calendar (read-only import) ──
    path("integrations/google/status", views.google_status, name="google-status"),
    path("integrations/google/connect", views.google_connect, name="google-connect"),
    path("integrations/google/callback", views.google_callback, name="google-callback"),
    path("integrations/google/sync", views.google_sync, name="google-sync"),
    path("integrations/google/disconnect", views.google_disconnect, name="google-disconnect"),

    # ── self-serve reschedule / cancel (public, token-gated) ──
    path("appointments/manage/<uuid:token>", views.manage_detail, name="manage-detail"),
    path("appointments/manage/<uuid:token>/verify", views.manage_verify, name="manage-verify"),
    path("appointments/manage/<uuid:token>/slots", views.manage_slots, name="manage-slots"),
    path("appointments/manage/<uuid:token>/reschedule", views.manage_reschedule, name="manage-reschedule"),
    path("appointments/manage/<uuid:token>/cancel", views.manage_cancel, name="manage-cancel"),
]
