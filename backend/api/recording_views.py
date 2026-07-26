"""
Operator recording lifecycle actions (Phase 3, P3-07).

Two endpoints the dashboard needs and the platform previously had no equivalent of at all:
retry a failed ingestion, and delete stored audio with confirmation and an audit trail.

Both use a two-tier permission check mirroring log_views._scope: platform staff may act on
any tenant's call (and the cross-tenant use is audited), otherwise the call must belong to
the caller's own tenant.
"""
import logging

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from api.errors import ErrorCategory, structured_error
from crm.models import CallLog
from tenants import audit, flags
from tenants.utils import tenant_for_user

logger = logging.getLogger(__name__)


def _resolve_call(request, pk):
    """(call, error_response). Cross-tenant returns 404, never 403 — a 403 confirms the call
    exists, which is itself a disclosure."""
    staff = bool(getattr(request.user, "is_staff", False))
    qs = CallLog.objects.select_related("tenant", "lead")
    call = qs.filter(pk=pk).first()
    if call is None:
        return None, Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)

    if staff:
        own = tenant_for_user(request.user)
        if own is None or call.tenant_id != getattr(own, "id", None):
            audit.log("platform.cross_tenant_action", request=request, tenant=call.tenant,
                      target_type="call_log", target_id=call.id, path=request.path)
        return call, None

    tenant = tenant_for_user(request.user)
    if tenant is None or call.tenant_id != tenant.id:
        return None, Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return call, None


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def recording_retry(request, pk):
    """Re-attempt a failed recording ingestion.

    Refusals are explicit status codes, never a false success:
      * `unsafe_url`      → 409. The URL is still unsafe; the ledger correctly marked this
                            FAILED_FINAL and a retry would just re-run the security check.
      * deleted/expired   → 409. There is nothing to fetch and the operator should know.
      * a live store lease→ 202 "already running", so a double-click does not look like a
                            second dispatch that silently did nothing.
      * `force: true`     → audited reset of the ledger row before dispatch.
    """
    call, err = _resolve_call(request, pk)
    if err:
        return err

    if not flags.is_enabled("recording_ingestion", tenant=call.tenant):
        return Response(
            structured_error("FEATURE_DISABLED", ErrorCategory.POLICY_DENIAL,
                             "Recording ingestion is currently disabled by an operator."),
            status=status.HTTP_403_FORBIDDEN)

    # "Already stored" means the audio is USABLE, not merely that a file is attached
    # (Phase 3 remediation S17). A row that failed verification could keep a stale object,
    # so this branch answered `{"queued": false, "detail": "already stored"}` for exactly
    # the rows the dashboard was offering a Retry button on — the operator clicked, got a
    # success-shaped response, and nothing happened. S17's other half stops new rows from
    # reaching that state; this keeps retry working for the ones already in it.
    if call.recording_file and call.recording_status not in ("failed", "pending"):
        return Response({"queued": False, "status": call.recording_status,
                         "detail": "already stored"})
    if call.recording_error == CallLog.RecordingError.UNSAFE_URL:
        return Response(
            structured_error("UNSAFE_URL", ErrorCategory.SECURITY_FAILURE,
                             "This recording was blocked by a security check and cannot be "
                             "retried."),
            status=status.HTTP_409_CONFLICT)
    if call.recording_deleted_at or call.recording_status in ("deleted", "expired"):
        return Response(
            structured_error("RECORDING_GONE", ErrorCategory.CONFLICT,
                             "This recording was removed and cannot be re-fetched."),
            status=status.HTTP_409_CONFLICT)

    from crm.models import IdempotencyRecord, IdempotencyStatus

    key = f"cl{call.pk}"
    existing = IdempotencyRecord.objects.filter(operation="recording:store",
                                                idempotency_key=key).first()
    force = bool(request.data.get("force"))

    if existing and existing.status == IdempotencyStatus.PROCESSING and not force:
        if existing.locked_until and existing.locked_until > timezone.now():
            return Response({"queued": False, "status": call.recording_status,
                             "detail": "a store is already running"},
                            status=status.HTTP_202_ACCEPTED)

    if force and existing and existing.status != IdempotencyStatus.SUCCEEDED:
        # Operator-authorized ledger reset. Audited because it deliberately bypasses a guard.
        IdempotencyRecord.objects.filter(pk=existing.pk).update(
            status=IdempotencyStatus.EXPIRED, locked_until=None, updated_at=timezone.now())
        audit.log("recording.idempotency_reset", request=request, tenant=call.tenant,
                  target_type="call_log", target_id=call.pk)

    if call.provider == "twilio" and not (call.recording_source_url or call.recording_url):
        return Response(
            structured_error("NO_SOURCE_URL", ErrorCategory.PERMANENT_EXTERNAL_FAILURE,
                             "The provider's recording link is no longer available, so this "
                             "call cannot be re-fetched."),
            status=status.HTTP_409_CONFLICT)

    from voice.recording import retry_store_recording_task

    # Optimistic: flip to pending so the UI shows the spinner immediately rather than
    # appearing to do nothing until the worker picks the task up.
    call.recording_status = "pending"
    call.recording_error = ""
    call.save(update_fields=["recording_status", "recording_error"])

    result = retry_store_recording_task.delay(call.pk, force=force)
    audit.log("recording.retry", request=request, tenant=call.tenant,
              target_type="call_log", target_id=call.pk, provider=call.provider, forced=force)
    return Response({"queued": True, "status": "pending",
                     "task_id": getattr(result, "id", "") or "", "detail": ""})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def recording_delete(request, pk):
    """Delete the stored audio for a call. Staff only.

    A separate POST route rather than a DELETE verb on the streaming GET at
    api.views.call_recording: mixing a media stream and a destructive action in one view is
    poor, and some proxies strip DELETE bodies — which would silently drop the confirmation
    and turn a guarded action into an unguarded one.

    Removes the AUDIO ONLY. The CallLog, its transcript, summary and timeline all survive —
    the confirmation copy in the UI says exactly that, and this must keep matching it.
    """
    if not getattr(request.user, "is_staff", False):
        return Response({"error": "staff only"}, status=status.HTTP_403_FORBIDDEN)

    call, err = _resolve_call(request, pk)
    if err:
        return err

    reason = (request.data.get("reason") or "").strip()
    if not reason:
        return Response(
            structured_error("REASON_REQUIRED", ErrorCategory.VALIDATION_ERROR,
                             "A reason is required — deleting audio is not reversible."),
            status=status.HTTP_400_BAD_REQUEST)
    if (request.data.get("confirm") or "").strip() != f"DELETE {call.pk}":
        return Response(
            structured_error("CONFIRMATION_REQUIRED", ErrorCategory.VALIDATION_ERROR,
                             f'Type "DELETE {call.pk}" to confirm.'),
            status=status.HTTP_400_BAD_REQUEST)

    if not call.recording_file:
        # Idempotent: re-running a delete is a no-op, not an error.
        return Response({"deleted": False, "status": call.recording_status,
                         "detail": "already removed"})

    previous = call.recording_status
    sha_prefix = (call.recording_sha256 or "")[:12]
    try:
        call.recording_file.delete(save=False)
    except Exception:
        logger.exception("recording delete failed for CallLog %s", call.pk)
        return Response(
            structured_error("STORAGE_DELETE_FAILED", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE,
                             "The storage backend refused the delete. Try again shortly."),
            status=status.HTTP_502_BAD_GATEWAY)

    call.recording_file = ""
    call.recording_status = "deleted"
    call.recording_deleted_at = timezone.now()
    call.recording_error = ""
    call.save(update_fields=["recording_file", "recording_status", "recording_deleted_at",
                             "recording_error"])

    # The sha prefix keeps a tamper-evident trace of WHAT was deleted without retaining audio.
    audit.log("recording.delete", request=request, tenant=call.tenant,
              target_type="call_log", target_id=call.pk, reason=reason,
              previous_status=previous, sha256_prefix=sha_prefix)
    return Response({"deleted": True, "status": "deleted", "detail": ""})
