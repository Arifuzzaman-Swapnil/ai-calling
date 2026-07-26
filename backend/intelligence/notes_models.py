"""
Call notes, appointment briefs and question analytics (roadmap P4-17, P4-19, P4-21).

Three models, one shared idea: **separate what we KNOW from what we THINK.**

`CallNote` is the clearest case. The old post-call summary was a single prose blob in
`CallLog.summary` where "the caller confirmed a £700k budget" and "the caller seems motivated
by schools" read identically — one is a fact with a quote behind it, the other is a model's
read of someone's tone. P4-17 requires those to be visibly different, so the note is stored
as four labelled sections and rendered that way everywhere.

`AppointmentBrief` carries the same discipline to the rep who takes the meeting, and
`QuestionStatDaily` is the rollup behind P4-21's analytics.
"""
from django.db import models
from django.utils import timezone

from crm.models import TenantScopedManager, _tenant_fk, _user_fk


class CallNote(models.Model):
    """The structured post-call note (P4-17).

    Four representations, because they have genuinely different consumers:

      short_summary  one or two lines for a dashboard row
      crm_note       human-readable prose a rep pastes into a CRM
      structured     the JSON below, which the appointment brief and analytics read
      (the model itself is the JSON output the roadmap asks for)

    `structured` shape — the provenance separation P4-17 mandates:
        {"purpose", "outcome",
         "confirmed":   [{"label","value","evidence","source_call_id"}],
         "unconfirmed": [{"label","value","evidence","confidence"}],
         "interpretation": [{"claim","basis"}],
         "outstanding": [{"question","asked_on_call_id"}],
         "questions":   [{"question","answer","status","confirmed"}],
         "corrections": [...], "objections": [...], "preferences": [...],
         "commitments": {"lead": [...], "business": [...]},
         "appointment": {...} | null, "next_action": {...}}
    """

    tenant = _tenant_fk("call_notes")
    call_log = models.OneToOneField("crm.CallLog", on_delete=models.CASCADE,
                                    related_name="note")
    lead = models.ForeignKey("crm.Lead", on_delete=models.CASCADE, related_name="call_notes")

    short_summary = models.CharField(max_length=400, blank=True)
    crm_note = models.TextField(blank=True)
    structured = models.JSONField(default=dict, blank=True)

    #: Counts so a list view can show "3 confirmed · 2 unverified" without loading the JSON.
    confirmed_count = models.PositiveSmallIntegerField(default=0)
    unconfirmed_count = models.PositiveSmallIntegerField(default=0)
    outstanding_count = models.PositiveSmallIntegerField(default=0)

    generated_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ["-generated_at"]

    def __str__(self):
        return f"CallNote<call={self.call_log_id}>"


class AppointmentBrief(models.Model):
    """Everything the human rep needs before the meeting (P4-19).

    Regenerated rather than edited: it is a VIEW of the lead's memory and answers at a moment
    in time, so when the underlying data changes the right move is to rebuild it, not to
    reconcile an edited copy against new facts. `version` increments on each rebuild so a
    printed brief can be matched to what it was generated from.

    `content` shape:
        {"identity", "original_enquiry", "first_interaction", "latest_interaction",
         "questions": [...], "confirmed_requirements": [...], "objections": [...],
         "motivation", "budget", "timeline", "communication_preference",
         "commitments": {...}, "open_questions": [...], "missing_required": [...],
         "recommended_next_step", "links": {"call_id","transcript_available","recording_available"}}
    """

    tenant = _tenant_fk("appointment_briefs")
    appointment = models.OneToOneField("crm.Appointment", on_delete=models.CASCADE,
                                       related_name="brief")
    lead = models.ForeignKey("crm.Lead", on_delete=models.CASCADE,
                             related_name="appointment_briefs")
    source_call = models.ForeignKey("crm.CallLog", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="briefs")
    question_set = models.ForeignKey("intelligence.QuestionSet", null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="briefs")

    content = models.JSONField(default=dict, blank=True)
    #: Required questions with no answer at booking time — P4-20 says show these clearly.
    missing_required = models.JSONField(default=list, blank=True)

    version = models.PositiveIntegerField(default=1)
    generated_at = models.DateTimeField(default=timezone.now)
    generated_by = _user_fk("appointment_briefs_generated")

    objects = TenantScopedManager()

    class Meta:
        ordering = ["-generated_at"]

    def __str__(self):
        return f"AppointmentBrief<appt={self.appointment_id} v{self.version}>"


class QuestionStatDaily(models.Model):
    """One question's performance on one day (P4-21).

    A rollup rather than live aggregation: the analytics view slices by question, version and
    date range across every answer a tenant has ever collected, and scanning
    `CallQuestionAnswer` for that on every page load gets slow exactly when a tenant is
    successful enough to care about the numbers.

    Keyed on question + version + day so the roadmap's "compare question versions" is a
    GROUP BY rather than a reconstruction.
    """

    tenant = _tenant_fk("question_stats")
    question = models.ForeignKey("intelligence.AIQuestion", on_delete=models.CASCADE,
                                 related_name="daily_stats")
    question_version = models.PositiveIntegerField(default=1)
    day = models.DateField(db_index=True)

    # ── volumes ──
    selected = models.PositiveIntegerField(default=0)   # appeared in a call plan
    asked = models.PositiveIntegerField(default=0)      # actually put to a caller
    answered = models.PositiveIntegerField(default=0)
    partial = models.PositiveIntegerField(default=0)
    refused = models.PositiveIntegerField(default=0)
    unknown = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)    # already known
    confirmed = models.PositiveIntegerField(default=0)
    conflicts = models.PositiveIntegerField(default=0)

    #: Rejected attempts before an accepted answer — the clearest "this question confuses
    #: people" signal there is.
    failed_attempts = models.PositiveIntegerField(default=0)
    #: Calls where this question was asked and the call ended with a booking.
    booked_after = models.PositiveIntegerField(default=0)
    #: Calls where this question was asked and the caller hung up before the call completed.
    dropped_after = models.PositiveIntegerField(default=0)
    #: Summed answer time and its sample count — stored as a total rather than an average so
    #: days can be aggregated without weighting errors (P4-21).
    answer_seconds_total = models.FloatField(default=0.0)
    answer_seconds_count = models.PositiveIntegerField(default=0)
    #: The question's position in the set on the day, so P4-21's "compare ordering" is a
    #: GROUP BY rather than a reconstruction from history.
    display_order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ["-day", "question_id"]
        constraints = [
            models.UniqueConstraint(fields=["question", "question_version", "day"],
                                    name="uniq_question_stat_per_day"),
        ]
        indexes = [
            models.Index(fields=["tenant", "day"], name="idx_qstat_tenant_day"),
        ]

    def __str__(self):
        return f"QuestionStat<{self.question_id} v{self.question_version} {self.day}>"
