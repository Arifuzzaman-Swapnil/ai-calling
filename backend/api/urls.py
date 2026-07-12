from django.urls import path

from api import auth, views, billing, dashboard_views, log_views

urlpatterns = [
    path("health", views.health, name="health"),

    # ── Retell / intake (write) ──
    path("leads/intake", views.leads_intake, name="leads-intake"),
    path("calls/start", views.calls_start, name="calls-start"),
    path("webhooks/retell", views.retell_webhook, name="retell-webhook"),

    # ── Billing ──
    path("billing/checkout", billing.checkout_session),
    path("billing/portal", billing.customer_portal),
    path("webhooks/stripe", billing.stripe_webhook),

    path("functions/check-availability", views.fn_check_availability, name="fn-check-availability"),
    path("functions/book-appointment", views.fn_book_appointment, name="fn-book-appointment"),
    path("functions/appointment-booking", views.fn_appointment_booking, name="fn-appointment-booking"),
    path("functions/send-notification", views.fn_send_notification, name="fn-send-notification"),
    path("functions/log-callback", views.fn_log_callback, name="fn-log-callback"),
    path("functions/mark-dnc", views.fn_mark_dnc, name="fn-mark-dnc"),
    path("messages/send", views.messages_send, name="messages-send"),

    # ── Frontend read / action API (Part C-1) ──
    path("leads", views.LeadListView.as_view(), name="leads-list"),
    # Bin (admin-only) — declared before <int:pk> for clarity (the int converter won't match "bin").
    path("leads/bin", views.LeadBinView.as_view(), name="leads-bin"),
    path("leads/bin/<int:pk>/restore", views.lead_restore, name="lead-restore"),
    path("leads/bin/<int:pk>", views.lead_purge, name="lead-purge"),
    path("leads/<int:pk>", views.LeadDetailView.as_view(), name="lead-detail"),  # GET/PATCH/DELETE
    path("leads/<int:pk>/call", views.lead_call, name="lead-call"),
    path("leads/<int:pk>/dnc", views.lead_dnc, name="lead-dnc"),
    path("leads/<int:pk>/script", views.lead_script, name="lead-script"),
    path("leads/<int:pk>/script/generate", views.lead_script_generate, name="lead-script-generate"),
    path("leads/<int:pk>/message", views.lead_send_message, name="lead-message"),
    path("appointments", views.AppointmentListCreateView.as_view(), name="appointments"),
    path("availability", views.availability, name="availability"),
    path("metrics", views.metrics, name="metrics"),
    path("metrics/funnel", dashboard_views.funnel_metrics, name="funnel-metrics"),
    path("calls/live", dashboard_views.live_calls, name="live-calls"),
    path("calls/<int:call_id>/recording", log_views.call_recording, name="call-recording"),
    path("exports", dashboard_views.export_csv, name="exports"),

    # ── Logs viewer (system errors / audit activity / call events) ──
    path("logs/system", log_views.system_logs, name="logs-system"),
    path("logs/activity", log_views.activity_logs, name="logs-activity"),
    path("logs/calls", log_views.call_logs, name="logs-calls"),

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
