"""
Lead intelligence = the evidence-backed memory layer (roadmap Phase 4, P4-01…P4-05).

WHY THIS APP EXISTS
-------------------
Before this, everything the business knew about a lead lived in mutable `crm.Lead`
columns. Two code paths overwrote them destructively — `crm/services/booking.py`
replaced `lead.message` with the agent's booking summary, and
`voice/tools._update_lead_details` overwrote `service_interest`/`budget`/`timeline`
in place. A caller correcting one detail silently destroyed the original enquiry, and
nothing recorded WHERE a value came from or whether the caller had actually confirmed it.

The models here replace that with an append-only, evidence-carrying record:

    LeadFact              one value, with its evidence, confidence and confirmation state
    LeadMemoryEvent       the append-only timeline of what changed and why
    LeadFirstInteraction  the original relationship context, frozen
    LeadLatestInteraction the current operational snapshot (the only mutable one, by design)
    MemoryReviewItem      the human queue for conflicts and low-confidence extractions

`crm.Lead`'s qualification columns stay, but demote to a DERIVED CACHE of the current
active fact — convenient for list filtering and the existing dashboard, never the source
of truth. `intelligence.services.facts` owns keeping the two in step.

INVARIANTS ENFORCED HERE (Appendix A engineering constraints)
-------------------------------------------------------------
1. An AI inference is never stored as confirmed — `explicitly_confirmed` defaults False
   and only a real caller confirmation (or an authorised human edit) may set it True.
2. History is never mutated: LeadMemoryEvent and a sealed LeadFirstInteraction refuse
   updates at the model layer, not merely by convention.
3. Superseding replaces nothing — the old LeadFact row stays, flipped to SUPERSEDED with
   a `superseded_by` pointer, so the whole chain is reconstructable.
4. "We don't know" is not one state: unknown / not_asked / refused / not_applicable are
   distinguishable, which a blank column can never be.
"""
from django.db import models
from django.utils import timezone

from crm.models import TenantScopedManager, _tenant_fk, _user_fk


class ImmutableRecordError(RuntimeError):
    """Raised when code tries to mutate a row this app guarantees is append-only.

    Deliberately a hard error rather than a silent no-op: a caller that thinks it
    updated history and didn't would be a worse failure than a traceback.
    """


# ─────────────────────────── choices ───────────────────────────

class FactCategory(models.TextChoices):
    """The fact taxonomy from P4-01. Category is for grouping and retrieval priority;
    `fact_key` is the precise slot (see `make_fact_key`)."""
    IDENTITY = "identity", "Identity"
    NEED = "need", "Need"
    PREFERENCE = "preference", "Preference"
    BUDGET = "budget", "Budget"
    LOCATION = "location", "Location"
    TIMELINE = "timeline", "Timeline"
    FINANCING = "financing", "Financing"
    DECISION_MAKER = "decision_maker", "Decision maker"
    COMMUNICATION = "communication", "Communication preference"
    OBJECTION = "objection", "Objection"
    FOLLOW_UP = "follow_up", "Follow-up"
    COMMITMENT = "commitment", "Commitment"
    OTHER = "other", "Other"


#: Categories where a lead legitimately holds SEVERAL values at once (three objections,
#: two preferences). Their `fact_key` must carry a discriminator — `make_fact_key` enforces
#: it — so the one-active-row-per-key constraint stays meaningful instead of making each new
#: objection supersede the last.
MULTI_VALUED_CATEGORIES = frozenset({
    FactCategory.PREFERENCE,
    FactCategory.OBJECTION,
    FactCategory.COMMITMENT,
    FactCategory.FOLLOW_UP,
})


class KnowledgeState(models.TextChoices):
    """P4-01: "Separate unknown, not asked, refused and not applicable states."

    A blank column collapses all four into one meaningless absence. The distinction is
    operationally load-bearing: NOT_ASKED means ask it, REFUSED means never ask it again,
    NOT_APPLICABLE means it doesn't apply to this lead, UNKNOWN means we asked and they
    genuinely didn't know.
    """
    KNOWN = "known", "Known"
    UNKNOWN = "unknown", "Asked — caller didn't know"
    NOT_ASKED = "not_asked", "Not asked yet"
    REFUSED = "refused", "Caller declined to say"
    NOT_APPLICABLE = "not_applicable", "Not applicable"


class FactStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    SUPERSEDED = "superseded", "Superseded"
    DISPUTED = "disputed", "Disputed (awaiting review)"
    RETRACTED = "retracted", "Retracted"


class FactSource(models.TextChoices):
    """Where a fact came from. AI_INFERENCE is called out separately so a model's guess can
    never be mistaken for something the caller said — it may never be `explicitly_confirmed`."""
    CALL = "call", "Voice call"
    FORM = "form", "Web form / intake"
    SMS = "sms", "SMS"
    EMAIL = "email", "Email"
    IMPORT = "import", "Import (CSV / sheet / CRM)"
    MANUAL = "manual", "Manual dashboard edit"
    AI_INFERENCE = "ai_inference", "AI inference (never confirmed)"


def make_fact_key(category: str, name: str = "") -> str:
    """Canonical `fact_key` builder: "budget", "objection.price", "preference.contact_time".

    Multi-valued categories REQUIRE a discriminator — without one, a lead's second objection
    would supersede their first, which is exactly the silent history loss P4-02 forbids.
    """
    slug = (name or "").strip().lower().replace(" ", "_")[:60]
    if category in MULTI_VALUED_CATEGORIES and not slug:
        raise ValueError(
            f"fact_key for multi-valued category '{category}' needs a discriminator "
            f"(e.g. make_fact_key(FactCategory.OBJECTION, 'price'))"
        )
    return f"{category}.{slug}" if slug else str(category)


# ─────────────────────────── lead fact ───────────────────────────

class LeadFact(models.Model):
    """One evidence-backed thing we know about a lead (P4-01).

    At most one ACTIVE row per (lead, fact_key) — enforced by a partial unique constraint,
    so "supersede the old value" is a database guarantee rather than a service-layer habit.
    Correcting a fact writes a NEW row and flips the old one to SUPERSEDED with a
    `superseded_by` back-pointer; nothing is ever deleted or overwritten.

    The unique constraint deliberately keys on `lead` and NOT on `tenant`: the tenant FK is
    nullable, and Postgres treats NULLs as distinct inside a unique constraint, so including
    it would silently disable the guard for any row whose tenant hasn't been backfilled.
    `lead` is non-null and already implies the tenant. (Same reasoning as the comment on
    crm.IdempotencyRecord.)
    """

    tenant = _tenant_fk("lead_facts")
    lead = models.ForeignKey("crm.Lead", on_delete=models.CASCADE, related_name="facts")

    category = models.CharField(max_length=20, choices=FactCategory.choices,
                                default=FactCategory.OTHER, db_index=True)
    #: Canonical slot — build it with `make_fact_key`, never by hand.
    fact_key = models.CharField(max_length=80, db_index=True)

    #: What was actually said/entered, verbatim-ish. `normalised_value` is the machine form
    #: (E.164 phone, lowercased email, ISO date, integer currency) used for comparison and
    #: conflict detection — comparing raw spoken text would flag "500k" vs "$500,000" as a
    #: contradiction when they are the same answer.
    fact_value = models.TextField(blank=True)
    normalised_value = models.CharField(max_length=255, blank=True, db_index=True)

    knowledge_state = models.CharField(max_length=20, choices=KnowledgeState.choices,
                                       default=KnowledgeState.KNOWN)

    source_type = models.CharField(max_length=20, choices=FactSource.choices,
                                   default=FactSource.CALL)
    source_call = models.ForeignKey("crm.CallLog", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="facts_recorded")
    #: The exact words that support this fact. Required for call-sourced facts — the tool
    #: schemas make it a required argument, and `services.facts` refuses a confirmed write
    #: without it.
    evidence_text = models.TextField(blank=True)
    #: Index into CallLog.transcript_turns, so the dashboard can deep-link to the moment.
    evidence_turn_id = models.CharField(max_length=40, blank=True)

    #: 0.0–1.0. Values below services.facts.LOW_CONFIDENCE open a MemoryReviewItem instead
    #: of quietly landing as fact.
    confidence = models.FloatField(default=0.0)
    #: True ONLY when the caller explicitly confirmed it (read-back, or an unambiguous
    #: statement) or an authorised human edited it. Never set from a model's inference.
    explicitly_confirmed = models.BooleanField(default=False)

    status = models.CharField(max_length=12, choices=FactStatus.choices,
                              default=FactStatus.ACTIVE, db_index=True)
    superseded_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="supersedes")

    first_seen_at = models.DateTimeField(default=timezone.now)
    last_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_by = _user_fk("lead_facts_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()  # .for_tenant(t)

    class Meta:
        ordering = ["-last_confirmed_at", "-first_seen_at", "-id"]
        indexes = [
            # The retrieval service's hot path: "active facts for this lead, best first".
            models.Index(fields=["lead", "status", "category"], name="idx_fact_lead_status_cat"),
            models.Index(fields=["tenant", "fact_key"], name="idx_fact_tenant_key"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["lead", "fact_key"],
                condition=models.Q(status="active"),
                name="uniq_active_fact_per_lead_key",
            ),
            # Invariant 1, at the database: an AI guess can never be stored as confirmed,
            # whatever a future caller passes.
            models.CheckConstraint(
                check=~models.Q(source_type="ai_inference", explicitly_confirmed=True),
                name="ck_ai_inference_never_confirmed",
            ),
        ]

    def __str__(self):
        return f"LeadFact<{self.fact_key}={self.normalised_value or self.fact_value!r} {self.status}>"

    @property
    def is_active(self) -> bool:
        return self.status == FactStatus.ACTIVE


# ─────────────────────────── memory timeline ───────────────────────────

class MemoryEventType(models.TextChoices):
    """P4-02's required event vocabulary."""
    FACT_ADDED = "fact_added", "Fact added"
    FACT_CONFIRMED = "fact_confirmed", "Fact confirmed"
    FACT_CORRECTED = "fact_corrected", "Fact corrected"
    FACT_DISPUTED = "fact_disputed", "Fact disputed"
    PREFERENCE_RECORDED = "preference_recorded", "Preference recorded"
    OBJECTION_RECORDED = "objection_recorded", "Objection recorded"
    COMMITMENT_RECORDED = "commitment_recorded", "Commitment recorded"
    FOLLOWUP_REQUESTED = "followup_requested", "Follow-up requested"
    APPOINTMENT_BOOKED = "appointment_booked", "Appointment booked"
    APPOINTMENT_RESCHEDULED = "appointment_rescheduled", "Appointment rescheduled"
    APPOINTMENT_CANCELLED = "appointment_cancelled", "Appointment cancelled"
    CONTACT_CORRECTED = "contact_corrected", "Contact detail corrected"
    CONSENT_CHANGED = "consent_changed", "Consent changed"
    STAGE_CHANGED = "stage_changed", "Relationship stage changed"
    NEXT_ACTION_SET = "next_action_set", "Next best action set"
    CALL_COMPLETED = "call_completed", "Call completed"
    MESSAGE_SENT = "message_sent", "Message sent"
    NOTE_ADDED = "note_added", "Note added"
    DNC_MARKED = "dnc_marked", "Marked do-not-contact"


class LeadMemoryEvent(models.Model):
    """Append-only relationship timeline (P4-02).

    Strictly insert-only: `save()` refuses to update an existing row. That is the whole
    point of the table — if a later call could rewrite "they said Tuesday", the record would
    be worth nothing in a dispute. `payload` carries {"old": ..., "new": ..., "evidence": ...}
    so the diff survives even if the referenced fact rows are later archived.
    """

    tenant = _tenant_fk("lead_memory_events")
    lead = models.ForeignKey("crm.Lead", on_delete=models.CASCADE, related_name="memory_events")
    event_type = models.CharField(max_length=32, choices=MemoryEventType.choices, db_index=True)

    call = models.ForeignKey("crm.CallLog", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="memory_events")
    fact = models.ForeignKey(LeadFact, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="events")
    appointment = models.ForeignKey("crm.Appointment", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="memory_events")

    #: One human-readable line for the timeline UI ("Budget corrected: 500k → 650k").
    summary = models.CharField(max_length=300, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    source_type = models.CharField(max_length=20, choices=FactSource.choices,
                                   default=FactSource.CALL)
    actor = _user_fk("lead_memory_events")

    occurred_at = models.DateTimeField(default=timezone.now, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t)

    class Meta:
        ordering = ["-occurred_at", "-id"]
        indexes = [
            models.Index(fields=["lead", "-occurred_at"], name="idx_memevent_lead_time"),
            models.Index(fields=["lead", "event_type"], name="idx_memevent_lead_type"),
        ]

    def __str__(self):
        return f"MemoryEvent<{self.event_type} lead={self.lead_id} @ {self.occurred_at:%Y-%m-%d}>"

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise ImmutableRecordError(
                "LeadMemoryEvent is append-only — record a new event instead of editing "
                f"event {self.pk}."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableRecordError(
            "LeadMemoryEvent is append-only — timeline rows are never deleted individually. "
            "(Deleting the parent Lead still cascades, which is the intended erasure path.)"
        )


# ─────────────────────── first / latest interaction ───────────────────────

class LeadFirstInteraction(models.Model):
    """The original relationship context, frozen (P4-03).

    Created once at intake from the form/import data, then SEALED after the first contact
    resolves. Before sealing, only the first-contact outcome fields may be written (the
    result genuinely isn't knowable at intake); after sealing, `save()` refuses everything.
    This is what makes "prevent later updates from deleting the original snapshot" true in
    code rather than in a comment.
    """

    tenant = _tenant_fk("lead_first_interactions")
    lead = models.OneToOneField("crm.Lead", on_delete=models.CASCADE,
                                related_name="first_interaction")

    # ── captured at intake, immutable from the moment the row exists ──
    original_source = models.CharField(max_length=32, blank=True)
    original_message = models.TextField(blank=True)
    original_service_interest = models.CharField(max_length=20, blank=True)
    original_source_page = models.URLField(blank=True)
    campaign = models.ForeignKey("crm.Campaign", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="first_interactions")
    campaign_key = models.CharField(max_length=120, blank=True)
    utm_source = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=120, blank=True)
    urgency = models.CharField(max_length=40, blank=True)
    location = models.CharField(max_length=255, blank=True)
    budget_text = models.CharField(max_length=120, blank=True)
    expectation = models.TextField(blank=True)
    objection = models.TextField(blank=True)
    #: {"voice": bool, "sms": bool, "email": bool} exactly as it stood at intake.
    consent_snapshot = models.JSONField(default=dict, blank=True)

    # ── written once, when the first contact resolves; then the row seals ──
    first_contact_result = models.CharField(max_length=40, blank=True)
    first_contact_call = models.ForeignKey("crm.CallLog", null=True, blank=True,
                                           on_delete=models.SET_NULL,
                                           related_name="first_interactions")
    first_contact_at = models.DateTimeField(null=True, blank=True)

    sealed_at = models.DateTimeField(null=True, blank=True)
    occurred_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t)

    #: The only fields an update may touch, and only while unsealed.
    _POST_CREATE_WRITABLE = frozenset({
        "first_contact_result", "first_contact_call", "first_contact_call_id",
        "first_contact_at", "sealed_at",
    })

    class Meta:
        verbose_name = "Lead first interaction"

    def __str__(self):
        return f"FirstInteraction<lead={self.lead_id} sealed={bool(self.sealed_at)}>"

    def save(self, *args, **kwargs):
        # Popped FIRST and unconditionally: it must never reach Model.save(), and the seal
        # write itself sets `sealed_at` before saving, so a branch-local pop would both leak
        # the kwarg on the create path and make sealing impossible on the update path.
        sealing = kwargs.pop("_sealing", False)
        if self.pk is not None and not self._state.adding:
            # `sealed_at` is already stamped on the row that performs the seal, so the guard
            # has to trust the explicit flag rather than the field it is about to write.
            if self.sealed_at is not None and not sealing:
                raise ImmutableRecordError(
                    f"LeadFirstInteraction {self.pk} is sealed — the original enquiry may "
                    "never be rewritten. Record the change as a LeadFact + LeadMemoryEvent."
                )
            fields = kwargs.get("update_fields")
            if fields is None:
                raise ImmutableRecordError(
                    "LeadFirstInteraction updates must pass update_fields limited to "
                    f"{sorted(self._POST_CREATE_WRITABLE)} — a full save() would rewrite "
                    "the frozen intake snapshot."
                )
            illegal = set(fields) - self._POST_CREATE_WRITABLE
            if illegal:
                raise ImmutableRecordError(
                    f"LeadFirstInteraction fields {sorted(illegal)} are frozen after creation."
                )
        super().save(*args, **kwargs)

    def seal(self, *, result: str = "", call=None, when=None):
        """Record the first-contact outcome and freeze the row for good. Idempotent.

        This is the ONLY caller allowed to pass `_sealing` — it is the one write that
        legitimately happens at the moment `sealed_at` becomes non-null.
        """
        if self.sealed_at is not None:
            return self
        self.first_contact_result = result or self.first_contact_result
        if call is not None:
            self.first_contact_call = call
        self.first_contact_at = when or timezone.now()
        self.sealed_at = timezone.now()
        self.save(update_fields=["first_contact_result", "first_contact_call",
                                 "first_contact_at", "sealed_at"],
                  _sealing=True)
        return self


class LeadLatestInteraction(models.Model):
    """The current operational snapshot (P4-04) — deliberately the one MUTABLE table here.

    It answers "what does the rep need to know right now?" in one row, so prompt assembly
    and the dashboard don't have to re-derive it from the whole timeline on every read.
    Nothing is lost by overwriting it: every value it holds was already written immutably as
    a LeadFact and a LeadMemoryEvent first. This is a cache with a clear source of truth.

    P4-04 also requires latest-confirmed information to outrank older history in the prompt;
    `services.retrieval` reads this table before it reads anything else.
    """

    tenant = _tenant_fk("lead_latest_interactions")
    lead = models.OneToOneField("crm.Lead", on_delete=models.CASCADE,
                                related_name="latest_interaction")

    latest_call = models.ForeignKey("crm.CallLog", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="latest_snapshots")
    latest_outcome = models.CharField(max_length=40, blank=True)
    latest_channel = models.CharField(max_length=20, blank=True)  # call / sms / email
    latest_at = models.DateTimeField(null=True, blank=True, db_index=True)

    #: [{"fact_key", "value", "confidence", "call_id"}] — the confirmed requirement set.
    confirmed_requirements = models.JSONField(default=list, blank=True)
    current_objection = models.CharField(max_length=300, blank=True)
    sentiment = models.CharField(max_length=40, blank=True)

    next_appointment = models.ForeignKey("crm.Appointment", null=True, blank=True,
                                         on_delete=models.SET_NULL, related_name="latest_snapshots")
    promised_followup = models.CharField(max_length=300, blank=True)
    promised_followup_at = models.DateTimeField(null=True, blank=True)
    #: [{"question", "asked_on_call_id"}] — things the caller asked that we did not answer.
    unresolved_questions = models.JSONField(default=list, blank=True)
    contact_preference = models.CharField(max_length=120, blank=True)

    next_best_action = models.CharField(max_length=120, blank=True)
    next_best_action_reason = models.TextField(blank=True)
    next_best_action_confidence = models.FloatField(default=0.0)
    relationship_stage = models.CharField(max_length=40, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()  # .for_tenant(t)

    class Meta:
        verbose_name = "Lead latest interaction"

    def __str__(self):
        return f"LatestInteraction<lead={self.lead_id} {self.latest_outcome or '—'}>"


# ─────────────────────────── review queue ───────────────────────────

class ReviewKind(models.TextChoices):
    CONFLICT = "conflict", "Conflicts with a confirmed fact"
    LOW_CONFIDENCE = "low_confidence", "Low-confidence extraction"
    NEEDS_READBACK = "needs_readback", "Critical value never read back"
    UNVERIFIED_IDENTITY = "unverified_identity", "Identity change not confirmed"


class ReviewStatus(models.TextChoices):
    OPEN = "open", "Open"
    ACCEPTED = "accepted", "Accepted"
    REJECTED = "rejected", "Rejected"
    SUPERSEDED = "superseded", "Superseded by a later call"


class MemoryReviewItem(models.Model):
    """A proposed memory change a human must adjudicate (P4-05, P4-08).

    Two producers: mid-call conflict detection (the caller's new answer disagrees with an
    already-confirmed fact) and post-call extraction (the model was not confident enough).
    Nothing here has been applied to LeadFact yet — accepting an item is what writes it,
    which is how "no AI-generated assumption may be saved as a confirmed lead fact" holds
    even for the extraction path.
    """

    tenant = _tenant_fk("memory_review_items")
    lead = models.ForeignKey("crm.Lead", on_delete=models.CASCADE, related_name="review_items")
    kind = models.CharField(max_length=24, choices=ReviewKind.choices, db_index=True)

    #: The candidate value, in the same shape services.facts.record_fact() accepts, so
    #: accepting an item is a straight hand-off rather than a re-parse.
    proposed = models.JSONField(default=dict, blank=True)
    conflicting_fact = models.ForeignKey(LeadFact, null=True, blank=True,
                                         on_delete=models.SET_NULL, related_name="review_items")
    source_call = models.ForeignKey("crm.CallLog", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="review_items")
    evidence_text = models.TextField(blank=True)
    confidence = models.FloatField(default=0.0)

    status = models.CharField(max_length=12, choices=ReviewStatus.choices,
                              default=ReviewStatus.OPEN, db_index=True)
    resolution_note = models.CharField(max_length=300, blank=True)
    resolved_by = _user_fk("memory_reviews_resolved")
    resolved_at = models.DateTimeField(null=True, blank=True)
    #: The Task raised so this doesn't rely on someone happening to open the queue.
    task = models.ForeignKey("crm.Task", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="review_items")

    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()  # .for_tenant(t)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "status", "-created_at"],
                         name="idx_review_tenant_status"),
        ]

    def __str__(self):
        return f"MemoryReviewItem<{self.kind} lead={self.lead_id} {self.status}>"


# ─────────────────── custom AI questions (P4-09 … P4-16) ───────────────────
# Defined in `questions.py` — that layer is big enough to deserve its own module, and mixing
# it into the memory models above would make both harder to follow. Re-exported here so
# Django's app registry picks them up and so `from intelligence.models import AIQuestion`
# works the way every other model in this app does.

from intelligence.questions import (  # noqa: E402,F401  (import position is required)
    CHOICE_TYPES,
    READBACK_TYPES,
    AIQuestion,
    AIQuestionRevision,
    AnswerStatus,
    AnswerType,
    AnswerValidationAttempt,
    CallDirection,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
    QuestionSetKind,
)

# ────────── call notes, appointment briefs, question analytics (P4-17, P4-19, P4-21) ──────────
from intelligence.notes_models import (  # noqa: E402,F401
    AppointmentBrief,
    CallNote,
    QuestionStatDaily,
)
