"""
Custom AI questions and their answers (roadmap Phase 4, P4-09 … P4-16).

Kept in its own module rather than piled into `models.py` — that file owns the memory layer,
this one owns the question layer, and they are separate enough that mixing them would make
both harder to read. Django does not care which module a model lives in as long as it is
imported by the app (see the re-export at the bottom of `intelligence/models.py`).

THE INVARIANT THAT SHAPES EVERYTHING HERE
------------------------------------------
P4-13: "Never allow later question edits to change historical answer records."

A question is a living, editable thing — users reword it, retype it, reorder it. An answer is
a historical fact about one conversation. If the answer merely pointed at the question, then
rewording "What's your budget?" to "What price range are you considering?" would silently
rewrite what we asked six months of callers, and every stored answer would start describing a
question that was never spoken.

So `CallQuestionAnswer` SNAPSHOTS what was actually asked — `question_version`,
`question_text_snapshot` and the literal `spoken_question` — and `AIQuestion` bumps its
version and writes an `AIQuestionRevision` whenever a spoken-meaningful field changes. The FK
to the question survives for grouping and analytics; it is never the source of truth for what
was said.
"""
from django.db import models
from django.utils import timezone

from crm.models import TenantScopedManager, _tenant_fk, _user_fk


# ─────────────────────────── choices ───────────────────────────

class AnswerType(models.TextChoices):
    """The 15 answer types P4-09 requires. `validation.py` owns what each one accepts."""
    SHORT_TEXT = "short_text", "Short text"
    LONG_TEXT = "long_text", "Long text"
    YES_NO = "yes_no", "Yes / no"
    SINGLE_CHOICE = "single_choice", "Single choice"
    MULTI_CHOICE = "multi_choice", "Multiple choice"
    NUMBER = "number", "Number"
    CURRENCY = "currency", "Currency"
    DATE = "date", "Date"
    TIME = "time", "Time"
    DATETIME = "datetime", "Date and time"
    PHONE = "phone", "Phone"
    EMAIL = "email", "Email"
    ADDRESS = "address", "Address"
    RATING = "rating", "Rating"
    STRUCTURED = "structured", "Custom structured"


#: Types whose value must be read back to the caller before it counts as confirmed (P4-14).
#: Mis-hearing any of these has a real consequence — a bounced confirmation, a missed
#: appointment, a mis-qualified lead.
READBACK_TYPES = frozenset({
    AnswerType.EMAIL, AnswerType.PHONE, AnswerType.ADDRESS,
    AnswerType.DATE, AnswerType.TIME, AnswerType.DATETIME, AnswerType.CURRENCY,
})

#: Types that carry a caller-visible option list.
CHOICE_TYPES = frozenset({AnswerType.SINGLE_CHOICE, AnswerType.MULTI_CHOICE})


class AnswerStatus(models.TextChoices):
    """The 8 states P4-13 requires. The distinctions are operational, not cosmetic:
    NOT_ASKED means ask it next time, REFUSED means never ask it again, UNKNOWN means they
    genuinely didn't know, and SKIPPED means we already had the answer."""
    ANSWERED = "answered", "Answered"
    PARTIAL = "partial", "Partially answered"
    NOT_ASKED = "not_asked", "Not asked"
    SKIPPED = "skipped", "Skipped (already known)"
    REFUSED = "refused", "Refused"
    UNKNOWN = "unknown", "Unknown to the caller"
    NEEDS_CONFIRMATION = "needs_confirmation", "Needs confirmation"
    CONFLICTS = "conflicts", "Conflicts with existing information"

    @classmethod
    def complete(cls) -> frozenset:
        """Statuses that count a question as done — i.e. do not ask it again this call."""
        return frozenset({cls.ANSWERED, cls.SKIPPED, cls.REFUSED, cls.UNKNOWN})


class QuestionSetKind(models.TextChoices):
    """The workflows P4-11 names, plus CUSTOM."""
    BUYER = "buyer", "Buyer"
    SELLER = "seller", "Seller"
    RENTAL = "rental", "Rental"
    INVESTOR = "investor", "Investor"
    MORTGAGE = "mortgage", "Mortgage"
    SUPPORT = "support", "Support"
    APPOINTMENT_CONFIRMATION = "appointment_confirmation", "Appointment confirmation"
    FOLLOW_UP = "follow_up", "Follow-up"
    RE_ENGAGEMENT = "re_engagement", "Re-engagement"
    CUSTOM = "custom", "Custom"


class CallDirection(models.TextChoices):
    INBOUND = "inbound", "Inbound"
    OUTBOUND = "outbound", "Outbound"
    BOTH = "both", "Both"


# ─────────────────────────── question ───────────────────────────

class AIQuestion(models.Model):
    """A question the AI representative must ask (P4-09).

    `internal_key` is the stable identifier everything else joins on — analytics, condition
    rules referencing another answer, and the fact-skip check. It is deliberately separate
    from the primary key so a tenant can rebuild a question without orphaning its history,
    and separate from `question_text` so rewording does not break references.
    """

    tenant = _tenant_fk("ai_questions")
    title = models.CharField(max_length=160, help_text="Short internal name for the list view.")
    question_text = models.TextField(help_text="What the AI should ask, in natural speech.")
    #: Alternative phrasings for when the caller doesn't understand (P4-12 "rephrase").
    spoken_variations = models.JSONField(default=list, blank=True)
    internal_key = models.CharField(max_length=60, db_index=True)

    answer_type = models.CharField(max_length=20, choices=AnswerType.choices,
                                   default=AnswerType.SHORT_TEXT)
    #: [{"value": "...", "label": "..."}] for choice types; ignored otherwise.
    answer_options = models.JSONField(default=list, blank=True)
    #: {"min": n, "max": n, "min_length": n, "max_length": n, "scale": n} — see validation.py.
    validation_rules = models.JSONField(default=dict, blank=True)

    is_required = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, db_index=True)
    #: Archive rather than delete: historical answers must keep pointing at a real question.
    is_archived = models.BooleanField(default=False, db_index=True)
    display_order = models.PositiveIntegerField(default=0, db_index=True)

    # ── assignment (P4-09) ──
    campaign = models.ForeignKey("crm.Campaign", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="ai_questions")
    call_type = models.CharField(max_length=40, blank=True)
    service_interest = models.CharField(max_length=20, blank=True)
    appointment_type = models.CharField(max_length=40, blank=True)
    ask_on_inbound = models.BooleanField(default=True)
    ask_on_outbound = models.BooleanField(default=True)
    #: P4-10 "ask for confirmation when existing answers are stale". 0 = never goes stale.
    #: Some answers age (budget, timeline); others do not (how many bedrooms do you need).
    #: Re-confirming an unchanging answer wastes the caller's time, so this is opt-in.
    stale_after_days = models.PositiveSmallIntegerField(default=0)
    #: Nested all/any group — see services/conditions.py for the schema and operators.
    condition_rules = models.JSONField(default=dict, blank=True)

    version = models.PositiveIntegerField(default=1)
    created_by = _user_fk("ai_questions_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()  # .for_tenant(t)

    #: Changing any of these changes what the caller HEARS or how the answer is interpreted,
    #: so it must produce a new version + revision. Reordering, renaming the internal title,
    #: or toggling active does not — those do not alter the asked question.
    VERSIONED_FIELDS = ("question_text", "answer_type", "answer_options", "validation_rules",
                        "spoken_variations", "is_required")

    class Meta:
        ordering = ["display_order", "id"]
        indexes = [
            models.Index(fields=["tenant", "is_active", "display_order"],
                         name="idx_q_tenant_active_order"),
        ]
        constraints = [
            # internal_key is what condition rules and analytics join on, so it has to be
            # unambiguous inside a tenant. Keyed on tenant only (nullable) by the same
            # reasoning as crm.Campaign — it deliberately does not constrain unbackfilled rows.
            models.UniqueConstraint(fields=["tenant", "internal_key"],
                                    name="uniq_question_key_per_tenant"),
        ]

    def __str__(self):
        return f"{self.title} (v{self.version})"

    @property
    def requires_readback(self) -> bool:
        return self.answer_type in READBACK_TYPES

    def spoken_text(self, attempt: int = 0) -> str:
        """The wording to speak. `attempt` > 0 walks the variations, so a caller who didn't
        understand hears a genuinely different phrasing rather than the same sentence again
        (P4-12 "rephrase when the caller does not understand")."""
        variations = [v for v in (self.spoken_variations or []) if str(v).strip()]
        if attempt <= 0 or not variations:
            return self.question_text
        return str(variations[(attempt - 1) % len(variations)])

    def snapshot_revision(self, *, reason: str = "", actor=None) -> "AIQuestionRevision":
        """Freeze the CURRENT state as a revision. Call before applying an edit."""
        return AIQuestionRevision.objects.create(
            tenant=self.tenant, question=self, version=self.version,
            title=self.title, question_text=self.question_text,
            spoken_variations=self.spoken_variations, answer_type=self.answer_type,
            answer_options=self.answer_options, validation_rules=self.validation_rules,
            is_required=self.is_required, condition_rules=self.condition_rules,
            reason=reason[:300], created_by=actor,
        )


class AIQuestionRevision(models.Model):
    """An immutable prior version of a question (P4-11 "version history").

    Exists so a `CallQuestionAnswer` recorded against version 3 can still be shown next to
    the question as it was worded at version 3 — the snapshot on the answer covers the text,
    this covers everything else (options, validation, required-ness).
    """

    tenant = _tenant_fk("ai_question_revisions")
    question = models.ForeignKey(AIQuestion, on_delete=models.CASCADE, related_name="revisions")
    version = models.PositiveIntegerField()

    title = models.CharField(max_length=160, blank=True)
    question_text = models.TextField(blank=True)
    spoken_variations = models.JSONField(default=list, blank=True)
    answer_type = models.CharField(max_length=20, blank=True)
    answer_options = models.JSONField(default=list, blank=True)
    validation_rules = models.JSONField(default=dict, blank=True)
    is_required = models.BooleanField(default=False)
    condition_rules = models.JSONField(default=dict, blank=True)

    reason = models.CharField(max_length=300, blank=True)
    created_by = _user_fk("ai_question_revisions_created")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ["-version", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["question", "version"],
                                    name="uniq_question_revision_version"),
        ]

    def __str__(self):
        return f"{self.question_id} v{self.version}"


# ─────────────────────────── question sets ───────────────────────────

class QuestionSet(models.Model):
    """A reusable, versioned group of questions (P4-11)."""

    tenant = _tenant_fk("question_sets")
    name = models.CharField(max_length=160)
    kind = models.CharField(max_length=32, choices=QuestionSetKind.choices,
                            default=QuestionSetKind.CUSTOM)
    description = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=False, db_index=True)

    # ── assignment: which calls this set drives ──
    campaign = models.ForeignKey("crm.Campaign", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="question_sets")
    service_interest = models.CharField(max_length=20, blank=True)
    call_type = models.CharField(max_length=40, blank=True)
    direction = models.CharField(max_length=10, choices=CallDirection.choices,
                                 default=CallDirection.BOTH)
    #: P4-11 "assignment to campaigns or agents". The AI representative this set belongs to —
    #: matched against `TenantConfig.agent_name`, which is what the runtime actually knows
    #: about its own identity. Blank = any agent.
    agent_name = models.CharField(max_length=120, blank=True)

    questions = models.ManyToManyField(AIQuestion, through="intelligence.QuestionSetItem",
                                       related_name="question_sets")
    created_by = _user_fk("question_sets_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ["-is_active", "name"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"],
                                    name="uniq_question_set_name_per_tenant"),
        ]

    def __str__(self):
        return f"{self.name} v{self.version}"

    @property
    def usage_count(self) -> int:
        """How many calls have run this set — P4-11's "usage count"."""
        return CallQuestionAnswer.objects.filter(question_set=self).values("call_log").distinct().count()


class QuestionSetItem(models.Model):
    """Membership + per-set ordering. A question may belong to many sets (P4-11)."""

    question_set = models.ForeignKey(QuestionSet, on_delete=models.CASCADE, related_name="items")
    question = models.ForeignKey(AIQuestion, on_delete=models.CASCADE, related_name="set_items")
    display_order = models.PositiveIntegerField(default=0)
    #: NULL = inherit the question's own is_required; True/False overrides it for this set.
    #: A question can be optional in a nurture set and required in a booking set.
    required_override = models.BooleanField(null=True, blank=True)

    class Meta:
        ordering = ["display_order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["question_set", "question"],
                                    name="uniq_question_per_set"),
        ]

    def __str__(self):
        return f"{self.question_set_id}:{self.question_id}@{self.display_order}"

    @property
    def is_required(self) -> bool:
        return self.question.is_required if self.required_override is None else self.required_override


# ─────────────────────────── answers ───────────────────────────

class CallQuestionAnswer(models.Model):
    """One question's outcome on one call (P4-13).

    The snapshot fields are the point: `question_version`, `question_text_snapshot` and
    `spoken_question` record what was ACTUALLY asked, so editing the question later can never
    rewrite history. `spoken_question` differs from the snapshot when the agent had to
    rephrase — it is the literal sentence the caller heard.
    """

    tenant = _tenant_fk("call_question_answers")
    call_log = models.ForeignKey("crm.CallLog", on_delete=models.CASCADE,
                                 related_name="question_answers")
    lead = models.ForeignKey("crm.Lead", on_delete=models.CASCADE,
                             related_name="question_answers")
    question = models.ForeignKey(AIQuestion, on_delete=models.PROTECT,
                                 related_name="answers")
    question_set = models.ForeignKey(QuestionSet, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="answers")

    # ── immutable snapshot of what was asked ──
    question_version = models.PositiveIntegerField(default=1)
    question_text_snapshot = models.TextField(blank=True)
    spoken_question = models.TextField(blank=True)

    raw_answer = models.TextField(blank=True)
    normalised_answer = models.TextField(blank=True)
    answer_status = models.CharField(max_length=24, choices=AnswerStatus.choices,
                                     default=AnswerStatus.NOT_ASKED, db_index=True)

    confidence = models.FloatField(default=0.0)
    evidence_text = models.TextField(blank=True)
    transcript_turn_id = models.CharField(max_length=40, blank=True)
    explicitly_confirmed = models.BooleanField(default=False)

    #: P4-15: "Let users choose which answers should be included in future call memory."
    include_in_memory = models.BooleanField(default=True)
    internal_note = models.TextField(blank=True)
    #: Set when a dashboard user edited the answer after the call.
    edited_by = _user_fk("question_answers_edited")
    edited_at = models.DateTimeField(null=True, blank=True)

    #: P4-21 "answer time": stamped when the question is first put to the caller, so
    #: `answered_at - asked_at` is how long it took them to answer. A long one is the signal
    #: that a question is hard to answer on a phone call.
    asked_at = models.DateTimeField(null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()

    @property
    def answer_seconds(self) -> float | None:
        """How long the caller took to answer, or None when either end is unknown."""
        if not (self.asked_at and self.answered_at):
            return None
        return max(0.0, (self.answered_at - self.asked_at).total_seconds())

    class Meta:
        ordering = ["-answered_at", "-created_at", "-id"]
        indexes = [
            models.Index(fields=["lead", "question"], name="idx_answer_lead_question"),
            models.Index(fields=["call_log", "answer_status"], name="idx_answer_call_status"),
        ]
        constraints = [
            # One row per question per call: a re-answer UPDATES rather than accumulating, so
            # a caller who corrects themselves mid-question leaves one answer, not three.
            # Cross-call history is the sequence of these rows over the lead's calls.
            models.UniqueConstraint(fields=["call_log", "question"],
                                    name="uniq_answer_per_call_question"),
        ]

    def __str__(self):
        return f"Answer<{self.question_id} {self.answer_status}>"

    @property
    def is_complete(self) -> bool:
        return self.answer_status in AnswerStatus.complete()


class AnswerValidationAttempt(models.Model):
    """A rejected answer attempt (P4-14 "record failed validation attempts").

    Kept separately from the answer so the accepted value stays clean while the struggle is
    still visible — three failed attempts at an email is the single best signal that a
    question is badly worded or the TTS is mangling it, which is what P4-21 reports on.
    """

    tenant = _tenant_fk("answer_validation_attempts")
    call_log = models.ForeignKey("crm.CallLog", on_delete=models.CASCADE,
                                 related_name="validation_attempts")
    question = models.ForeignKey(AIQuestion, on_delete=models.CASCADE,
                                 related_name="validation_attempts")
    answer = models.ForeignKey(CallQuestionAnswer, null=True, blank=True,
                               on_delete=models.CASCADE, related_name="attempts")
    raw_value = models.TextField(blank=True)
    error_code = models.CharField(max_length=60, blank=True)
    error_message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    objects = TenantScopedManager()

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Attempt<{self.question_id} {self.error_code}>"
