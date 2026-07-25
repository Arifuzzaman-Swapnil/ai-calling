from django.apps import AppConfig


class IntelligenceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "intelligence"
    verbose_name = "Lead intelligence"

    def ready(self):
        # Snapshot maintenance (P4-03/P4-04) is signal-driven so it covers every write path
        # — web intake, Sheets import, mid-call creation, the dashboard, all three booking
        # paths — rather than only the ones someone remembered to instrument.
        from intelligence import signals  # noqa: F401
