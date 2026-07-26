"""
CRM data model = system of record for leads, calls, appointments, messages.

Maps to the spec appendix §20 (CRM fields) and §12 (lead scoring / dispositions).
The Django admin built on these models IS the CRM dashboard (replaces Google Sheets).
"""
import uuid

from django.conf import settings
from django.db import models

from crm.utils.dedupe import phone_hash
from tenants.fields import EncryptedTextField


def _user_fk(related_name):
    """Per-user owner FK (calendar features §9 extension). Nullable for safe migration."""
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name=related_name, db_index=True,
    )


def _tenant_fk(related_name):
    """Multi-tenant owner FK (Part P). Nullable for safe migration; always set in code."""
    return models.ForeignKey(
        "tenants.Tenant", on_delete=models.CASCADE, null=True, blank=True,
        related_name=related_name, db_index=True,
    )


class TenantScopedQuerySet(models.QuerySet):
    """Tenant-aware query helper (Phase 2, 2H): `Model.objects.for_tenant(tenant)` is the
    standard scoping call for tenant-owned data — one greppable idiom instead of ~40
    hand-written `.filter(tenant=...)` sites, and FAIL-CLOSED: for_tenant(None) returns an
    empty queryset rather than silently going cross-tenant. Cross-tenant system access
    (schedulers, platform admin) stays explicit via the plain manager methods."""

    def for_tenant(self, tenant):
        if tenant is None:
            return self.none()
        return self.filter(tenant=tenant)


TenantScopedManager = models.Manager.from_queryset(TenantScopedQuerySet)


def assert_same_tenant(lead, tenant) -> None:
    """Defensive relationship-consistency check (Phase 2, 2H): a child row (CallLog,
    Appointment, Message, SlotHold) must carry its lead's tenant. Logs loudly on drift —
    runtime enforcement by design; the schema keeps nullable tenant FKs this phase."""
    lead_tenant_id = getattr(lead, "tenant_id", None)
    tenant_id = getattr(tenant, "id", tenant)
    if lead_tenant_id is not None and tenant_id is not None and lead_tenant_id != tenant_id:
        import logging

        logging.getLogger(__name__).error(
            "TENANT DRIFT: child row tenant %s != lead %s tenant %s",
            tenant_id, getattr(lead, "id", "?"), lead_tenant_id,
        )


# ─────────────────────────── choices ───────────────────────────

class ServiceInterest(models.TextChoices):
    BUYING = "buying", "Buying"
    SELLING = "selling", "Selling"
    RENTAL = "rental", "Rental"
    INVESTOR = "investor", "Investor"
    MORTGAGE = "mortgage", "Mortgage"
    INSURANCE = "insurance", "Insurance"
    FORECLOSURE = "foreclosure", "Foreclosure"
    CAREER = "career", "Career"
    GENERAL = "general", "General"


class LeadStatus(models.TextChoices):
    NEW = "new", "New / Uncontacted"
    CALLING = "calling", "Call in progress"
    CONTACTED = "contacted", "Contacted"
    BOOKED = "booked", "Appointment booked"
    TRANSFERRED = "transferred", "Transferred to human"
    CALLBACK = "callback", "Callback requested"
    NO_ANSWER = "no_answer", "Didn't pick up"
    NURTURE = "nurture", "Nurture"
    CLOSED = "closed", "Closed / done"
    DNC = "dnc", "Do not contact"


class UrgencyScore(models.TextChoices):
    HOT = "hot", "Hot"
    WARM = "warm", "Warm"
    NURTURE = "nurture", "Nurture"
    UNQUALIFIED = "unqualified", "Unqualified"
    UNKNOWN = "unknown", "Unknown"


class Disposition(models.TextChoices):
    """Call outcomes — spec §12.1."""
    BOOKED = "booked_appointment", "Booked appointment"
    TRANSFERRED = "transferred_to_human", "Transferred to human"
    CALLBACK = "requested_callback", "Requested callback"
    QUALIFIED_MANUAL = "qualified_manual_followup", "Qualified - needs manual follow-up"
    NOT_READY = "interested_not_ready", "Interested but not ready"
    NO_ANSWER = "no_answer", "No answer"
    VOICEMAIL = "voicemail", "Voicemail left"
    WRONG_NUMBER = "wrong_number", "Wrong number"
    DO_NOT_CONTACT = "do_not_contact", "Do not contact"
    SPAM = "spam", "Spam / invalid lead"


class LeadSource(models.TextChoices):
    WEBSITE_FORM = "website_form", "Website form"
    CRM = "crm", "CRM"
    AD = "ad_campaign", "Ad campaign"
    MANUAL = "manual", "Manual"
    PROPERTY_SEARCH = "property_search", "Property search"
    SAVED_SEARCH = "saved_search", "Saved search"


class EventType(models.TextChoices):
    """Consultation types for the native calendar (spec §9). Durations in crm/services/scheduling.py."""
    BUYER = "buyer_consultation", "Buyer consultation"
    SELLER = "seller_valuation", "Seller / home valuation consultation"
    RENTAL = "rental_consultation", "Rental consultation"
    INVESTOR = "investor_consultation", "Investor consultation"
    MORTGAGE = "mortgage_callback", "Mortgage inquiry callback"
    FORECLOSURE = "foreclosure_callback", "Foreclosure inquiry callback"
    GENERAL = "general_consultation", "General real estate consultation"


class CallStatus(models.TextChoices):
    """Lifecycle of a single call attempt (spec §11)."""
    REGISTERED = "registered", "Registered"
    ONGOING = "ongoing", "Ongoing"
    ENDED = "ended", "Ended"
    NO_ANSWER = "no_answer", "Didn't pick up"
    FAILED = "failed", "Failed"
    ERROR = "error", "Error"


class AppointmentStatus(models.TextChoices):
    BOOKED = "booked", "Booked"
    CANCELLED = "cancelled", "Cancelled"
    COMPLETED = "completed", "Completed"


# ─────────────────────────── campaign ───────────────────────────

class Campaign(models.Model):
    """A named outreach campaign a lead can belong to (roadmap Phase 4).

    Deliberately minimal. `tenants/campaign_views.py` has long imported `Campaign`,
    `CampaignStep` and `LeadEnrollment` from here — none of which existed, so that module
    raised on import and was never routed. Phase 4 needs ONE of those three: a campaign
    dimension to assign AI questions to (P4-09) and to segment question analytics by
    (P4-21). The multi-step workflow engine the other two implied is not Phase 4 scope, so
    they stay unbuilt and the views module is trimmed to match reality.

    `trigger_event` is kept as a free-text hint for the future workflow engine; nothing
    reads it yet.
    """

    tenant = _tenant_fk("campaigns")
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    trigger_event = models.CharField(max_length=60, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # Names are how users pick a campaign in the question builder, so they must be
            # unambiguous within a tenant. Scoped on `tenant` only — which is nullable, so
            # this intentionally does not constrain not-yet-backfilled rows.
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_campaign_name_per_tenant"),
        ]

    def __str__(self):
        return self.name


# ─────────────────────────── lead ───────────────────────────

class Lead(models.Model):
    """A prospect to be called/qualified. Spec §4, §20."""

    # multi-tenant owner (Part P) — every lead belongs to one tenant
    tenant = models.ForeignKey(
        "tenants.Tenant", on_delete=models.CASCADE, null=True, blank=True,
        related_name="leads", db_index=True,
    )

    # identity
    first_name = models.CharField(max_length=120, blank=True)
    last_name = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=32, db_index=True)  # E.164 after normalize
    email = models.EmailField(blank=True)

    # dedup helper — sha256 of normalized phone (spec §3 "phone hash")
    phone_hash = models.CharField(max_length=64, db_index=True, blank=True)

    # intent / routing
    service_interest = models.CharField(
        max_length=20, choices=ServiceInterest.choices, default=ServiceInterest.GENERAL
    )
    message = models.TextField(blank=True)
    lead_source = models.CharField(
        max_length=20, choices=LeadSource.choices, default=LeadSource.WEBSITE_FORM
    )
    source_page = models.URLField(blank=True)
    property_id = models.CharField(max_length=120, blank=True)
    listing_url = models.URLField(blank=True)
    utm_source = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=120, blank=True)
    # Structured campaign membership (Phase 4). Distinct from `utm_campaign`, which is the raw
    # ad-network string carried in on the intake URL: this is the tenant-managed Campaign that
    # AI question assignment (P4-09) and question analytics segmentation (P4-21) key on.
    # SET_NULL so retiring a campaign never deletes the leads it brought in.
    campaign = models.ForeignKey(
        "crm.Campaign", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="leads", db_index=True,
    )

    # qualification (collected on the call) — spec §5
    target_locations = models.CharField(max_length=255, blank=True)
    property_type = models.CharField(max_length=120, blank=True)
    budget_min = models.PositiveIntegerField(null=True, blank=True)
    budget_max = models.PositiveIntegerField(null=True, blank=True)
    timeline = models.CharField(max_length=120, blank=True)
    financing_status = models.CharField(max_length=120, blank=True)
    # Freeform qualification detail with no dedicated column — beds/baths, motivation, current
    # situation (renting/owning), must-haves — captured by the voice agent's update_lead_details tool.
    qualification_notes = models.TextField(blank=True)

    # consent — spec §17, TCPA
    voice_consent = models.BooleanField(default=False)
    sms_consent = models.BooleanField(default=False)
    email_consent = models.BooleanField(default=False)
    is_dnc = models.BooleanField(default=False, verbose_name="Do not contact")

    # scoring / workflow — spec §12
    status = models.CharField(
        max_length=16, choices=LeadStatus.choices, default=LeadStatus.NEW, db_index=True
    )
    urgency_score = models.CharField(
        max_length=12, choices=UrgencyScore.choices, default=UrgencyScore.UNKNOWN
    )
    disposition = models.CharField(
        max_length=32, choices=Disposition.choices, blank=True
    )
    next_action = models.CharField(max_length=120, blank=True)
    callback_datetime = models.DateTimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64, blank=True)

    # Pre-call AI script (generated before dialing; editable draft). Snapshotted onto the
    # CallLog at dial time and injected into the live agent. Shape:
    # {opening, goals[], questions[], objections[{trigger,response}], talking_points[]}.
    call_script = models.JSONField(default=dict, blank=True)
    call_script_updated_at = models.DateTimeField(null=True, blank=True)

    # bookkeeping
    call_attempts = models.PositiveSmallIntegerField(default=0)
    # No-answer auto-retry: when set, the scheduler re-dials at/after this time (max 2 retries).
    next_retry_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Soft delete (Part P1.11): the default "Delete" archives — removes the lead from active
    # workflows (list, retries, campaigns) while preserving its Consent/DNC/audit history.
    # Hard removal is a separate, typed-confirmation purge that writes a SuppressedNumber
    # first (see api.views.lead_purge).
    is_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        name = f"{self.first_name} {self.last_name}".strip() or "(no name)"
        return f"{name} <{self.phone}> [{self.get_service_interest_display()}]"

    def save(self, *args, **kwargs):
        # phone_hash is derived data, so recompute it unconditionally rather than only when
        # blank (S0-3). Computing it once at create let an edited number keep the ORIGINAL
        # number's hash, which silently defeats both dedupe (crm.utils.dedupe) and the
        # SuppressedNumber tombstone lead_purge writes — a purged DNC number whose lead had
        # been edited stayed re-dialable, because the tombstone hashed the wrong number.
        if self.phone:
            self.phone_hash = phone_hash(self.phone)
            fields = kwargs.get("update_fields")
            # A save(update_fields=["phone"]) would otherwise persist the number without the
            # recomputed hash, making the fix a no-op on exactly the path that needs it.
            if fields is not None and "phone" in fields and "phone_hash" not in fields:
                kwargs["update_fields"] = list(fields) + ["phone_hash"]
        super().save(*args, **kwargs)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()


# ─────────────────────────── consent audit ───────────────────────────

class Consent(models.Model):
    """Append-only consent/opt-out audit trail for TCPA defensibility (spec §17)."""

    class Channel(models.TextChoices):
        VOICE = "voice", "Voice"
        SMS = "sms", "SMS"
        EMAIL = "email", "Email"

    class Action(models.TextChoices):
        GRANTED = "granted", "Granted"
        REVOKED = "revoked", "Revoked"  # e.g. SMS STOP

    tenant = _tenant_fk("consents")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="consents")
    channel = models.CharField(max_length=8, choices=Channel.choices)
    action = models.CharField(max_length=8, choices=Action.choices)
    source = models.CharField(max_length=120, blank=True)  # form, sms-stop, call, manual
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.lead_id} {self.channel} {self.action} @ {self.created_at:%Y-%m-%d}"


class SuppressedNumber(models.Model):
    """A phone number that must never be contacted again, independent of any Lead row
    (Part P1.11). Written when a DNC lead is permanently purged — the Lead and its Consent
    rows cascade-delete, but this survives, so re-importing the same number (CSV, sheet,
    web form) can never resurrect it as a callable lead. Keyed by the same sha256 phone
    hash Lead.phone_hash uses; the raw number is deliberately NOT stored (the purge's
    whole point is removing the PII)."""

    class Source(models.TextChoices):
        """How the row got here. Phase 3, P3-03: the automated purge path writes rows with
        no user, so `created_by=None` alone can't distinguish "an operator did this" from
        "the system did this" — which is exactly what an operator needs to know before
        deciding whether removing a suppression is safe."""
        OPERATOR = "operator", "Operator"
        LEAD_PURGE = "lead_purge", "Lead purge"
        COMPLAINT = "complaint", "Complaint"
        IMPORT = "import", "Import"
        API = "api", "API"

    tenant = _tenant_fk("suppressed_numbers")
    phone_hash = models.CharField(max_length=64, db_index=True)
    reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="suppressed_numbers",
    )
    source = models.CharField(max_length=20, choices=Source.choices, blank=True, db_index=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "phone_hash"],
                                    name="uniq_suppressed_number_per_tenant"),
        ]

    def __str__(self):
        return f"SuppressedNumber<{self.phone_hash[:12]}… tenant={self.tenant_id}>"

    @classmethod
    def key_for(cls, phone: str) -> str:
        """THE hash for a number on this list. Every reader and writer must call this.

        Phase 3 remediation S1. The list previously had three different keying conventions
        in production code — `phone_hash(operator_input)` in the admin views,
        `phone_hash(lead.phone)` in the consent gates, and `lead.phone_hash` in the purge
        tombstone — so which of them a number was filed under decided whether it blocked
        anything. Suppressing "(212) 555-0123" through the dashboard stored a digest no
        enforcement path ever computed: the operator got a green confirmation and zero
        protection.

        Canonicalising here rather than at each call site is the point. A key that lives on
        the model cannot be bypassed by the next caller who forgets, and the correctness of
        the list stops depending on every author remembering the convention.
        """
        from crm.utils.validate import canonical_phone

        if not phone:
            return ""
        # Falls back to the raw string only when the input holds no parseable number at
        # all, which keeps a legacy row addressable instead of silently unreachable.
        return phone_hash(canonical_phone(phone) or phone)

    @classmethod
    def is_suppressed(cls, phone: str, tenant=None) -> bool:
        """A platform-wide row (tenant=NULL) blocks EVERY tenant; a tenant row blocks only that
        tenant. `tenant=None` (system context) matches any row.

        Phase 3, P3-03: the old `.filter(tenant=tenant)` meant a platform-wide suppression
        never blocked tenant traffic at all — every enforcement call site passes a tenant, so
        the global list the operator UI writes to was silently inert.
        """
        if not phone:
            return False
        qs = cls.objects.filter(phone_hash=cls.key_for(phone))
        if tenant is not None:
            qs = qs.filter(models.Q(tenant=tenant) | models.Q(tenant__isnull=True))
        return qs.exists()


# ─────────────────────────── call log ───────────────────────────

class CallLog(models.Model):
    """One Retell outbound/inbound call attempt + its post-call result (spec §11, §13.1)."""

    tenant = _tenant_fk("calls")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="calls")
    retell_call_id = models.CharField(max_length=120, blank=True, db_index=True)
    provider = models.CharField(max_length=16, blank=True)  # twilio / telnyx / retell
    call_type = models.CharField(max_length=40, default="qualify")  # qualify/follow-up/book/re-engage

    status = models.CharField(max_length=40, choices=CallStatus.choices, blank=True)
    disposition = models.CharField(max_length=32, choices=Disposition.choices, blank=True)

    transcript = models.TextField(blank=True)
    # Timed turns for click-to-seek in the recording UI: [{"role","text","t"}] (t = secs from start).
    transcript_turns = models.JSONField(default=list, blank=True)
    summary = models.TextField(blank=True)
    recording_url = models.URLField(blank=True)  # legacy Retell hot-link

    class RecordingStatus(models.TextChoices):
        """Recording lifecycle (Phase 2, 2D). "pending" covers both provider_pending and
        download_pending — it is the exact token the frontend spinner keys on (LeadDetail).
        "ready" is the pre-2D legacy completion value, still honored by purge/serving."""
        PENDING = "pending", "Pending (provider/download)"
        STORED = "stored", "Stored (unverified)"
        VERIFIED = "verified", "Verified"
        READY = "ready", "Ready (legacy)"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired (retention purge)"
        DELETED = "deleted", "Deleted (manual)"

    class RecordingError(models.TextChoices):
        """Why a recording failed, as a STABLE MACHINE CODE (Phase 3, P3-07).

        A code, not free text: the API maps it to the fixed label below, so no exception
        message, provider payload or URL can ever reach a client through this field.
        """
        UNSAFE_URL = "unsafe_url", "Blocked by a security check"
        DOWNLOAD_FAILED = "download_failed", "Could not download from the provider"
        TOO_LARGE = "too_large", "Recording exceeded the size limit"
        EMPTY_BODY = "empty_body", "Provider returned an empty file"
        BAD_CONTENT_TYPE = "bad_content_type", "Provider returned a non-audio file"
        CHECKSUM_MISMATCH = "checksum_mismatch", "Stored file failed integrity verification"
        STORAGE_WRITE_FAILED = "storage_write_failed", "Storage write failed"
        PROVIDER_TIMEOUT = "provider_timeout", "Provider did not publish the recording in time"
        CALLBACK_LOST = "callback_lost", "Provider never sent the recording callback"
        OBJECT_MISSING = "object_missing", "Stored file is missing from storage"

    recording_file = models.FileField(upload_to="recordings/%Y/%m/", blank=True)
    recording_status = models.CharField(max_length=20, blank=True,
                                        choices=RecordingStatus.choices)
    recording_sha256 = models.CharField(max_length=64, blank=True)  # integrity checksum of the stored file
    recording_error = models.CharField(max_length=32, blank=True,
                                       choices=RecordingError.choices)
    # The provider's download URL. Twilio delivers it ONCE on the recording webhook and it is
    # otherwise unrecoverable, so operator-triggered retry is structurally impossible for
    # Twilio without persisting it. NEVER returned to a client — it is a credentialed URL.
    recording_source_url = models.URLField(blank=True)
    # Retention/deletion metadata (Phase 2, 2D): expiry stamped at store time drives the purge;
    # deleted_at records when/that the audio was removed (the CallLog row itself is kept).
    recording_expires_at = models.DateTimeField(null=True, blank=True)
    recording_deleted_at = models.DateTimeField(null=True, blank=True)
    # Decision trace (Part P2.4): tool events (name/status/code/latency), LLM metadata
    # (model, turns, latency, interruptions), scheduling-preference snapshot, end reason —
    # written once by voice/postcall.save_call so support can diagnose a bad call without
    # raw server logs. `retell_call_id` ("provider:call_sid") doubles as the trace id.
    trace = models.JSONField(default=dict, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)  # sha256 prefix of the live prompt
    # A/B attribution (Wave 4): the AgentPrompt version this call actually ran on (if any).
    # SET_NULL so deleting a version keeps historical calls (prompt_report shows "(deleted version)").
    prompt = models.ForeignKey("crm.AgentPrompt", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="calls")
    # Multi-brain runtime (Phase 1.5) — which reasoning brain actually ran this call, why it was
    # chosen, and the voice runtime. Snapshotted at dial time for later OpenAI-vs-Gemini comparison.
    brain_provider = models.CharField(max_length=16, blank=True)          # openai | gemini
    brain_model = models.CharField(max_length=60, blank=True)
    brain_selection_source = models.CharField(max_length=24, blank=True)  # manual/tenant/platform_default
    voice_runtime = models.CharField(max_length=20, blank=True)           # carrier_text (Live later)
    direction = models.CharField(max_length=8, blank=True)  # inbound/outbound
    # Phase 3, P3-06: the join key for the call lifecycle timeline. `retell_call_id` only
    # identifies the CARRIER leg — it cannot tie a call to the Celery task, the audit row or
    # the SystemLog line it produced. Stamped at dial time and by voice.postcall.save_call;
    # forward-only, so historical rows carry "" and fall back to retell_call_id matching.
    correlation_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    collected_fields = models.JSONField(default=dict, blank=True)  # raw structured extraction
    script = models.JSONField(default=dict, blank=True)  # pre-call AI Q&A script snapshot
    sentiment = models.CharField(max_length=40, blank=True)

    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # One CallLog per provider call id (Phase 2, 2B / finding #6). Conditional so the
            # many legitimate blank ids (inbound/relay-created logs) aren't collapsed. Makes
            # retell_webhook's update_or_create(retell_call_id=...) race-safe on duplicate delivery.
            models.UniqueConstraint(
                fields=["retell_call_id"],
                condition=~models.Q(retell_call_id=""),
                name="uniq_calllog_retell_call_id",
            ),
        ]

    def __str__(self):
        return f"Call {self.retell_call_id or self.pk} ({self.status})"


# ─────────────────────────── appointment ───────────────────────────

class Appointment(models.Model):
    """A native-calendar consultation booked for a lead (spec §9)."""

    tenant = _tenant_fk("appointments")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="appointments")
    event_type = models.CharField(
        max_length=40, choices=EventType.choices, default=EventType.GENERAL
    )
    # legacy/unused with the native calendar; kept nullable for backward-compat.
    calcom_booking_id = models.CharField(max_length=120, blank=True, db_index=True)
    start_time = models.DateTimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=40, choices=AppointmentStatus.choices, default=AppointmentStatus.BOOKED
    )
    # Sandbox booking from the "Test your agent" flow — persisted so the test feels real,
    # but EXCLUDED from availability so it never blocks a real caller's slot.
    is_test = models.BooleanField(default=False)
    # Google Calendar two-way sync (Part: Meet links). Set when the tenant's Google account
    # is connected: the booking is pushed as a Calendar event with a Meet link.
    google_event_id = models.CharField(max_length=255, blank=True)
    meet_link = models.URLField(blank=True)
    # Public token for self-serve reschedule/cancel links (spec §10).
    reschedule_token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    # Manage-link expiry (Phase 2, 2J): stamped at booking; NULL (pre-existing rows) never
    # expires, so already-emailed links kept working without a data migration.
    manage_token_expires_at = models.DateTimeField(null=True, blank=True)

    # ── Phase 4 (P4-18): carry the call's intelligence into the booking ──
    # `notes` above is the one-line caller summary that reaches the customer-facing
    # confirmation and the Google Calendar description; these are the INTERNAL payload the
    # rep's preparation brief is built from, and they are never rendered to the lead.
    source_call = models.ForeignKey(
        "crm.CallLog", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="appointments_booked",
        help_text="The call this booking came out of.",
    )
    question_set = models.ForeignKey(
        "intelligence.QuestionSet", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="appointments",
    )
    #: {"requirements": [...], "objections": [...], "open_questions": [...], "budget",
    #: "location", "timeline", "service_interest", "purpose", "requests": [...]}
    collected = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-start_time"]
        indexes = [
            # Hot path (T3.5 / Phase 2 2B): reminder sweeps (every 60s), availability checks,
            # calendar reconcile, and the calendar feed all range-filter booked appointments by
            # tenant + start_time. One index (our name) — the two forks added it under two names.
            models.Index(fields=["tenant", "status", "start_time"], name="appt_tenant_status_start_idx"),
        ]
        constraints = [
            # DB-level double-book guard: at most one booked, non-test appointment per
            # (tenant, event_type, start_time). Closes the empty-slot race that select_for_update
            # can't cover (there's no existing row to lock before the first INSERT). Partial, so
            # cancelled/rescheduled rows and test bookings never block re-booking the slot.
            models.UniqueConstraint(
                fields=["tenant", "event_type", "start_time"],
                condition=models.Q(status="booked", is_test=False),
                name="uniq_booked_slot_per_tenant_event",
            ),
        ]

    def __str__(self):
        return f"{self.event_type} for {self.lead_id} @ {self.start_time}"

    @property
    def manage_url(self):
        from django.conf import settings
        return f"{settings.FRONTEND_BASE_URL}/manage/{self.reschedule_token}"


class SlotHoldStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    FINALIZED = "finalized", "Finalized"
    EXPIRED = "expired", "Expired"
    CANCELLED = "cancelled", "Cancelled"


class SlotHold(models.Model):
    """A temporary hold on a slot between the caller picking a time and confirming the
    read-back (spec P1.3 confirmation gate). No appointment is ever created without one of
    these being finalized first — it's what makes "I do not want Monday" and a full,
    heard-and-confirmed read-back binding on the AI, not just the prompt's word.

    Two overlapping calls can hold the same slot; only one finalize wins (create_booking's
    existing select_for_update re-check inside finalize_appointment is the actual guard) —
    the hold itself is an early, cheap rejection, not the source of truth for conflicts.
    """
    tenant = _tenant_fk("slot_holds")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="slot_holds")
    event_type = models.CharField(max_length=40, choices=EventType.choices)
    start_time = models.DateTimeField()  # UTC, same convention as Appointment.start_time
    timezone = models.CharField(max_length=64)  # business tz the slot was computed in
    idempotency_key = models.CharField(max_length=140, unique=True, db_index=True)
    status = models.CharField(max_length=20, choices=SlotHoldStatus.choices,
                              default=SlotHoldStatus.ACTIVE)
    expires_at = models.DateTimeField()
    appointment = models.ForeignKey(Appointment, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="slot_hold")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            # Active-hold cancel filter (booking.py) + future expiry sweep (Phase 2, 2B/2F).
            models.Index(fields=["status", "expires_at"], name="idx_slothold_status_expires"),
        ]

    def __str__(self):
        return f"SlotHold<{self.status} {self.event_type} for lead {self.lead_id} @ {self.start_time}>"


class IdempotencyStatus(models.TextChoices):
    PROCESSING = "PROCESSING", "Processing"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    FAILED_RETRYABLE = "FAILED_RETRYABLE", "Failed (retryable)"
    FAILED_FINAL = "FAILED_FINAL", "Failed (final)"
    EXPIRED = "EXPIRED", "Expired"


class IdempotencyRecord(models.Model):
    """Shared duplicate-prevention ledger (Phase 2, 2E) — ONE standard way to make a
    duplicate-sensitive operation execute at most once and replay its original result.

    Uniqueness is (operation, idempotency_key) GLOBAL — tenant is folded into the key by the
    caller (see crm/services/idempotency.py) because the nullable tenant FK makes a composite
    unique containing tenant unsafe on Postgres (NULLs compare distinct). Keys carry ids only,
    never raw PII. Layered ON TOP of the existing domain guards (SlotHold confirmation gate,
    SMS/email windows, recording_file guard, usage external_ref) — it standardizes request-level
    replay; it does not replace them."""

    tenant = _tenant_fk("idempotency_records")
    operation = models.CharField(max_length=60, db_index=True)   # e.g. call:start, webhook:retell
    idempotency_key = models.CharField(max_length=200)
    request_hash = models.CharField(max_length=64, blank=True)   # sha256 of the payload, "" = n/a
    status = models.CharField(max_length=20, choices=IdempotencyStatus.choices,
                              default=IdempotencyStatus.PROCESSING)
    result_type = models.CharField(max_length=40, blank=True)    # e.g. "appointment", "call_log"
    result_id = models.CharField(max_length=40, blank=True)
    response_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response_payload = models.JSONField(default=dict, blank=True)
    error_code = models.CharField(max_length=60, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)   # PROCESSING lease crash-expiry
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(db_index=True)             # prune horizon (beat task)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["operation", "idempotency_key"],
                                    name="uniq_idempotency_operation_key"),
        ]

    def __str__(self):
        return f"Idem<{self.operation}:{self.idempotency_key} {self.status}>"


class DeadLetter(models.Model):
    """A background task that exhausted its retries (Phase 2, 2F) — captured via Celery's
    task_failure signal (config/celery.py) so failed async work is VISIBLE and replayable
    instead of silently lost. Replay is an authorized operation (`manage.py
    replay_dead_letters`), not a dashboard surface; downstream task idempotency (window
    dedup, external_ref, leases) makes replay duplicate-safe. Staff-only admin; error text
    is truncated exception detail for ops, never shown to end users."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        REPLAYED = "replayed", "Replayed"
        DISCARDED = "discarded", "Discarded"

    tenant = _tenant_fk("dead_letters")
    task_name = models.CharField(max_length=200, db_index=True)
    task_id = models.CharField(max_length=155, blank=True)
    args = models.JSONField(default=list, blank=True)
    kwargs = models.JSONField(default=dict, blank=True)
    error_code = models.CharField(max_length=120, blank=True)     # exception class name
    error_message = models.CharField(max_length=300, blank=True)  # truncated, ops-only
    correlation_id = models.CharField(max_length=64, blank=True)
    # api.errors.ErrorCategory, stamped at capture time. FORWARD-ONLY: historical rows keep
    # "" (same precedent as SystemLog.correlation_id), so filters operate on the column
    # rather than trying to derive a category from message text.
    error_category = models.CharField(max_length=40, blank=True, db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    replayed_at = models.DateTimeField(null=True, blank=True)
    replayed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="replayed_dead_letters")
    replay_task_id = models.CharField(max_length=155, blank=True)
    # A replayed task that fails AGAIN produces a NEW DeadLetter row via the task_failure
    # signal, so the count on this row is the only record of operator effort spent on it.
    replay_count = models.PositiveSmallIntegerField(default=0)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="reviewed_dead_letters")
    review_note = models.CharField(max_length=300, blank=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["tenant", "status", "-created_at"])]

    def __str__(self):
        return f"DeadLetter<{self.task_name} {self.status} @ {self.created_at:%Y-%m-%d %H:%M}>"


class CallAnalysis(models.Model):
    """Automated call-quality evaluation (Part P2.5). One row per evaluated call:
    deterministic rule results computed from the transcript + decision trace (each failed
    rule names its evidence — no unsupported "hallucination" guesses), a 0-100 score from
    the weighted pass ratio, and an optional LLM secondary layer (skipped cleanly when no
    OpenAI key is configured)."""

    tenant = _tenant_fk("call_analyses")
    call_log = models.OneToOneField(CallLog, on_delete=models.CASCADE, related_name="analysis")
    # {rule_name: {"passed": bool, "evidence": str, "weight": int}}
    rules = models.JSONField(default=dict, blank=True)
    score = models.PositiveSmallIntegerField(default=0)  # 0-100 weighted pass ratio
    flags = models.JSONField(default=list, blank=True)   # failed rule names, for filtering
    llm = models.JSONField(default=dict, blank=True)     # optional secondary layer output
    # Merge-recovery (Wave 4): the LLM QA layer alongside the deterministic rules/score/flags.
    ai_score = models.PositiveSmallIntegerField(null=True, blank=True)         # 1-100, LLM judgment
    hallucination_detected = models.BooleanField(default=False)
    objection_handling_score = models.PositiveSmallIntegerField(null=True, blank=True)
    improvement_suggestions = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "call analyses"

    def __str__(self):
        return f"CallAnalysis<call={self.call_log_id} score={self.score}>"


# ─────────────────────────── message ───────────────────────────

class Message(models.Model):
    """An SMS/email sent to a lead — confirmations, reminders, follow-ups (spec §10)."""

    class Channel(models.TextChoices):
        SMS = "sms", "SMS"
        EMAIL = "email", "Email"

    class Kind(models.TextChoices):
        CONFIRMATION = "confirmation", "Appointment confirmation"
        FOLLOWUP = "call_followup", "Call completion follow-up"
        REMINDER_24H = "reminder_24h", "Reminder 24h"
        REMINDER_2H = "reminder_2h", "Reminder 2h"
        REMINDER_30M = "reminder_30m", "Reminder 30m"
        NO_ANSWER = "no_answer", "No-answer follow-up"
        POST_CALL = "post_call", "Post-call recap"
        CALLBACK_CONFIRM = "callback_confirm", "Callback-time confirmation"
        MANUAL = "manual", "Manual message"

    tenant = _tenant_fk("messages")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="messages")
    appointment = models.ForeignKey(
        Appointment, on_delete=models.SET_NULL, null=True, blank=True, related_name="messages"
    )
    channel = models.CharField(max_length=8, choices=Channel.choices, default=Channel.SMS)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    destination = models.CharField(max_length=255, blank=True)
    body = models.TextField(blank=True)
    provider_sid = models.CharField(max_length=120, blank=True)  # Twilio SID
    status = models.CharField(max_length=40, default="queued")  # queued/sent/failed
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t) — Phase 2, 2H

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} → {self.destination} ({self.status})"


# ─────────────────────────── google sheet source ───────────────────────────

class SheetSource(models.Model):
    """
    A connected Google Sheet that feeds leads (spec §13 intake). A poller reads new rows
    and (optionally) triggers an AI call for each. Configured entirely in the admin.
    """
    tenant = _tenant_fk("sheet_sources")
    name = models.CharField(max_length=120)
    spreadsheet_id = models.CharField(max_length=200, help_text="The long id in the sheet URL.")
    worksheet = models.CharField(max_length=120, default="Sheet1", help_text="Tab name.")
    service_account_json = EncryptedTextField(
        blank=True, default="",
        help_text="Paste the Google service-account JSON (encrypted at rest). Share the sheet with that account's email."
    )
    column_map = models.JSONField(
        default=dict, blank=True,
        help_text='Map fields → column header, e.g. {"name":"Full Name","phone":"Phone",'
                  '"email":"Email","service":"Interest","message":"Notes"}. '
                  "Leave blank to auto-detect by header name.",
    )
    header_row = models.PositiveSmallIntegerField(default=1)
    default_service_interest = models.CharField(
        max_length=20, choices=ServiceInterest.choices, default=ServiceInterest.GENERAL
    )
    auto_call = models.BooleanField(default=True, help_text="Place an AI call for each new row.")
    voice_consent = models.BooleanField(
        default=True, help_text="Mark imported leads as voice-consented (you must have consent!)."
    )
    enabled = models.BooleanField(default=True)
    last_row = models.PositiveIntegerField(default=0, help_text="Cursor: data rows already imported.")
    last_synced = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.spreadsheet_id[:8]}…)"


# ─────────────────────────── knowledge base (RAG) ───────────────────────────

class SiteSetting(models.Model):
    """Singleton dashboard settings (Part O) — editable from the Settings page."""
    kb_website_url = models.URLField(
        blank=True, help_text="Website used as the knowledge base (ingested into RAG)."
    )
    kb_last_ingested = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Site setting"

    def __str__(self):
        return "Site settings"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class KnowledgeChunk(models.Model):
    """A retrievable text chunk + its embedding (Part N). Built by `ingest_knowledge`."""
    tenant = _tenant_fk("knowledge_chunks")
    source = models.CharField(max_length=255, help_text="file name or website URL")
    title = models.CharField(max_length=255, blank=True)
    text = models.TextField()
    embedding = models.JSONField(default=list)  # list[float]
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source", "id"]

    def __str__(self):
        return f"{self.source}: {self.text[:60]}…"


# ─────────────────────────── calendar: tasks ───────────────────────────

class Task(models.Model):
    """A personal to-do/reminder a user pins to the calendar (calendar §9 extension).

    Per-user. Reminders only — does NOT block the AI's booking availability
    (unlike TimeOff). `start`/`end` are optional so an undated backlog task is allowed.
    """
    tenant = _tenant_fk("tasks")
    user = _user_fk("calendar_tasks")
    title = models.CharField(max_length=255)
    notes = models.TextField(blank=True)
    start = models.DateTimeField(null=True, blank=True, db_index=True)
    end = models.DateTimeField(null=True, blank=True)
    all_day = models.BooleanField(default=False)
    is_done = models.BooleanField(default=False)
    color = models.CharField(max_length=20, blank=True)  # optional UI hint (e.g. "#f59e0b")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start", "-created_at"]

    def __str__(self):
        return f"Task<{self.title}> ({self.start:%Y-%m-%d} )" if self.start else f"Task<{self.title}>"


# ─────────────────────────── calendar: time off / day off ───────────────────────────

class TimeOff(models.Model):
    """A day-off / vacation block (trip, personal). Per-user.

    BLOCKS scheduling availability for the tenant — the AI agent won't offer or book
    slots that overlap an active TimeOff window (crm/services/scheduling.py).
    `start`/`end` are tz-aware datetimes; for all-day blocks, `start` is local midnight
    of the first day and `end` is local midnight after the last day (exclusive).
    """
    tenant = _tenant_fk("timeoffs")
    user = _user_fk("time_offs")
    reason = models.CharField(max_length=255, blank=True)
    start = models.DateTimeField(db_index=True)
    end = models.DateTimeField()
    all_day = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start"]
        verbose_name = "Time off"
        verbose_name_plural = "Time off"

    def __str__(self):
        return f"TimeOff<{self.reason or 'day off'}> {self.start:%Y-%m-%d}→{self.end:%Y-%m-%d}"


# ─────────────────────────── google calendar integration ───────────────────────────

class GoogleAccount(models.Model):
    """A user's connected Google account (read-only Calendar import). One per user.

    OAuth tokens are encrypted at rest. Populated by the OAuth callback; used by the
    sync job to pull events into GoogleCalendarEvent. Spec §9 — Gmail/Google Calendar.
    """
    tenant = _tenant_fk("google_accounts")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="google_account",
        null=True, blank=True,
    )
    email = models.EmailField(blank=True)
    access_token = EncryptedTextField(blank=True, default="")
    refresh_token = EncryptedTextField(blank=True, default="")
    token_expiry = models.DateTimeField(null=True, blank=True)
    scopes = models.TextField(blank=True)
    sync_enabled = models.BooleanField(default=True)
    last_synced = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)
    connected_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"GoogleAccount<{self.email or self.user_id}>"


class GoogleCalendarEvent(models.Model):
    """A cached Google Calendar event imported for display in our calendar (read-only)."""
    tenant = _tenant_fk("google_events")
    user = _user_fk("google_events")
    google_event_id = models.CharField(max_length=255, db_index=True)
    calendar_id = models.CharField(max_length=255, blank=True)
    summary = models.CharField(max_length=500, blank=True)
    location = models.CharField(max_length=500, blank=True)
    html_link = models.URLField(blank=True)
    start = models.DateTimeField(null=True, blank=True, db_index=True)
    end = models.DateTimeField(null=True, blank=True)
    all_day = models.BooleanField(default=False)
    status = models.CharField(max_length=40, blank=True)  # confirmed / tentative / cancelled
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start"]
        constraints = [
            models.UniqueConstraint(fields=["user", "google_event_id"], name="uniq_user_google_event"),
        ]

    def __str__(self):
        return f"GEvent<{self.summary}> @ {self.start}"


# ─────────────── merge-recovery Wave 3: prompt governance, templates, eval history ───────────────

class AgentPrompt(models.Model):
    """Versioned per-tenant system prompts for A/B testing (weighted routing across active versions)."""
    tenant = _tenant_fk("prompts")
    name = models.CharField(max_length=120)
    content = models.TextField()
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    weight = models.PositiveIntegerField(default=50, help_text="Weight for A/B routing")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} v{self.version}"


class MessageTemplate(models.Model):
    """Editable SMS/Email templates per tenant, keyed by kind+channel."""
    class Channel(models.TextChoices):
        SMS = "sms", "SMS"
        EMAIL = "email", "Email"

    tenant = _tenant_fk("message_templates")
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=40, help_text="e.g. confirmation, no_answer, custom")
    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.SMS)
    body_template = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = [("tenant", "kind", "channel")]

    def __str__(self):
        return f"{self.name} ({self.channel})"


class EvalRun(models.Model):
    """One offline eval-harness invocation (manage.py eval_agent), persisted so a prompt version's
    quality history is queryable and comparable over time. Written after the harness's rolled-back
    transaction, so eval fixtures roll back but the SCORES persist."""
    prompt = models.ForeignKey("crm.AgentPrompt", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="eval_runs")
    prompt_source = models.CharField(max_length=200)
    prompt_sha = models.CharField(max_length=16, db_index=True)
    agent_model = models.CharField(max_length=60)
    judge_model = models.CharField(max_length=60, blank=True)
    samples = models.PositiveIntegerField(default=1)
    git_sha = models.CharField(max_length=40, blank=True)
    overall = models.CharField(max_length=12)
    totals = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"eval {self.prompt_source} [{self.prompt_sha}] {self.overall}"


class EvalResult(models.Model):
    """Per-scenario outcome within an EvalRun."""
    run = models.ForeignKey(EvalRun, on_delete=models.CASCADE, related_name="results")
    scenario_id = models.CharField(max_length=80)
    verdict = models.CharField(max_length=12)
    deterministic = models.JSONField(default=dict)
    judge = models.JSONField(default=dict)
    errors = models.JSONField(default=list)
