"""
Question builder, set management and answer views (P4-09, P4-11, P4-15, P4-16).

Authoring is tenant-admin only — these decide what the AI says to customers, so they sit
behind the same gate as prompts and templates. Reading answers is available to any
authenticated tenant member, because a rep needs the lead profile to do their job.
"""
import logging

from django.db.models import Count, Max, Q
from rest_framework import generics, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import CallLog, Lead
from intelligence.question_serializers import (
    AIQuestionRevisionSerializer,
    AIQuestionSerializer,
    CallQuestionAnswerSerializer,
    QuestionSetSerializer,
)
from intelligence.questions import (
    AIQuestion,
    AnswerStatus,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import answers as answer_service
from tenants import audit
from tenants.permissions import IsTenantAdmin
from tenants.utils import require_tenant

logger = logging.getLogger(__name__)


# ─────────────────────────── questions (P4-09) ───────────────────────────

class QuestionListCreate(generics.ListCreateAPIView):
    serializer_class = AIQuestionSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]
    pagination_class = None

    def get_queryset(self):
        qs = (AIQuestion.objects.for_tenant(require_tenant(self.request))
              .annotate(answer_count=Count("answers", distinct=True),
                        set_count=Count("set_items", distinct=True)))
        if self.request.query_params.get("archived") not in ("1", "true"):
            qs = qs.filter(is_archived=False)
        return qs.order_by("display_order", "id")

    def perform_create(self, serializer):
        tenant = require_tenant(self.request)
        # Append to the end rather than colliding on 0 — a new question should not silently
        # jump ahead of questions someone deliberately ordered.
        next_order = (AIQuestion.objects.filter(tenant=tenant)
                      .aggregate(m=Max("display_order"))["m"] or 0) + 1
        question = serializer.save(tenant=tenant, created_by=self.request.user,
                                   display_order=next_order, version=1)
        audit.log("question.create", request=self.request, tenant=tenant,
                  target_type="ai_question", target_id=question.id,
                  key=question.internal_key)


class QuestionDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AIQuestionSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]

    def get_queryset(self):
        return (AIQuestion.objects.for_tenant(require_tenant(self.request))
                .annotate(answer_count=Count("answers", distinct=True),
                          set_count=Count("set_items", distinct=True)))

    def perform_update(self, serializer):
        question = self.get_object()
        # Only a change to what the caller HEARS (or how the answer is read) makes a new
        # version. Reordering or renaming the internal title does not — versioning those
        # would flood the history with changes no caller could ever notice.
        changed = [f for f in AIQuestion.VERSIONED_FIELDS
                   if f in serializer.validated_data
                   and serializer.validated_data[f] != getattr(question, f)]
        if changed:
            question.snapshot_revision(
                reason=f"edited: {', '.join(changed)}", actor=self.request.user)
            serializer.save(version=question.version + 1)
        else:
            serializer.save()
        audit.log("question.update", request=self.request, tenant=question.tenant,
                  target_type="ai_question", target_id=question.id,
                  key=question.internal_key, versioned_fields=changed)

    def perform_destroy(self, instance):
        """Archive, never delete. `CallQuestionAnswer.question` is PROTECT: historical answers
        must keep pointing at a real question, or the call record becomes unreadable."""
        instance.is_archived = True
        instance.is_active = False
        instance.save(update_fields=["is_archived", "is_active", "updated_at"])
        QuestionSetItem.objects.filter(question=instance).delete()
        audit.log("question.archive", request=self.request, tenant=instance.tenant,
                  target_type="ai_question", target_id=instance.id,
                  key=instance.internal_key)


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_reorder(request):
    """Body: {"order": [question_id, ...]} — the new display order, first to last."""
    tenant = require_tenant(request)
    ids = request.data.get("order") or []
    if not isinstance(ids, list):
        return Response({"error": "order must be a list of question ids",
                         "code": "invalid_order"}, status=status.HTTP_400_BAD_REQUEST)

    owned = {q.id: q for q in AIQuestion.objects.for_tenant(tenant).filter(id__in=ids)}
    unknown = [i for i in ids if i not in owned]
    if unknown:
        # Fail rather than silently reordering the subset — a partial apply would leave the
        # user looking at an order they did not ask for.
        return Response({"error": "some questions were not found", "code": "unknown_question",
                         "ids": unknown}, status=status.HTTP_400_BAD_REQUEST)

    for position, qid in enumerate(ids, start=1):
        question = owned[qid]
        if question.display_order != position:
            question.display_order = position
            question.save(update_fields=["display_order", "updated_at"])
    audit.log("question.reorder", request=request, tenant=tenant,
              target_type="ai_question", target_id="", count=len(ids))
    return Response({"order": ids})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_restore(request, pk):
    """Un-archive a question."""
    tenant = require_tenant(request)
    question = AIQuestion.objects.for_tenant(tenant).filter(pk=pk).first()
    if question is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    question.is_archived = False
    question.save(update_fields=["is_archived", "updated_at"])
    audit.log("question.restore", request=request, tenant=tenant,
              target_type="ai_question", target_id=question.id)
    return Response(AIQuestionSerializer(question, context={"request": request}).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_revisions(request, pk):
    """Version history for one question (P4-11)."""
    tenant = require_tenant(request)
    question = AIQuestion.objects.for_tenant(tenant).filter(pk=pk).first()
    if question is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response({
        "current_version": question.version,
        "revisions": AIQuestionRevisionSerializer(
            question.revisions.all()[:50], many=True).data,
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_preview(request):
    """Preview the spoken wording and try a sample answer through the real validator (P4-09).

    Uses the same `validation.validate` the live call uses, so what the builder shows is what
    a caller would actually experience — a preview built on a second, "close enough" code
    path would be worse than no preview.
    """
    from intelligence.services import validation

    tenant = require_tenant(request)
    data = request.data or {}
    question_id = data.get("question_id")

    if question_id:
        question = AIQuestion.objects.for_tenant(tenant).filter(pk=question_id).first()
        if question is None:
            return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    else:
        # Unsaved draft from the builder — validate against an unsaved instance.
        serializer = AIQuestionSerializer(data=data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        question = AIQuestion(tenant=tenant, **{
            k: v for k, v in serializer.validated_data.items()
            if k not in ("campaign",)
        })

    spoken = [question.spoken_text(0)]
    spoken += [question.spoken_text(i + 1) for i in range(len(question.spoken_variations or []))]

    payload = {"spoken": spoken, "answer_type": question.answer_type}
    sample = (data.get("sample_answer") or "").strip()
    if sample:
        non_answer = validation.classify_non_answer(sample)
        if non_answer:
            payload["sample"] = {"ok": True, "outcome": non_answer,
                                 "message": "Recorded as a non-answer — never asked again."
                                            if non_answer == "refused" else
                                            "Recorded as 'they didn't know'."}
        else:
            result = validation.validate(question, sample, tenant=tenant)
            payload["sample"] = {
                "ok": result.ok, "normalised": result.normalised, "code": result.code,
                "message": result.message, "needs_readback": result.needs_readback,
            }
    return Response(payload)


# ─────────────────────────── question sets (P4-11) ───────────────────────────

class QuestionSetListCreate(generics.ListCreateAPIView):
    serializer_class = QuestionSetSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]
    pagination_class = None

    def get_queryset(self):
        return (QuestionSet.objects.for_tenant(require_tenant(self.request))
                .prefetch_related("items__question").order_by("-is_active", "name"))

    def perform_create(self, serializer):
        tenant = require_tenant(self.request)
        question_set = serializer.save(tenant=tenant, created_by=self.request.user)
        audit.log("question_set.create", request=self.request, tenant=tenant,
                  target_type="question_set", target_id=question_set.id,
                  name=question_set.name)


class QuestionSetDetail(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = QuestionSetSerializer
    permission_classes = [IsAuthenticated, IsTenantAdmin]

    def get_queryset(self):
        return (QuestionSet.objects.for_tenant(require_tenant(self.request))
                .prefetch_related("items__question"))

    def perform_update(self, serializer):
        question_set = serializer.save()
        audit.log("question_set.update", request=self.request, tenant=question_set.tenant,
                  target_type="question_set", target_id=question_set.id)

    def perform_destroy(self, instance):
        audit.log("question_set.delete", request=self.request, tenant=instance.tenant,
                  target_type="question_set", target_id=instance.id, name=instance.name)
        instance.delete()


@api_view(["PUT"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_set_items(request, pk):
    """Replace a set's membership and ordering in one call.

    Body: {"items": [{"question": id, "required_override": bool|null}, ...]} — order is the
    array order. Replace-whole rather than per-item patching because drag-and-drop reordering
    produces a whole new order, and applying it as N patches would leave the set briefly
    inconsistent if one failed.
    """
    tenant = require_tenant(request)
    question_set = QuestionSet.objects.for_tenant(tenant).filter(pk=pk).first()
    if question_set is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    rows = request.data.get("items")
    if not isinstance(rows, list):
        return Response({"error": "items must be a list", "code": "invalid_items"},
                        status=status.HTTP_400_BAD_REQUEST)

    wanted_ids = [r.get("question") for r in rows if isinstance(r, dict)]
    owned = {q.id: q for q in AIQuestion.objects.for_tenant(tenant)
             .filter(id__in=wanted_ids, is_archived=False)}
    unknown = [i for i in wanted_ids if i not in owned]
    if unknown:
        return Response({"error": "some questions were not found or are archived",
                         "code": "unknown_question", "ids": unknown},
                        status=status.HTTP_400_BAD_REQUEST)

    question_set.items.all().delete()
    for position, row in enumerate(rows, start=1):
        QuestionSetItem.objects.create(
            question_set=question_set, question=owned[row["question"]],
            display_order=position, required_override=row.get("required_override"),
        )
    audit.log("question_set.items", request=request, tenant=tenant,
              target_type="question_set", target_id=question_set.id, count=len(rows))
    question_set.refresh_from_db()
    return Response(QuestionSetSerializer(question_set, context={"request": request}).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_set_duplicate(request, pk):
    """Copy a set, its membership and its ordering (P4-11). The copy starts INACTIVE."""
    tenant = require_tenant(request)
    source = (QuestionSet.objects.for_tenant(tenant)
              .prefetch_related("items").filter(pk=pk).first())
    if source is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    name = (request.data.get("name") or f"{source.name} (copy)")[:160]
    if QuestionSet.objects.filter(tenant=tenant, name__iexact=name).exists():
        return Response({"error": f"A set called “{name}” already exists.",
                         "code": "duplicate_name"}, status=status.HTTP_400_BAD_REQUEST)

    copy = QuestionSet.objects.create(
        tenant=tenant, name=name, kind=source.kind, description=source.description,
        campaign=source.campaign, service_interest=source.service_interest,
        call_type=source.call_type, direction=source.direction,
        agent_name=source.agent_name,
        is_active=False, created_by=request.user,
    )
    QuestionSetItem.objects.bulk_create([
        QuestionSetItem(question_set=copy, question_id=item.question_id,
                        display_order=item.display_order,
                        required_override=item.required_override)
        for item in source.items.all()
    ])
    audit.log("question_set.duplicate", request=request, tenant=tenant,
              target_type="question_set", target_id=copy.id, source_id=source.id)
    copy.refresh_from_db()
    return Response(QuestionSetSerializer(copy, context={"request": request}).data,
                    status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def question_set_activate(request, pk):
    """Activate or deactivate a set. Body: {"active": bool}.

    Several sets may be active at once — `selection.active_set_for` picks the most specific
    match per call, so a campaign set and a general fallback coexist deliberately.
    """
    tenant = require_tenant(request)
    question_set = QuestionSet.objects.for_tenant(tenant).filter(pk=pk).first()
    if question_set is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    active = request.data.get("active", True)
    if active and not question_set.items.exists():
        return Response({"error": "Add at least one question before activating this set.",
                         "code": "empty_set"}, status=status.HTTP_400_BAD_REQUEST)

    question_set.is_active = bool(active)
    # Activating publishes a new edition of the set; bump the version so answers recorded
    # against it can be attributed to the exact edition that ran.
    if question_set.is_active:
        question_set.version += 1
    question_set.save(update_fields=["is_active", "version", "updated_at"])
    audit.log("question_set.activate", request=request, tenant=tenant,
              target_type="question_set", target_id=question_set.id,
              active=question_set.is_active, version=question_set.version)
    return Response(QuestionSetSerializer(question_set, context={"request": request}).data)


# ─────────────────────────── answers (P4-15, P4-16) ───────────────────────────

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def lead_answers(request, pk):
    """Every answer for a lead, newest first, plus what is still outstanding (P4-15).

    Filters: ?call=, ?question_set=, ?status=.
    """
    lead = Lead.objects.for_tenant(require_tenant(request)).filter(pk=pk).first()
    if lead is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    qs = (CallQuestionAnswer.objects.filter(lead=lead)
          .select_related("question", "call_log", "question_set", "edited_by"))
    for param, field in (("call", "call_log_id"), ("question_set", "question_set_id"),
                         ("status", "answer_status")):
        value = request.query_params.get(param)
        if value:
            qs = qs.filter(**{field: value})
    rows = list(qs)

    latest = answer_service.latest_by_question(lead)
    answered_keys = {a.question.internal_key for a in latest.values()
                     if a.answer_status in AnswerStatus.complete()}
    unanswered_required = [
        {"id": q.id, "key": q.internal_key, "title": q.title, "text": q.question_text}
        for q in AIQuestion.objects.for_tenant(lead.tenant).filter(
            is_required=True, is_active=True, is_archived=False)
        if q.internal_key not in answered_keys
    ]

    return Response({
        "results": CallQuestionAnswerSerializer(rows, many=True).data,
        "latest_ids": sorted(a.id for a in latest.values()),
        "unanswered_required": unanswered_required,
        "conflicts": sum(1 for a in rows if a.answer_status == AnswerStatus.CONFLICTS),
        "needs_confirmation": sum(1 for a in rows
                                  if a.answer_status == AnswerStatus.NEEDS_CONFIRMATION),
    })


@api_view(["PATCH"])
@permission_classes([IsAuthenticated, IsTenantAdmin])
def lead_answer_detail(request, pk, answer_id):
    """Edit one answer from the dashboard (P4-15).

    Body: {"action": "confirm"|"correct"|"note"|"memory", "value": ..., "note": ...,
           "include_in_memory": bool}
    """
    tenant = require_tenant(request)
    lead = Lead.objects.for_tenant(tenant).filter(pk=pk).first()
    if lead is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    answer = (CallQuestionAnswer.objects.filter(lead=lead, pk=answer_id)
              .select_related("question", "call_log").first())
    if answer is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    action = (request.data.get("action") or "").strip().lower()

    if action == "confirm":
        answer_service.confirm_answer(
            answer=answer, evidence_text=(request.data.get("evidence") or ""),
            actor=request.user)
    elif action == "correct":
        value = request.data.get("value")
        if value in (None, ""):
            return Response({"error": "value is required", "code": "missing_value"},
                            status=status.HTTP_400_BAD_REQUEST)
        result = answer_service.record_answer(
            question=answer.question, call_log=answer.call_log, lead=lead, tenant=tenant,
            raw_answer=str(value),
            evidence_text=(request.data.get("evidence")
                           or f"corrected in the dashboard by {request.user}"),
            confidence=1.0, explicitly_confirmed=True,
            question_set=answer.question_set, actor=request.user,
        )
        if not result.ok:
            return Response({"error": result.message, "code": result.code},
                            status=status.HTTP_400_BAD_REQUEST)
        answer = result.answer
    elif action in ("note", "memory"):
        if "internal_note" in request.data:
            answer.internal_note = str(request.data.get("internal_note") or "")[:2000]
        if "include_in_memory" in request.data:
            answer.include_in_memory = bool(request.data.get("include_in_memory"))
        answer.edited_by = request.user
        from django.utils import timezone as djtz

        answer.edited_at = djtz.now()
        answer.save(update_fields=["internal_note", "include_in_memory", "edited_by",
                                   "edited_at", "updated_at"])
    else:
        return Response({"error": "action must be confirm, correct, note or memory",
                         "code": "unknown_action"}, status=status.HTTP_400_BAD_REQUEST)

    audit.log(f"answer.{action}", request=request, tenant=tenant, target_type="answer",
              target_id=answer.id, lead_id=lead.id, question=answer.question.internal_key)
    return Response({"answer": CallQuestionAnswerSerializer(answer).data})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def call_questions(request, pk):
    """Plan vs actual for one call (P4-16).

    Returns what was planned, what was skipped and why, every answer, and the completion
    counts — so the call record shows not just what was collected but what wasn't, and why.
    """
    call_log = CallLog.objects.for_tenant(require_tenant(request)).filter(pk=pk).first()
    if call_log is None:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    plan = (call_log.script or {}).get("question_plan") or {}
    rows = (CallQuestionAnswer.objects.filter(call_log=call_log)
            .select_related("question", "question_set", "edited_by"))
    attempts = dict(
        call_log.validation_attempts.values("question_id")
        .annotate(n=Count("id")).values_list("question_id", "n")
    )

    return Response({
        "plan": plan,
        "answers": CallQuestionAnswerSerializer(rows, many=True).data,
        "failed_attempts": attempts,
        "completion": answer_service.completion_for_call(call_log),
    })
