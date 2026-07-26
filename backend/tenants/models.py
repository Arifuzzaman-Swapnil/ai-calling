"""
Multi-tenant SaaS models (Part P). A Tenant = one customer/business with its own agent
config, knowledge base, Twilio creds, Google Sheet, and isolated CRM data.

Every business model in crm.models gets a `tenant` FK (Part P1-2b); these models hold the
per-tenant configuration that used to live in global settings.* dicts.
"""
import uuid

from django.conf import settings
from django.db import models

from tenants.fields import EncryptedTextField


class Tenant(models.Model):
    """One customer account / workspace. Owns all their leads, calls, KB, config."""

    class Status(models.TextChoices):
        TRIAL = "trial", "Trial"
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"

    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="owned_tenant"
    )
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=80, unique=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.TRIAL)
    # Agency / reseller: an agency tenant can own sub-account tenants (white-label).
    is_agency = models.BooleanField(default=False)
    parent_agency = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="sub_accounts")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    @property
    def is_active(self):
        return self.status != self.Status.SUSPENDED


class TenantMembership(models.Model):
    """User ↔ Tenant link (one user → one tenant for now; enables team/RBAC later)."""

    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        MEMBER = "member", "Member"

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.OWNER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("tenant", "user")
        # Deterministic .first() (Phase 2, 2H): tenant_for_user and the permission classes
        # resolve role via memberships.first() — without ordering, a multi-membership user's
        # resolved tenant/role was database-whim. Oldest membership wins.
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.user} @ {self.tenant} ({self.role})"


class TenantConfig(models.Model):
    """Per-tenant agent + voice + telephony + KB config (replaces global settings dicts)."""

    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="config")

    # Agent
    agent_name = models.CharField(max_length=120, default="Hailey")
    business_name = models.CharField(max_length=160, blank=True)
    agent_prompt = models.TextField(blank=True)
    welcome_greeting = models.CharField(max_length=500, blank=True)
    # Recording disclosure (Part P2.8): when set, spoken BEFORE the greeting on every call
    # (e.g. "This call may be recorded for quality purposes.") — per-tenant so each
    # business can meet its own jurisdiction's consent wording requirements.
    recording_disclosure = models.CharField(max_length=300, blank=True)
    # Onboarding-captured facts, ingested as top-priority KB so the agent is informed day one.
    business_facts = models.TextField(blank=True, default="")
    # Gate post-call AI QA scoring + deep lead extraction (uses OpenAI).
    enable_ai_scoring = models.BooleanField(
        default=True, help_text="Run post-call AI QA scoring + deep lead extraction (uses OpenAI).")

    # Branding & white-label (shown in the dashboard + emails).
    logo_url = models.URLField(blank=True)
    primary_color = models.CharField(max_length=7, default="#2563eb")
    email_footer = models.TextField(blank=True)
    custom_domain = models.CharField(max_length=120, blank=True)

    # Voice (Twilio ConversationRelay voice id)
    tts_voice = models.CharField(max_length=80, default="en-US-Journey-O")
    # Voice (Telnyx ConversationRelay voice id) — used when the tenant's active provider is Telnyx.
    telnyx_tts_voice = models.CharField(max_length=80, blank=True, default="Telnyx.NaturalHD.astra")
    # Languages the agent may offer/switch into (voice/languages.py keys, e.g. ["en","es","fr","zh"]).
    # Empty = the default set. Supported languages are spoken; the rest fall back to a human callback.
    enabled_languages = models.JSONField(default=list, blank=True)
    # Multi-brain runtime (Phase 1.5) — per-tenant reasoning-brain override. Blank = inherit the
    # platform default. A manual per-call choice still wins over this.
    brain_provider = models.CharField(max_length=16, blank=True, default="")   # ""|openai|gemini
    brain_model = models.CharField(max_length=60, blank=True, default="")

    # Telephony (per-tenant Twilio — encrypted at rest)
    twilio_account_sid = EncryptedTextField(blank=True, default="")
    twilio_auth_token = EncryptedTextField(blank=True, default="")
    twilio_from_number = models.CharField(max_length=32, blank=True)
    transfer_number = models.CharField(max_length=32, blank=True)

    # Telephony (per-tenant Telnyx — falls back to global settings.TELNYX when blank).
    # API key encrypted at rest; read via voice.tenancy.telnyx_creds().
    telnyx_api_key = EncryptedTextField(blank=True, default="")
    telnyx_from_number = models.CharField(max_length=32, blank=True)
    telnyx_texml_app_id = models.CharField(max_length=64, blank=True)
    telnyx_account_sid = models.CharField(max_length=64, blank=True)

    # Scheduling overrides (fall back to settings.SCHEDULING when blank) — Part P1.4
    timezone = models.CharField(max_length=64, default="America/New_York")
    open_hour = models.PositiveSmallIntegerField(null=True, blank=True)
    close_hour = models.PositiveSmallIntegerField(null=True, blank=True)
    # Working weekdays, Mon=0..Sun=6. Empty list = use settings.SCHEDULING's default (Mon-Fri).
    workdays = models.JSONField(default=list, blank=True)
    # Appointments start no earlier than this many days out. None = use SCHED_MIN_LEAD_DAYS.
    min_lead_days = models.PositiveSmallIntegerField(null=True, blank=True)
    # Nothing bookable beyond this many days out. None = a sane global default (90).
    max_booking_window_days = models.PositiveSmallIntegerField(null=True, blank=True)
    slot_step_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    # Minimum notice before a slot is offered at all (on top of min_lead_days' whole-day rule).
    buffer_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    # {event_type: minutes} overriding crm.services.scheduling's per-type defaults.
    event_durations = models.JSONField(default=dict, blank=True)
    # ["YYYY-MM-DD", ...] fully blocked regardless of workdays/hours.
    holidays = models.JSONField(default=list, blank=True)

    # Knowledge base
    kb_website_url = models.URLField(blank=True)
    kb_last_ingested = models.DateTimeField(null=True, blank=True)

    # Google OAuth app credentials (per-tenant; falls back to settings.GOOGLE_OAUTH env).
    # The tenant pastes their own Google Cloud OAuth client here from the Settings page.
    google_client_id = models.CharField(max_length=255, blank=True)
    google_client_secret = EncryptedTextField(blank=True, default="")

    # ── Phase 4 (P4-20): what happens when required questions are still unanswered at
    # booking time. Default ALLOW_MISSING deliberately preserves today's behaviour — the
    # agent has always been able to book without qualification data, and silently switching
    # tenants to a stricter policy would start refusing bookings they currently get.
    class RequiredQuestionPolicy(models.TextChoices):
        ALLOW_MISSING = "allow_missing", "Book anyway"
        BOOK_AND_NOTIFY = "book_and_notify", "Book, and flag it to the representative"
        SCHEDULE_FOLLOWUP = "schedule_followup", "Book, and schedule a follow-up to collect them"
        ASSIGN_TO_HUMAN = "assign_to_human", "Book, and assign completion to a person"
        REQUIRE_ANSWERS = "require_answers", "Don't book until they're answered"

    required_question_policy = models.CharField(
        max_length=24, choices=RequiredQuestionPolicy.choices,
        default=RequiredQuestionPolicy.ALLOW_MISSING,
    )
    #: Lets a supervisor book past REQUIRE_ANSWERS in a specific case. Without this the
    #: strict policy has no escape hatch, and a caller ready to book would be turned away
    #: because of a field nobody can fill in on the phone.
    allow_required_override = models.BooleanField(default=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Config<{self.tenant.name}>"

    @property
    def twilio_configured(self):
        return bool(self.twilio_account_sid and self.twilio_auth_token and self.twilio_from_number)

    @property
    def telnyx_configured(self):
        return bool(self.telnyx_api_key and self.telnyx_from_number and self.telnyx_texml_app_id)

    @property
    def google_configured(self):
        return bool(self.google_client_id and self.google_client_secret)


class KnowledgeSource(models.Model):
    """A per-tenant KB source (website URL, PDF, DOCX, markdown). Drives ingestion."""

    class Kind(models.TextChoices):
        WEBSITE = "website", "Website URL"
        PDF = "pdf", "PDF"
        DOCX = "docx", "DOCX"
        MARKDOWN = "markdown", "Markdown"
        TEXT = "text", "Pasted text"
        SCREENSHOT = "screenshot", "Screenshot"

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="kb_sources")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    url = models.URLField(blank=True)
    file = models.FileField(upload_to="kb/", blank=True, null=True)
    # Cached extracted/pasted text (raw pasted text, or a screenshot's vision transcription)
    # so a KB rebuild doesn't re-bill vision/OCR on every pass.
    content = models.TextField(blank=True, default="")
    title = models.CharField(max_length=255, blank=True)
    chunks = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=40, default="pending")  # pending/ingested/error
    # Upload integrity (Phase 2, 2D): sha256 + size captured at upload so corruption after a
    # storage migration/outage is detectable, matching CallLog.recording_sha256.
    file_sha256 = models.CharField(max_length=64, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_kind_display()}: {self.url or self.file}"


class TenantPhoneNumber(models.Model):
    """Maps an inbound Twilio number (E.164) → tenant, for inbound call routing."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="phone_numbers")
    e164 = models.CharField(max_length=32, unique=True, db_index=True)

    def __str__(self):
        return f"{self.e164} → {self.tenant.name}"


# Plan presets → monthly limits (None = unlimited). Used at signup + enforcement.
PLAN_LIMITS = {
    "free":    {"call_minutes": 60,    "sms": 50},
    "starter": {"call_minutes": 1000,  "sms": 2000},
    "pro":     {"call_minutes": 10000, "sms": 20000},
}


class Subscription(models.Model):
    """A tenant's plan + monthly usage limits (Part P4)."""

    class Plan(models.TextChoices):
        FREE = "free", "Free"
        STARTER = "starter", "Starter"
        PRO = "pro", "Pro"

    class Status(models.TextChoices):
        TRIALING = "trialing", "Trialing"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Past due"
        CANCELED = "canceled", "Canceled"

    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="subscription")
    plan = models.CharField(max_length=20, choices=Plan.choices, default=Plan.FREE)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TRIALING)
    # null = unlimited
    monthly_call_minutes = models.PositiveIntegerField(null=True, blank=True, default=60)
    monthly_sms = models.PositiveIntegerField(null=True, blank=True, default=50)
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    # Billing provider refs (kept for when Stripe is wired — Part P4b)
    stripe_customer_id = models.CharField(max_length=80, blank=True)
    stripe_subscription_id = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.tenant.name} · {self.get_plan_display()}"

    def apply_plan(self, plan: str):
        limits = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])
        self.plan = plan
        self.monthly_call_minutes = limits["call_minutes"]
        self.monthly_sms = limits["sms"]


class UsageRecord(models.Model):
    """A metered usage event for billing/analytics (Part P4)."""

    class Kind(models.TextChoices):
        CALL = "call", "Call"
        CALL_MINUTES = "call_minutes", "Call minutes"
        SMS = "sms", "SMS"
        EMAIL = "email", "Email"
        LLM_TOKENS = "llm_tokens", "LLM tokens"
        EMBEDDING_TOKENS = "embedding_tokens", "Embedding tokens"

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="usage")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    quantity = models.FloatField(default=0)
    call_log = models.ForeignKey(
        "crm.CallLog", on_delete=models.SET_NULL, null=True, blank=True, related_name="usage"
    )
    # Stable external reference for idempotent metering (Phase 2, 2B / finding #4): one usage
    # event per (tenant, kind, external_ref) so a retried save_call / re-dial can't double-count
    # minutes/calls and corrupt the quota. Blank for accumulating kinds (llm_tokens) — those stay
    # additive and are excluded from the uniqueness constraint below.
    external_ref = models.CharField(max_length=200, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "kind", "created_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "kind", "external_ref"],
                condition=~models.Q(external_ref=""),
                name="uniq_usage_external_ref",
            ),
            # Billing sanity (Phase 2, 2B constraint audit): a metered quantity can never be
            # negative — a bug can't silently refund/corrupt quota accounting.
            models.CheckConstraint(check=models.Q(quantity__gte=0),
                                   name="usage_quantity_non_negative"),
        ]

    def __str__(self):
        return f"{self.tenant_id} {self.kind} {self.quantity}"


class FeatureFlag(models.Model):
    """A server-enforced feature flag / kill switch row (Phase 2, 2G).

    Scopes: tenant=NULL & user=NULL → global/platform; tenant set → that tenant; user set →
    that user (rare). environment="" applies to all environments, else only when it matches
    settings.ENVIRONMENT. rollout_percent (0-100) gates an enabled flag to a stable hash
    bucket. Resolution precedence lives in tenants/flags.py:
    platform emergency stop → environment → provider/global key → tenant → user → rollout →
    default. Flag WRITES are audited (flags.set_flag → AuditLog). The special key
    "emergency_stop" (global, enabled=True) turns every gated surface off at once.
    Compliance gates (consent/DNC/quota) remain the innermost always-on layer — flags add
    kills, they can never bypass those. (A future per-agent scope is a placeholder only.)"""

    key = models.CharField(max_length=60, db_index=True)
    tenant = models.ForeignKey(Tenant, null=True, blank=True, on_delete=models.CASCADE,
                               related_name="feature_flags")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.CASCADE, related_name="feature_flags")
    environment = models.CharField(max_length=20, blank=True)  # "" = every environment
    enabled = models.BooleanField(default=True)
    rollout_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Who last flipped this (Phase 3, P3-02). A column, not an audit-feed join: the audit
    # index is keyed on the flag KEY, so a key with several scoped rows would attribute the
    # most recent change to any of them.
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL,
                                   related_name="feature_flag_changes")

    class Meta:
        indexes = [models.Index(fields=["key", "tenant"])]

    def __str__(self):
        scope = self.tenant.slug if self.tenant_id else ("user:" + str(self.user_id) if self.user_id else "global")
        return f"Flag<{self.key} {scope} {'on' if self.enabled else 'OFF'}>"


class AuditLog(models.Model):
    """Append-only record of security-relevant actions (Part P4)."""
    tenant = models.ForeignKey(
        Tenant, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_logs"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    action = models.CharField(max_length=60, db_index=True)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.CharField(max_length=40, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    # Phase 3, P3-06. Without this the audit trail cannot be joined to SystemLog or CallLog,
    # and "follow one call across Django, the relay and Celery" is unimplementable — an audit
    # row is often the only evidence that a tool call happened at all.
    correlation_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.action} by {self.actor_id} @ {self.created_at:%Y-%m-%d %H:%M}"


class SystemLog(models.Model):
    """Persisted application log records (WARNING+ by default) captured from Python logging
    via tenants.log_handler.DBLogHandler, so operators can see errors/warnings in-app.
    Tenant is best-effort: request-scoped logs carry the request's tenant; background/relay
    logs have tenant=None (visible only to platform admins)."""

    class Level(models.TextChoices):
        DEBUG = "DEBUG", "Debug"
        INFO = "INFO", "Info"
        WARNING = "WARNING", "Warning"
        ERROR = "ERROR", "Error"
        CRITICAL = "CRITICAL", "Critical"

    tenant = models.ForeignKey(
        Tenant, on_delete=models.SET_NULL, null=True, blank=True, related_name="system_logs"
    )
    level = models.CharField(max_length=10, choices=Level.choices, db_index=True)
    logger_name = models.CharField(max_length=120, blank=True)
    message = models.TextField()
    traceback = models.TextField(blank=True)
    module = models.CharField(max_length=120, blank=True)
    func = models.CharField(max_length=120, blank=True)
    line = models.PositiveIntegerField(null=True, blank=True)
    # Correlation id (Phase 2, 2K): ties a persisted log row to the request/task trail. Written by
    # tenants.log_handler.DBLogHandler; forward-only — historical rows simply carry "".
    correlation_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    # api.errors.ErrorCategory, from a logging `extra` (Phase 3, P3-06). A stored column so
    # the Logs page can filter by failure KIND; deriving it by regex over `message` would be
    # unindexable and would break the moment a message is reworded.
    error_category = models.CharField(max_length=40, blank=True, default="", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["level", "-created_at"])]

    def __str__(self):
        return f"[{self.level}] {self.logger_name}: {self.message[:60]}"


class PlatformSetting(models.Model):
    """Singleton platform-wide config (admin-set). Holds the GLOBAL OpenAI key."""
    openai_api_key = EncryptedTextField(blank=True, default="")
    openai_model = models.CharField(max_length=60, default="gpt-4o-mini")
    embed_model = models.CharField(max_length=60, default="text-embedding-3-small")
    # Multi-brain runtime (Phase 1.5) — the system-default reasoning brain + Gemini credentials.
    # OpenAI stays the default; Gemini only becomes selectable once a key is set here.
    default_brain_provider = models.CharField(max_length=16, default="openai")  # openai | gemini
    gemini_api_key = EncryptedTextField(blank=True, default="")
    gemini_model = models.CharField(max_length=60, default="gemini-3.5-flash")
    default_voice_runtime = models.CharField(max_length=20, default="carrier_text")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "Platform settings"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class VoiceSample(models.Model):
    """A pre-recorded real-carrier audio sample for one curated TTS voice (Settings voice
    preview). Global, not per-tenant — generated once via `generate_voice_samples` by placing
    a short real Twilio/Telnyx call and recording it, so the preview is byte-identical to what
    callers actually hear (not an approximation from an unrelated TTS engine)."""

    class Provider(models.TextChoices):
        TWILIO = "twilio", "Twilio"
        TELNYX = "telnyx", "Telnyx"

    provider = models.CharField(max_length=16, choices=Provider.choices)
    voice_id = models.CharField(max_length=80)
    audio_file = models.FileField(upload_to="voice_samples/", blank=True)
    sample_text = models.TextField(blank=True)
    generated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "voice_id"], name="uniq_voice_sample"),
        ]

    def __str__(self):
        return f"VoiceSample<{self.provider}:{self.voice_id}>"


# ─────────────── merge-recovery Wave 3: team invites + outbound webhooks ───────────────

class TenantInvite(models.Model):
    """Team invitation token — an owner/admin invites a member into a tenant with a role."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="invites")
    email = models.EmailField()
    role = models.CharField(max_length=10, choices=TenantMembership.Role.choices,
                            default=TenantMembership.Role.MEMBER)
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, related_name="sent_invites")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Invite {self.email} to {self.tenant.name}"


class TenantWebhook(models.Model):
    """External webhook endpoint to push events (call.completed, lead.created, quality alerts)
    to a tenant-configured URL, HMAC-signed with `secret`."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="webhooks")
    url = models.URLField(max_length=500)
    secret = EncryptedTextField(blank=True, default="", help_text="Used to sign webhook payloads")
    event_types = models.JSONField(default=list, help_text="e.g. ['call.completed', 'lead.created']")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.tenant.name} -> {self.url}"
