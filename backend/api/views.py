"""
DRF endpoints bridging Retell AI ↔ our CRM (spec §14).

  POST /api/leads/intake               new lead → (optional) trigger call
  POST /api/calls/start                place an outbound call for an existing lead
  POST /api/webhooks/retell            Retell post-call event → score + update + messaging
  POST /api/functions/check-availability   Cal.com slots (called mid-call by the agent)
  POST /api/functions/book-appointment     Cal.com booking
  POST /api/functions/log-callback         store a requested callback
  POST /api/functions/mark-dnc             suppress / do-not-contact
  POST /api/messages/send                  send an SMS (confirmation/reminder/follow-up)
  GET  /api/health                         liveness probe
"""
import logging
import os
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import generics, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle

from api.auth import (
    verify_function_token,
    verify_retell_webhook,
    verify_telnyx_webhook,
    verify_twilio_webhook,
)
from tenants.utils import require_tenant, tenant_by_slug
from crm.models import (
    Appointment,
    CallLog,
    Disposition,
    GoogleAccount,
    GoogleCalendarEvent,
    Lead,
    Message,
    Task,
    TimeOff,
)
from crm.serializers import (
    AppointmentSerializer,
    GoogleEventSerializer,
    IntakeSerializer,
    LeadDetailSerializer,
    LeadListSerializer,
    LeadSummarySerializer,
    TaskSerializer,
    TimeOffSerializer,
)
from crm.services import booking, google_calendar, scheduling
from crm.services.lead_score import score_lead
from crm.services.retell import trigger_outbound_call
from crm.utils.consent import revoke_all
from crm.utils.dedupe import advisory_phone_lock, find_recent_duplicate
from crm.utils.validate import infer_timezone, normalize_email, normalize_phone
from templates_sms.messages import render as render_sms

logger = logging.getLogger(__name__)


class IntakeTenantThrottle(SimpleRateThrottle):
    """20 requests/min per tenant slug on the public intake endpoint."""

    scope = "public_write"

    def get_cache_key(self, request, view):
        slug = (request.data.get("tenant") or request.query_params.get("tenant") or "")
        ident = slug or self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


def _resolve_intake_tenant(request):
    """Resolve the tenant for a public intake/form POST (Part P).

    Resolution order: `tenant` slug param → authenticated user's tenant.
    The single-tenant dev fallback has been intentionally removed to prevent
    misconfigured multi-tenant deployments from silently routing all traffic
    to the only existing tenant.
    """
    from tenants.utils import tenant_for_user

    slug = request.data.get("tenant") or request.query_params.get("tenant")
    if slug:
        return tenant_by_slug(slug)
    if getattr(request, "user", None) and request.user.is_authenticated:
        t = tenant_for_user(request.user)
        if t:
            return t
    return None


# ───────────────────────── health ─────────────────────────

@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    """Liveness (compat alias of /api/health/live): proves the process answers HTTP —
    nothing more. The response shape is a stable contract for existing probes."""
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
def health_live(request):
    """Liveness probe (Phase 2, 2K): process is up. Never touches dependencies."""
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
def meta(request):
    """Release identity (Phase 2, 2M): which build is running, where. Stamped into the
    image at build time (Dockerfile ARGs → env). Deliberately separate from /health —
    probes' response shapes are a stable contract. The deploy smoke compares this SHA with
    /voice/meta's to catch a Django↔relay version skew (shared TwiML contract)."""
    from django.conf import settings as dj_settings

    return Response({
        "service": getattr(dj_settings, "SERVICE_NAME", "django"),
        "environment": getattr(dj_settings, "ENVIRONMENT", ""),
        "git_sha": getattr(dj_settings, "RELEASE", ""),
        "build_time": getattr(dj_settings, "BUILD_TIME", ""),
    })


def _check_db() -> tuple[bool, str]:
    try:
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


def _check_redis() -> tuple[bool, str]:
    from django.conf import settings as dj_settings

    url = getattr(dj_settings, "REDIS_URL", "") or ""
    if not url:
        return True, "not configured (in-memory fallback)"
    try:
        import redis as redis_lib

        redis_lib.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2).ping()
        return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


@api_view(["GET"])
@permission_classes([AllowAny])
def health_ready(request):
    """Readiness probe (Phase 2, 2K): can this process do useful work RIGHT NOW? Checks the
    required dependencies (DB, Redis when configured) and 503s when any is down, so a load
    balancer / compose healthcheck stops routing to it. Boolean-only — details live behind
    the protected /api/health/dependencies."""
    db_ok, _ = _check_db()
    redis_ok, _ = _check_redis()
    ready = db_ok and redis_ok
    return Response({"ready": ready, "db": db_ok, "redis": redis_ok},
                    status=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def health_dependencies(request):
    """Protected dependency detail (Phase 2, 2K): staff-only — names/latencies of internal
    dependencies are operational intel, never public, and never contain secrets."""
    if not getattr(request.user, "is_staff", False):
        return Response({"error": "staff only"}, status=status.HTTP_403_FORBIDDEN)

    from django.conf import settings as dj_settings

    db_ok, db_detail = _check_db()
    redis_ok, redis_detail = _check_redis()
    deps = {
        "db": {"healthy": db_ok, "detail": db_detail},
        "redis": {"healthy": redis_ok, "detail": redis_detail},
        "celery_enabled": dj_settings.CELERY_ENABLED,
        "sentry_configured": bool(os.environ.get("SENTRY_DSN", "")),
        "environment": getattr(dj_settings, "ENVIRONMENT", ""),
        "release": getattr(dj_settings, "RELEASE", ""),
    }
    if dj_settings.CELERY_ENABLED:
        try:
            from config.celery import app as celery_app

            pong = celery_app.control.inspect(timeout=2.0).ping() or {}
            deps["workers"] = {"healthy": bool(pong), "names": sorted(pong.keys())}
        except Exception as exc:
            deps["workers"] = {"healthy": False, "detail": type(exc).__name__}
    return Response(deps)


@api_view(["GET"])
@permission_classes([AllowAny])
def health_workers(request):
    """Readiness probe for the Celery worker pool. In production, background work (SMS,
    email, Google Calendar, call recording) only actually runs on a worker — CELERY_ENABLED
    is enforced at settings load (see config/settings.py), but that only proves the *flag*
    is set, not that a worker is actually alive and reachable. This is the runtime check:
    ops can alert on it continuously, unlike a one-time boot check."""
    from django.conf import settings as dj_settings

    if not dj_settings.CELERY_ENABLED:
        # Eager mode (dev): "healthy" in the sense that dispatched work does run, just
        # inline rather than on a worker. Distinct from the production-required case above.
        return Response({"healthy": True, "celery_enabled": False, "workers": []})

    from config.celery import app as celery_app

    try:
        pong = celery_app.control.inspect(timeout=2.0).ping() or {}
    except Exception as exc:
        logger.warning("Celery worker health check failed: %s", exc)
        # NEVER str(exc) to an anonymous caller (Phase 3 remediation S3). A broker
        # connection error stringifies to the full URL — host, port and password — so this
        # route handed out the Redis credentials to anyone who curled it while the broker
        # was down. The success path below already withholds mere worker *hostnames* from
        # anonymous probes; the failure path was leaking far more than that.
        detail = str(exc) if getattr(request.user, "is_staff", False) else type(exc).__name__
        return Response(
            {"healthy": False, "celery_enabled": True, "workers": [], "error": detail},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    workers = list(pong.keys())
    healthy = bool(workers)
    # Worker hostnames are operational intel (Phase 2, 2K): anonymous probes get the boolean
    # + count; names only for staff. Keeps the "healthy"/"celery_enabled"/"workers" keys.
    show_names = getattr(request.user, "is_staff", False)
    return Response(
        {"healthy": healthy, "celery_enabled": True,
         "workers": sorted(workers) if show_names else [],
         "worker_count": len(workers)},
        status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
    )


# ───────────────────────── intake ─────────────────────────

@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([IntakeTenantThrottle])
def leads_intake(request):
    """Receive a lead, normalize, dedupe, persist, and optionally start a call.

    Tenant resolution (public endpoint): `tenant` slug in the body, else the
    authenticated user's tenant, else the only tenant if exactly one exists (dev).
    """
    tenant = _resolve_intake_tenant(request)
    if tenant is None:
        return Response({"error": "unknown tenant"}, status=status.HTTP_400_BAD_REQUEST)

    serializer = IntakeSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    phone = normalize_phone(data["phone"])
    if not phone:
        return Response({"error": "invalid phone number"}, status=status.HTTP_400_BAD_REQUEST)

    # Duplicate guard (spec §3) + suppression + create, serialized per (tenant, phone) so two
    # simultaneous intakes for the same number can't both miss the dedupe and both insert
    # (Phase 2, 2B). The advisory lock is Postgres-only (no-op on SQLite dev) and releases when
    # the atomic block commits; the 24h rolling-window dedupe semantics are unchanged.
    from crm.models import SuppressedNumber

    existing = None
    suppressed = False
    lead = None
    with transaction.atomic():
        with advisory_phone_lock(tenant, phone):
            existing = find_recent_duplicate(phone, within_hours=24, tenant=tenant)
            if existing is None:
                # Suppression check (Part P1.11): a purged DNC number re-entering via any intake
                # path is created as DNC-from-birth with every consent stripped — never dialable.
                suppressed = SuppressedNumber.is_suppressed(phone, tenant=tenant)
                lead = Lead.objects.create(
                    tenant=tenant,
                    first_name=data["first_name"],
                    last_name=data["last_name"],
                    phone=phone,
                    email=normalize_email(data["email"]),
                    service_interest=data["service_interest"],
                    message=data["message"],
                    lead_source=data["lead_source"] or "website_form",
                    source_page=data["source_page"],
                    property_id=data["property_id"],
                    listing_url=data["listing_url"],
                    utm_source=data["utm_source"],
                    utm_campaign=data["utm_campaign"],
                    voice_consent=False if suppressed else data["voice_consent"],
                    sms_consent=False if suppressed else data["sms_consent"],
                    email_consent=False if suppressed else data["email_consent"],
                    is_dnc=suppressed,
                    status="dnc" if suppressed else "new",
                    timezone=infer_timezone(phone) or "",
                )

    if existing:
        return Response(
            {"lead": LeadSummarySerializer(existing).data, "deduped": True},
            status=status.HTTP_200_OK,
        )

    call_result = {"started": False, "reason": "call_now disabled"}
    if suppressed:
        return Response(
            {"lead": LeadSummarySerializer(lead).data,
             "call": {"started": False, "reason": "number is on the suppression list"}},
            status=status.HTTP_201_CREATED,
        )
    if data["call_now"]:
        call_result = trigger_outbound_call(lead, call_type="qualify")

    return Response(
        {"lead": LeadSummarySerializer(lead).data, "call": call_result},
        status=status.HTTP_201_CREATED,
    )


# ───────────────────────── calls/start ─────────────────────────

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def calls_start(request):
    """Manually start an outbound call for an existing lead (spec §3 manual trigger)."""
    tenant = require_tenant(request)
    lead_id = request.data.get("lead_id")
    call_type = request.data.get("call_type", "qualify")
    lead = Lead.objects.filter(id=lead_id, tenant=tenant).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
    result = trigger_outbound_call(lead, call_type=call_type)
    code = status.HTTP_200_OK if result["started"] else status.HTTP_409_CONFLICT
    return Response(result, status=code)


# ───────────────────────── retell post-call webhook ─────────────────────────

@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by signature, never JWT
@permission_classes([AllowAny])
def retell_webhook(request):
    """
    Handle Retell call lifecycle events. We act on `call_analyzed` (post-call):
    extract structured fields, score, update lead + call log, and fire confirmations.
    """
    if not verify_retell_webhook(request):
        return Response({"error": "invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)

    payload = request.data or {}
    event = payload.get("event")
    call = payload.get("call", {})
    if event != "call_analyzed":
        # Acknowledge call_started / call_ended without processing.
        return Response({"received": event}, status=status.HTTP_200_OK)

    call_id = call.get("call_id", "")
    metadata = call.get("metadata") or {}
    lead_id = metadata.get("lead_id")
    tenant_id = metadata.get("tenant_id") or None
    lead_qs = Lead.objects.filter(id=lead_id)
    if tenant_id:
        lead_qs = lead_qs.filter(tenant_id=tenant_id)
    lead = lead_qs.first()
    if not lead:
        logger.warning("Retell webhook for unknown lead_id=%s tenant_id=%s call=%s",
                       lead_id, tenant_id, call_id)
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)

    # Provider-event ledger (Phase 2, 2E): one processing of call_analyzed per call_id.
    # A redelivery replays the original 200 (so Retell stops retrying) without re-running the
    # scoring/messaging side effects; a concurrent duplicate is acked without processing.
    from crm.services import idempotency

    acq = idempotency.acquire("webhook:retell", f"{call_id}:call_analyzed",
                              tenant=lead.tenant, lease_seconds=60)
    if acq.replay:
        return Response(acq.response or {"ok": True, "duplicate": True},
                        status=acq.response_code or status.HTTP_200_OK)
    if acq.in_progress:
        return Response({"received": event, "in_progress": True}, status=status.HTTP_200_OK)

    analysis = call.get("call_analysis", {}) or {}
    collected = analysis.get("custom_analysis_data", {}) or {}
    disposition = (collected.get("disposition") or _infer_disposition(analysis)).strip()

    # Persist the call log. The uniq_calllog_retell_call_id constraint (Phase 2, 2B / finding #6)
    # makes this update_or_create race-safe: a duplicate call_analyzed delivery that loses the
    # insert race hits IntegrityError and Django retries the get, yielding one CallLog, not two.
    call_log, _ = CallLog.objects.update_or_create(
        retell_call_id=call_id,
        defaults={
            "tenant": lead.tenant,
            "lead": lead,
            "provider": "retell",
            "status": call.get("call_status", "ended"),
            "disposition": disposition if disposition in dict(Disposition.choices) else "",
            "transcript": call.get("transcript", "") or "",
            "summary": analysis.get("call_summary", "") or "",
            "recording_url": call.get("recording_url", "") or "",
            "collected_fields": collected,
            "sentiment": analysis.get("user_sentiment", "") or "",
            "duration_seconds": call.get("duration_ms", 0) // 1000 if call.get("duration_ms") else None,
        },
    )

    # Map structured fields back onto the lead where present.
    _apply_collected_to_lead(lead, collected)

    # Score + status (spec §12).
    scored = score_lead(disposition=disposition, collected=collected)
    lead.urgency_score = scored["urgency_score"]
    lead.status = scored["status"]
    lead.next_action = scored["next_action"]
    if disposition in dict(Disposition.choices):
        lead.disposition = disposition
    lead.save()

    # Messaging side effects (spec §10).
    _post_call_messaging(lead, disposition)

    idempotency.mark_succeeded(
        acq.record,
        payload={"ok": True, "lead_id": lead.id, "score": scored["urgency_score"],
                 "disposition": disposition},
        result_type="call_log", result_id=call_log.id,
    )
    return Response(
        {"ok": True, "lead_id": lead.id, "score": scored["urgency_score"], "disposition": disposition},
        status=status.HTTP_200_OK,
    )


# ───────────────────────── telnyx call-events webhook ─────────────────────────

@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by signature, never JWT (avoid Bearer-header 401)
@permission_classes([AllowAny])
def telnyx_webhook(request):
    """Telnyx call lifecycle events (call.initiated / call.answered / call.hangup).

    The transcript + scoring are written by the relay server when the call ends
    (voice/postcall.save_call), exactly like the Twilio path — so here we only verify
    the signature, keep CallLog.status in sync on hangup, and acknowledge.
    """
    if not verify_telnyx_webhook(request):
        return Response({"error": "invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)

    data = (request.data or {}).get("data", {}) or {}
    event = data.get("event_type", "")
    payload = data.get("payload", {}) or {}
    call_id = payload.get("call_sid") or payload.get("call_control_id") or ""
    if event == "call.hangup" and call_id:
        call = (CallLog.objects
                .filter(retell_call_id=f"telnyx:{call_id}")
                .exclude(status__in=["ended", "no_answer", "failed"])
                .select_related("lead").first())
        if call:
            if not call.transcript:
                # Hung up before the relay ever connected → nobody picked up.
                # Same treatment as the scheduler's stale-call sweep (2h retry, max 2).
                from crm.services.scheduler import mark_no_answer

                mark_no_answer(call)
            else:
                call.status = "ended"
                call.save(update_fields=["status"])
    elif event == "call.recording.saved" and call_id:
        _handle_recording_saved("telnyx", request, payload)
    return Response({"received": event}, status=status.HTTP_200_OK)


# ───────────────────────── call recording webhooks ─────────────────────────

def _handle_recording_saved(provider: str, request, payload: dict = None) -> None:
    """Shared by both providers' recording-finished webhooks. We don't trust the carrier's
    own call-id fields for reconciliation (Telnyx exposes two different ids for the same
    call) — instead we resolve via OUR OWN `call_sid`/`lead_id` query params, stamped onto
    the callback URL when the recording was started (voice/recording.py:_callback_url)."""
    from voice import tenancy
    from voice.recording import find_call_log, store_recording

    call_sid = request.query_params.get("call_sid", "")
    lead_id = request.query_params.get("lead_id") or None
    if not call_sid:
        return
    call_log = find_call_log(provider, call_sid, lead_id=lead_id)
    if not call_log:
        logger.warning("Recording webhook: no CallLog match for %s:%s (lead_id=%s)",
                       provider, call_sid, lead_id)
        return

    if provider == "twilio":
        recording_url = request.data.get("RecordingUrl", "")
        if not recording_url:
            return
        account_sid, auth_token, _from = tenancy.twilio_creds(call_log.tenant)
        store_recording(call_log, recording_url + ".mp3", auth=(account_sid, auth_token))
    else:
        # Telnyx's recording-saved payload shape — defensive lookup across the field names
        # documented across API versions; verify against the live payload during setup.
        urls = (payload or {}).get("recording_urls") or (payload or {}).get("public_recording_urls") or {}
        recording_url = urls.get("mp3") or (payload or {}).get("recording_url", "")
        if not recording_url:
            logger.warning("Telnyx recording.saved: no download URL in payload for call %s", call_sid)
            return
        # Confirmed live: Telnyx's mp3 url is a pre-signed S3 URL (self-authenticating via its
        # query string) — sending a Telnyx Bearer header alongside it makes S3 reject the
        # request with 400 (conflicting auth), so no headers here.
        store_recording(call_log, recording_url)


_SMS_TERMINAL_STATUSES = ("delivered", "undelivered", "failed", "sent")


def _apply_sms_status(provider_sid: str, sms_status: str) -> None:
    """Shared by both carriers' delivery webhooks (Part P1.12/Phase 6): flips
    Message.status to the carrier's final word by provider_sid. Unknown sids are logged,
    not errored — a webhook for a message this instance never sent (different env,
    replayed test event) must not 500."""
    sms_status = (sms_status or "").lower()
    if not (provider_sid and sms_status in _SMS_TERMINAL_STATUSES):
        return
    updated = Message.objects.filter(provider_sid=provider_sid).update(status=sms_status)
    if not updated:
        logger.info("SMS status callback for unknown provider_sid %s", provider_sid)


@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by signature, never JWT
@permission_classes([AllowAny])
def sms_status_webhook_twilio(request):
    """Twilio SMS status callback (Part P1.12): flips Message.status to the carrier's
    final word (delivered/undelivered/failed) by MessageSid."""
    if not verify_twilio_webhook(request):
        return Response({"error": "invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)
    _apply_sms_status(request.data.get("MessageSid", ""), request.data.get("MessageStatus", ""))
    return Response({"received": True}, status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by signature, never JWT
@permission_classes([AllowAny])
def sms_status_webhook_telnyx(request):
    """Telnyx SMS delivery webhook (Phase 6 follow-up to P1.12): same shape as the call-
    events webhook — {"data": {"event_type", "payload": {"id", "to", "status", ...}}},
    Ed25519-signed. Telnyx's terminal statuses map 1:1 onto ours (delivered/undelivered/
    sent/failed) so no translation table is needed."""
    if not verify_telnyx_webhook(request):
        return Response({"error": "invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)
    data = (request.data or {}).get("data", {}) or {}
    payload = data.get("payload", {}) or {}
    _apply_sms_status(payload.get("id", ""), payload.get("status", ""))
    return Response({"received": data.get("event_type", "")}, status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by signature, never JWT
@permission_classes([AllowAny])
def recording_webhook_twilio(request):
    """Twilio's recording-status-callback — fired once a call recording finishes processing."""
    from tenants import flags

    if not verify_twilio_webhook(request):
        return Response({"error": "invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)
    if not flags.is_enabled("recording_ingestion"):
        return Response({"received": True, "skipped": "recording_ingestion disabled"},
                        status=status.HTTP_200_OK)
    if request.data.get("RecordingStatus", "completed") == "completed":
        _handle_recording_saved("twilio", request)
    return Response({"received": True}, status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by signature, never JWT
@permission_classes([AllowAny])
def recording_webhook_telnyx(request):
    """Telnyx TeXML RecordingStatusCallback — the URL voice/recording.py stamps when starting
    a recording. Rather than parsing the callback's own payload shape (which drifts between
    Telnyx API versions), reuse the verified pull path: list the call's recordings and
    download the pre-signed mp3. Redundant with the relay's post-hangup poll — whichever
    runs first wins, the other no-ops on recording_file."""
    from tenants import flags

    if not verify_telnyx_webhook(request):
        return Response({"error": "invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)
    if not flags.is_enabled("recording_ingestion"):
        return Response({"received": True, "skipped": "recording_ingestion disabled"},
                        status=status.HTTP_200_OK)
    call_sid = request.query_params.get("call_sid", "")
    lead_id = request.query_params.get("lead_id") or None
    if call_sid:
        # Dispatched to a worker, not run inline — this poll can take up to 15s and the
        # carrier expects a prompt 200 (a slow webhook response risks it retrying us).
        from voice.recording import fetch_telnyx_recording_task

        fetch_telnyx_recording_task.apply_async(
            args=(call_sid,), kwargs={"lead_id": lead_id, "timeout_s": 15},
            task_id=f"fetch-recording:telnyx:{call_sid}",
        )
    return Response({"received": True}, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def call_recording(request, pk):
    """Stream a call's recorded audio to an authenticated dashboard user (tenant-scoped).

    Supports single-range HTTP Range requests (bytes=start-end → 206 + Content-Range) so
    a long recording is seekable in the player without downloading the whole file
    (Part P1.10). Anything but a well-formed single range falls back to the full 200."""
    import re

    from django.http import FileResponse, HttpResponse

    from tenants import flags

    tenant = require_tenant(request)
    if not flags.is_enabled("recording_downloads", tenant=tenant):
        return Response({"error": "recording downloads are temporarily disabled"},
                        status=status.HTTP_403_FORBIDDEN)
    call = CallLog.objects.filter(pk=pk, tenant=tenant).first()
    if not call or not call.recording_file:
        return Response({"error": "no recording available"}, status=status.HTTP_404_NOT_FOUND)

    # Signed-URL handoff (Phase 3, P3-08). Opt-in via RECORDINGS_S3_SIGNED_URLS.
    #
    # This view stays the AUTHORIZATION BOUNDARY either way: the recording_downloads kill
    # switch, tenant scoping and the download audit row all run above, and only then do we
    # hand out a short-TTL URL. Redirecting first would give away all three.
    #
    # The TTL is the blast radius: a presigned URL is a bearer token for the object until it
    # expires and cannot be revoked. Keep RECORDINGS_S3_SIGNATURE_TTL small.
    from django.conf import settings as dj_settings

    if getattr(dj_settings, "RECORDINGS_S3_SIGNED_URLS", False) and \
            getattr(dj_settings, "RECORDINGS_S3_BUCKET", ""):
        try:
            signed = call.recording_file.storage.url(call.recording_file.name)
        except Exception:
            logger.exception("could not mint a signed URL for CallLog %s — streaming instead",
                             call.pk)
            signed = ""
        if signed:
            from django.shortcuts import redirect

            from tenants import audit

            audit.log("recording.download", request=request, tenant=tenant,
                      target_type="call_log", target_id=call.pk, mode="signed_url",
                      ttl_seconds=getattr(dj_settings, "RECORDINGS_S3_SIGNATURE_TTL", 300))
            return redirect(signed)

    # Content-type follows the stored format — Telnyx auto-recordings are .wav; others .mp3.
    ctype = "audio/wav" if call.recording_file.name.lower().endswith(".wav") else "audio/mpeg"
    size = call.recording_file.size
    range_match = re.fullmatch(r"bytes=(\d*)-(\d*)", request.META.get("HTTP_RANGE", "").strip())
    if range_match and range_match.group(1):
        start = int(range_match.group(1))
        end = min(int(range_match.group(2)), size - 1) if range_match.group(2) else size - 1
        if start >= size or start > end:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{size}"
            return resp
        fh = call.recording_file.open("rb")
        fh.seek(start)
        data = fh.read(end - start + 1)
        fh.close()
        resp = HttpResponse(data, status=206, content_type=ctype)
        resp["Content-Range"] = f"bytes {start}-{end}/{size}"
        resp["Content-Length"] = str(len(data))
        resp["Accept-Ranges"] = "bytes"
        return resp

    resp = FileResponse(call.recording_file.open("rb"), content_type=ctype)
    resp["Accept-Ranges"] = "bytes"
    return resp


# ───────────────────────── voice sample generation (Settings preview) ─────────────────────────

def _start_sample_recording(call_sid: str) -> None:
    """Best-effort: arm Telnyx call recording for a `generate_voice_samples` call, called from
    sample_twiml right as Telnyx fetches the TwiML — the one moment we KNOW the call is
    genuinely answered (Telnyx only fetches TeXML once a call is in-progress), so this is more
    reliable than the calling script guessing timing from a separate process."""
    import requests
    from django.conf import settings

    try:
        cfg = settings.TELNYX
        account_sid = cfg.get("ACCOUNT_SID", "")
        if not (cfg.get("API_KEY") and account_sid):
            return
        url = f"https://api.telnyx.com/v2/texml/Accounts/{account_sid}/Calls/{call_sid}/Recordings.json"
        requests.post(
            url, headers={"Authorization": f"Bearer {cfg['API_KEY']}"},
            json={"RecordingChannels": "single"}, timeout=10,
        )
    except Exception:
        logger.exception("sample recording-start failed for call %s", call_sid)


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def sample_twiml(request):
    """Static TwiML/TeXML for `generate_voice_samples`: speak one fixed line in the given
    voice, then hang up. No ConversationRelay — this is a one-shot announcement, not a
    conversation, so the `generate_voice_samples` command can record exactly what the voice
    sounds like without needing the relay/OpenAI stack running."""
    from django.http import HttpResponse

    from tenants import flags
    from voice.twiml_safe import SAFE_HANGUP, is_known_voice, sample_twiml_xml

    # Public-surface kill switch (Phase 2, 2G): a safe hangup, not an error, so a carrier
    # fetching TwiML mid-call still gets valid XML.
    if not flags.is_enabled("sample_twiml"):
        return HttpResponse(SAFE_HANGUP, content_type="text/xml")

    voice = request.GET.get("voice", "")
    text = request.GET.get("text", "Hello.")
    call_sid = request.GET.get("call_sid", "") or request.POST.get("CallSid", "")
    # Validate before the Telnyx side effect — this endpoint is public, so an unknown voice
    # must not still buy an authenticated call to the carrier's API.
    if not is_known_voice(voice):
        logger.warning("sample_twiml: unknown voice id %r", voice[:80])
        return HttpResponse(SAFE_HANGUP, content_type="text/xml")
    # The recording POST hits Telnyx's API with the supplied call_sid. Only a genuinely
    # Telnyx-signed fetch may trigger it — otherwise anyone could arm recording on an
    # arbitrary call_sid. Still return the (harmless, static) TwiML either way so a legit
    # announcement is never dropped over a missing signature.
    if call_sid and verify_telnyx_webhook(request):
        _start_sample_recording(call_sid)
    elif call_sid:
        logger.warning("sample_twiml: unsigned/invalid request — skipping recording for %r",
                       call_sid[:80])
    return HttpResponse(sample_twiml_xml(voice, text), content_type="text/xml")


def _infer_disposition(analysis: dict) -> str:
    """Fallback disposition if the agent didn't set one explicitly."""
    if analysis.get("call_successful") is False:
        return Disposition.NO_ANSWER
    return Disposition.QUALIFIED_MANUAL


def _apply_collected_to_lead(lead, collected: dict):
    field_map = {
        "target_locations": "target_locations",
        "property_type": "property_type",
        "timeline": "timeline",
        "financing_status": "financing_status",
    }
    for src, dst in field_map.items():
        val = collected.get(src)
        if val:
            setattr(lead, dst, str(val)[:255])
    for src, dst in (("budget_min", "budget_min"), ("budget_max", "budget_max")):
        raw = collected.get(src)
        if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.isdigit()):
            setattr(lead, dst, int(raw))


def _post_call_messaging(lead, disposition: str):
    """Fire confirmation / follow-up messaging based on the outcome (consent-gated downstream)."""
    from crm.tasks import notify_booking, schedule_retry, send_sms_task

    base = settings_booking_url()
    if disposition == Disposition.BOOKED:
        appt = lead.appointments.order_by("-created_at").first()
        if appt:
            notify_booking(appt, kind="confirmation")  # SMS + email
    elif disposition == Disposition.NO_ANSWER:
        # Kick off the retry sequence (spec §3.1) with an escalating backoff.
        schedule_retry(lead.id, (lead.call_attempts or 1) + 1)
    elif disposition in (Disposition.QUALIFIED_MANUAL, Disposition.NOT_READY, Disposition.CALLBACK):
        ctx = {"first_name": lead.first_name, "next_step": lead.next_action, "booking_url": base}
        # Dispatch to a worker after commit, matching crm.tasks.notify_booking (S0-5): called
        # inline this ran the carrier round-trip on the request thread, so it bypassed the
        # queue's retry/backoff and dead-lettering and could act on an uncommitted lead.
        transaction.on_commit(
            lambda: send_sms_task.delay(lead.id, Message.Kind.FOLLOWUP, ctx)
        )


def settings_booking_url() -> str:
    from django.conf import settings
    return f"{settings.PUBLIC_BASE_URL}/book"


# ───────────────────────── custom-function endpoints (called mid-call) ─────────────────────────

@api_view(["POST"])
# Retell sends `Authorization: Bearer <RETELL_FUNCTION_TOKEN>`. The project-wide
# JWTAuthentication (config/settings.py) claims the Bearer scheme and raises 401 in
# DRF's initial() — before this view body — so verify_function_token below is never
# reached unless authentication is disabled here. AllowAny does NOT help: permissions
# are checked after authentication. Must sit BELOW @api_view: decorators apply
# bottom-up and @api_view reads .authentication_classes at decoration time.
@authentication_classes([])
@permission_classes([AllowAny])
def fn_check_availability(request):
    """
    `check_availability_cal(phone, date, time)` — verify the requested slot; if it's taken
    or outside hours, offer the nearest free times. Never assumes a time is free.
    """
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

    args = _function_args(request)
    lead = _resolve_lead(args)
    tenant = getattr(lead, "tenant", None)
    tz = (lead.timezone if lead else "") or "America/New_York"
    event_type = args.get("event_type") or _event_type_for_lead(lead)
    date = (args.get("date") or "").strip()
    hm = _norm_time(args.get("time", ""))
    now = timezone.now()

    try:
        # Case A — a specific date AND time requested → check that exact slot.
        if date and hm:
            requested = f"{date}T{hm}:00"
            if scheduling.is_free(event_type, requested, tz, tenant=tenant):
                when = datetime.fromisoformat(requested).strftime("%A %b %d at %I:%M %p")
                return Response(
                    {"available": True, "response": f"Yes, {when} is available. Shall I book it?",
                     "slots": [requested]},
                    status=status.HTTP_200_OK,
                )
            # Taken / out-of-hours → offer that same day's other openings first.
            day = _day_slots(event_type, tz, date, tenant=tenant)
            if day:
                return _slots_response(
                    day, available=False,
                    prefix=f"That time isn't open, but on {_pretty_date(date)} these times are",
                )
            # Whole day full → fall back to the next available days.
            nxt = scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=4,
                                       tenant=tenant)
            return _slots_response(nxt, available=False,
                                   prefix="That day is full. The nearest open times are")

        # Case B — only a date (no time) → list ALL of that day's openings.
        if date:
            day = _day_slots(event_type, tz, date, tenant=tenant)
            if day:
                return _slots_response(day, available=False,
                                       prefix=f"On {_pretty_date(date)} these times are open")
            nxt = scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=4,
                                       tenant=tenant)
            return _slots_response(nxt, available=False,
                                   prefix=f"Nothing is open on {_pretty_date(date)}. The nearest are")

        # Case C — nothing specific → next available slots.
        nxt = scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=3,
                                   tenant=tenant)
        return _slots_response(nxt, available=False, prefix="Here are a few open times")
    except Exception:
        logger.exception("scheduling availability failed")
        return Response({"response": "I'm having trouble checking the calendar right now. "
                                     "Let me have the team follow up with available times."},
                        status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # see fn_check_availability
@permission_classes([AllowAny])
def fn_book_appointment(request):
    """
    `book_appointment_cal(name, email, phone, summary, date, time)` — resolve/create the
    lead by phone, then book on the native calendar. Confirmed name/email are saved here.
    """
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

    args = _function_args(request)

    # Graceful recovery — ask for missing essentials instead of giving up / transferring.
    lead = _resolve_lead(args, create=True)
    if not lead:
        return Response(
            {"response": "Before I book this, could you confirm the best phone number to reach you?"},
            status=status.HTTP_200_OK,
        )
    start_iso = _compose_start_iso(args)
    if not start_iso:
        return Response(
            {"response": "Sure — what date and time would you like me to book?"},
            status=status.HTTP_200_OK,
        )

    first = last = None
    if args.get("name"):
        first, last = _split_name(args["name"])
    event_type = args.get("event_type") or _event_type_for_lead(lead)
    tz = lead.timezone or "America/New_York"

    # Function-booking idempotency (Phase 2, 2E): Retell retries a timed-out function call —
    # the duplicate must replay the ORIGINAL confirmation (same appointment_id), not hit the
    # conflict path and tell the caller their own booking "isn't available anymore".
    from crm.services import idempotency

    idem_key = f"t{lead.tenant_id or 0}:l{lead.id}:{event_type}:{start_iso}"
    acq = idempotency.acquire("fn:book", idem_key, tenant=lead.tenant, lease_seconds=60)
    if acq.replay and acq.response:
        return Response(acq.response, status=status.HTTP_200_OK)
    if acq.in_progress:
        return Response({"response": "One moment — I'm confirming that booking now."},
                        status=status.HTTP_200_OK)

    try:
        # Shared booking helper (same path as the live-voice tool) — persists the confirmed
        # name/email/summary, conflict-checks, books, and marks the lead booked.
        appt = booking.book_for_lead(
            lead=lead, start=start_iso, event_type=event_type, tz=tz,
            first_name=first, last_name=last,
            email=(normalize_email(args["email"]) if args.get("email") else None),
            summary=(args.get("summary") or None),
        )
    except scheduling.BookingError as exc:
        logger.info("Booking rejected for lead %s: %s", lead.id, exc)
        idempotency.mark_failed(acq.record, error_code=getattr(exc, "code", "booking_error"),
                                retryable=True)
        return Response({"response": "That time isn't available anymore. Could we try another slot?"},
                        status=status.HTTP_200_OK)
    except Exception:
        logger.exception("Native booking failed")
        idempotency.mark_failed(acq.record, error_code="INTERNAL", retryable=True)
        return Response({"response": "That time didn't go through. Could we try another slot?"},
                        status=status.HTTP_200_OK)

    label = appt.get_event_type_display() if hasattr(appt, "get_event_type_display") else event_type
    payload = {"response": f"You're booked for {label}. You'll get a confirmation by text and email.",
               "appointment_id": appt.id}
    idempotency.mark_succeeded(acq.record, payload=payload, result_type="appointment",
                               result_id=appt.id)
    return Response(payload, status=status.HTTP_200_OK)


def _parse_callback_datetime(raw):
    """Parse an agent-supplied callback datetime, returning None when unusable.

    The value arrives straight from the LLM's function arguments, so "next tuesday"
    or "" are as likely as an ISO timestamp; assigning either to the DateTimeField
    raises mid-call. Naive values are anchored to the active timezone.
    """
    if not raw or not isinstance(raw, str):
        return None
    parsed = parse_datetime(raw)
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


@api_view(["POST"])
@authentication_classes([])  # see fn_check_availability
@permission_classes([AllowAny])
def fn_log_callback(request):
    """Retell `log_callback` function → store a requested callback time/reason."""
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
    args = _function_args(request)
    # Tenant-scoped via _resolve_lead like every sibling handler. The raw id= lookup this
    # replaced let a call on tenant A resolve — and write to — tenant B's lead, since the
    # LLM supplies lead_id and it was never checked against the call's tenant.
    lead = _resolve_lead(args)
    if not lead:
        return Response({"response": "Noted."}, status=status.HTTP_200_OK)
    fields = ["next_action", "status", "disposition", "updated_at"]
    when = _parse_callback_datetime(args.get("callback_datetime"))
    if when is not None:
        lead.callback_datetime = when
        fields.append("callback_datetime")
    lead.next_action = f"callback: {args.get('reason', 'requested')}"
    lead.status = "callback"
    lead.disposition = Disposition.CALLBACK
    lead.save(update_fields=fields)

    from tenants import audit

    audit.log("lead.callback_logged", tenant=lead.tenant, target_type="lead",
              target_id=lead.id, via="retell_function",
              callback_at=when.isoformat() if when else "")
    return Response({"response": "Got it, we'll call you back then."}, status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # see fn_check_availability
@permission_classes([AllowAny])
def fn_mark_dnc(request):
    """Retell `mark_dnc` function → suppress the lead (spec §6, §15)."""
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
    args = _function_args(request)
    lead = _resolve_lead(args)
    if lead:
        revoke_all(lead, source="call", note=args.get("reason", ""))
    return Response({"response": "Understood — I've removed you from our contact list."},
                    status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # see fn_check_availability
@permission_classes([AllowAny])
def fn_appointment_booking(request):
    """
    `appointment_booking(phone)` — the agent's confirmation step right after book_appointment_cal.
    Marks the lead booked and fires the confirmation SMS for the latest appointment.
    """
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

    args = _function_args(request)
    lead = _resolve_lead(args)
    if not lead:
        return Response({"response": "Noted."}, status=status.HTTP_200_OK)

    appt = lead.appointments.order_by("-created_at").first()
    # Replay guard (Phase 1G idempotency): Retell retries a timed-out function call and
    # an LLM can invoke its confirmation step twice — each replay used to re-fire the
    # confirmation SMS + email. Dispatch only when no confirmation is on record for this
    # appointment; a replay then returns the original result with no second send.
    if appt and not _confirmation_already_sent(appt):
        from crm.tasks import notify_booking

        notify_booking(appt, kind="confirmation")

    lead.status = "booked"
    lead.disposition = Disposition.BOOKED
    lead.save(update_fields=["status", "disposition", "updated_at"])
    return Response({"response": "Your appointment is confirmed — a confirmation is on its way."},
                    status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # see fn_check_availability
@permission_classes([AllowAny])
def fn_send_notification(request):
    """
    `send_notification(phone, chat/summary)` — called after the call to log the full chat /
    summary. Stored as a CallLog note so it shows in the dashboard timeline.
    """
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

    args = _function_args(request)
    lead = _resolve_lead(args, create=True)
    chat = args.get("chat") or args.get("summary") or args.get("notification") or args.get("message") or ""
    if lead and chat:
        CallLog.objects.create(
            tenant=getattr(lead, "tenant", None), lead=lead, call_type="notification",
            status="ended", summary=str(chat)[:5000],
        )
    return Response({"response": "Notification sent."}, status=status.HTTP_200_OK)


def _event_type_for_lead(lead) -> str:
    """Map a lead's service_interest → native calendar EventType (spec §9)."""
    from crm.models import EventType, ServiceInterest

    if not lead:
        return EventType.GENERAL
    return {
        ServiceInterest.BUYING: EventType.BUYER,
        ServiceInterest.SELLING: EventType.SELLER,
        ServiceInterest.RENTAL: EventType.RENTAL,
        ServiceInterest.INVESTOR: EventType.INVESTOR,
        ServiceInterest.MORTGAGE: EventType.MORTGAGE,
        ServiceInterest.FORECLOSURE: EventType.FORECLOSURE,
    }.get(lead.service_interest, EventType.GENERAL)


# ── phone-as-primary-key + date/time helpers (Part D — single-prompt agent) ──

def _split_name(full: str) -> tuple[str, str]:
    parts = (full or "").strip().split()
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


def _resolve_lead(args: dict, *, create: bool = False):
    """
    and only a phone is known, create a new lead from whatever the agent collected.

    Tenant-scoped (Phase 2, 2H / finding #2): when the call metadata carries a tenant_id
    (every outbound dial stamps one — crm/services/retell.py), every lookup filters by it,
    so tenant A's live agent can never resolve or mutate tenant B's lead that shares the
    same phone number.

    Fail-closed on lead_id (S0-1): that id is LLM-supplied and trivially enumerable, so an
    unscoped id lookup let a call on tenant A resolve — and write to — tenant B's lead. It is
    now honoured ONLY under a resolved tenant (metadata tenant_id, else a TenantPhoneNumber
    match on the call's numbers). The phone fallback below keeps the legacy single-tenant
    path working: that number comes from the carrier, not from the model.

    Fail-closed create (Phase 1G): a lead is created ONLY under a deterministically resolved
    tenant (_tenant_for_call — tenant_id in metadata, else a TenantPhoneNumber match). A mid-call
    create that cannot name its tenant returns None (the callers' controlled recovery path)
    instead of writing a tenant=NULL orphan no tenant-scoped view/consent gate would see again.
    """
    tenant_id = args.get("_tenant_id") or None
    try:
        tenant_id = int(tenant_id) if tenant_id is not None else None
    except (TypeError, ValueError):
        tenant_id = None

    if tenant_id is None:
        fallback = _tenant_for_call(args)
        tenant_id = fallback.id if fallback is not None else None

    def _scoped(qs):
        return qs.filter(tenant_id=tenant_id) if tenant_id else qs

    if args.get("lead_id"):
        if tenant_id is None:
            logger.warning(
                "Ignoring mid-call lead_id: no tenant_id in call metadata and no "
                "TenantPhoneNumber match for the call's numbers"
            )
        else:
            # lead_id can come straight from the LLM's function args, so it is not
            # guaranteed numeric — a raw ORM id= lookup raises ValueError on e.g. "abc".
            try:
                lead = _scoped(Lead.objects.filter(id=int(args["lead_id"]))).first()
            except (TypeError, ValueError):
                lead = None
            if lead:
                return lead

    e164 = normalize_phone(args.get("phone")) if args.get("phone") else None
    if not e164:
        return None

    lead = _scoped(Lead.objects.filter(phone=e164)).order_by("-created_at").first()
    if lead or not create:
        return lead

    # Resolve the tenant for creation, fail-closed. Prefer the scoping tenant_id (from _tenant_id,
    # which _function_args threads through and which the read-lookups above scoped by), else
    # _tenant_for_call's number-based resolution (to_number/from_number → TenantPhoneNumber).
    tenant = None
    if tenant_id:
        from tenants.models import Tenant
        tenant = Tenant.objects.filter(id=tenant_id).first()
    if tenant is None:
        tenant = _tenant_for_call(args)
    if tenant is None:
        logger.warning(
            "Refusing mid-call lead creation (phone ending %s): no deterministic tenant "
            "— no tenant_id in call metadata and no TenantPhoneNumber match for the "
            "call's numbers", e164[-4:],
        )
        return None

    # A purged/DNC number must not come back as a clean lead just because it called in
    # again: lead_purge writes a SuppressedNumber tombstone precisely so the record can be
    # deleted without losing the do-not-contact decision.
    from crm.models import SuppressedNumber

    if SuppressedNumber.is_suppressed(e164, tenant=tenant):
        logger.warning("Refusing mid-call lead creation (phone ending %s): number is suppressed",
                       e164[-4:])
        return None

    first, last = _split_name(args.get("name", ""))
    lead = Lead.objects.create(
        # Fail-closed: the resolved Tenant from _tenant_for_call (guaranteed non-None above),
        # not the raw args tenant_id (which may be None → orphan).
        tenant=tenant,
        phone=e164,
        first_name=first,
        last_name=last,
        email=normalize_email(args.get("email", "")),
        message=args.get("summary", ""),
        lead_source="manual",
        timezone=infer_timezone(e164) or "",
        # Consent on creation (Phase 3, V3): calling us is NOT consent to be marketed to.
        # This previously set voice_consent=True ("they are live on a call"), which is the
        # exact gate can_call() reads (crm/utils/consent.py) and the retry sweep dials on
        # (crm/services/scheduler.py) — so a lead the agent invented mid-call became
        # authorized for FUTURE OUTBOUND DIALING with no Consent audit row behind it.
        # The sibling path voice/tools.py:781-791 was already fixed this way; these two
        # creation paths for the same situation must not disagree.
        voice_consent=False,
    )
    # Append-only record of how this lead came to exist, so "we never had consent" is
    # provable later rather than inferred from a blank column.
    try:
        from crm.models import Consent

        Consent.objects.create(
            lead=lead, channel=Consent.Channel.VOICE, action=Consent.Action.REVOKED,
            source="mid-call-create",
            note="Lead created mid-call; inbound contact is not outbound consent.",
        )
    except Exception:  # never break a live call over an audit row
        logger.exception("could not write the creation Consent row for lead %s", lead.id)
    return lead


def _tenant_for_call(args: dict):
    """Deterministic tenant for a mid-call function request (Phase 1G, fail-closed).

    Sources, in order:
      1. ``tenant_id`` stamped into the call's metadata/dynamic variables by our own
         dialer (crm.services.retell.trigger_outbound_call) — surfaced by _function_args;
      2. the tenant owning the call's agent-side phone number via TenantPhoneNumber
         (``to_number`` on inbound, ``from_number`` on outbound — only OUR numbers live
         in that table and ``e164`` is unique, so a match is unambiguous).
    Returns None when neither resolves; callers must refuse to create rather than guess.
    """
    from tenants.models import Tenant, TenantPhoneNumber

    raw_id = args.get("tenant_id")
    if raw_id:
        # LLM-adjacent input — not guaranteed numeric (same guard as lead_id above).
        try:
            tenant = Tenant.objects.filter(id=int(raw_id)).first()
        except (TypeError, ValueError):
            tenant = None
        if tenant is not None:
            return tenant
    for key in ("to_number", "from_number"):
        number = args.get(key) or ""
        if not number:
            continue
        # Carrier numbers are already E.164; also try the normalized form for tolerance.
        candidates = {number}
        e164 = normalize_phone(number)
        if e164:
            candidates.add(e164)
        rec = (TenantPhoneNumber.objects.filter(e164__in=candidates)
               .select_related("tenant").first())
        if rec is not None:
            return rec.tenant
    return None


def _confirmation_already_sent(appt) -> bool:
    """Replay guard for fn_appointment_booking (Phase 1G idempotency). A non-failed
    confirmation Message for this appointment is the durable record that dispatch already
    happened — the same Part P1.12 signal send_sms_task's own dedup keys on. Failed-only
    sends do NOT count, preserving retry-after-failure exactly like send_sms_task."""
    return (
        Message.objects.filter(appointment=appt, kind=Message.Kind.CONFIRMATION)
        .exclude(status="failed")
        .exists()
    )


def _norm_time(t: str) -> str | None:
    """Accept '14:00', '2:00 PM', '2PM', '2 pm' → 'HH:MM' (24h)."""
    raw = (t or "").strip().upper().replace(".", "")
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(raw, fmt).strftime("%H:%M")
        except ValueError:
            continue
    return None


def _compose_start_iso(args: dict) -> str | None:
    """Build a naive ISO datetime from explicit start_time, or date(YYYY-MM-DD)+time."""
    if args.get("start_time"):
        return args["start_time"]
    date = args.get("date")
    hm = _norm_time(args.get("time", ""))
    if date and hm:
        return f"{date}T{hm}:00"
    return None


def _pretty_date(date: str) -> str:
    """'2026-06-22' → 'Monday, Jun 22'."""
    try:
        return datetime.strptime(date, "%Y-%m-%d").strftime("%A, %b %d")
    except ValueError:
        return date


def _day_slots(event_type: str, tz: str, date: str, tenant=None):
    """All free start datetimes on a single date (tz-aware list)."""
    from zoneinfo import ZoneInfo

    try:
        zone = ZoneInfo(tz)
    except Exception:
        zone = ZoneInfo("America/New_York")
    try:
        day = datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        return []
    start = day.replace(hour=0, minute=0, tzinfo=zone)
    end = day.replace(hour=23, minute=59, tzinfo=zone)
    return scheduling.get_slots(event_type, tz, start, end, limit=16, tenant=tenant)


def _fmt_time(dt) -> str:
    """'11:00 AM' without a leading zero (portable across OS)."""
    return dt.strftime("%I:%M %p").lstrip("0")


def _slots_response(slots, *, available: bool, prefix: str):
    """Build the standard {available, response, slots} payload from a slot list."""
    if not slots:
        return Response(
            {"available": False,
             "response": "I don't see open slots soon. I can have the team reach out with more options."},
            status=status.HTTP_200_OK,
        )
    iso = [s.isoformat() for s in slots]
    same_day = len({s.date() for s in slots}) == 1
    if same_day:
        spoken = ", ".join(_fmt_time(s) for s in slots)              # times only
    else:
        spoken = "; ".join(f"{s.strftime('%A %b %d')} at {_fmt_time(s)}" for s in slots)
    return Response({"available": available, "response": f"{prefix}: {spoken}.", "slots": iso},
                    status=status.HTTP_200_OK)


def _function_args(request) -> dict:
    """
    Retell custom-function POST body shape:
      {"call": {...}, "name": "book_appointment", "args": {...}}
    We also accept a flat body for easy curl testing.
    """
    body = request.data or {}
    if isinstance(body.get("args"), dict):
        args = dict(body["args"])
    else:
        args = dict(body)
    # Fill identity fields from dynamic variables / metadata if the LLM didn't pass them.
    call = body.get("call", {}) or {}
    dyn = call.get("retell_llm_dynamic_variables", {}) or {}
    meta = call.get("metadata", {}) or {}
    if not args.get("lead_id"):
        args["lead_id"] = dyn.get("lead_id") or meta.get("lead_id")
    if not args.get("tenant_id"):
        # Stamped by our own dialer (trigger_outbound_call metadata) — the authoritative
        # tenant for fail-closed mid-call lead creation (_tenant_for_call).
        args["tenant_id"] = dyn.get("tenant_id") or meta.get("tenant_id")
    for key in ("phone", "name", "email", "summary"):
        if not args.get(key) and dyn.get(key):
            args[key] = dyn[key]
    # The call's own numbers (Retell includes both on phone calls) — consumed only by
    # _tenant_for_call to resolve the tenant from our TenantPhoneNumber mapping.
    for key in ("to_number", "from_number"):
        if not args.get(key) and call.get(key):
            args[key] = call[key]
    # Tenant scoping for mid-call lead RESOLUTION (Phase 2, 2H / finding #2): _resolve_lead reads
    # args["_tenant_id"] to filter lookups so a live agent never crosses tenants on a shared phone.
    # Distinct from args["tenant_id"] above, which _tenant_for_call uses for fail-closed creation.
    args["_tenant_id"] = meta.get("tenant_id") or dyn.get("tenant_id") or None
    return args


# ───────────────────────── messages/send ─────────────────────────

@api_view(["POST"])
@permission_classes([AllowAny])
def messages_send(request):
    """Receive inbound Twilio carrier webhook. Validates Twilio signature in production."""
    if not verify_twilio_webhook(request):
        return Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
    data = request.data or {}
    lead = Lead.objects.filter(id=data.get("lead_id")).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)

    # Handle opt-out keyword regardless of requested template.
    if str(data.get("inbound_body", "")).strip().upper() in {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL"}:
        revoke_all(lead, source="sms-stop")
        return Response({"ok": True, "dnc": True}, status=status.HTTP_200_OK)

    from crm.tasks import send_sms_task

    kind = data.get("kind", Message.Kind.FOLLOWUP)
    ctx = data.get("ctx", {"first_name": lead.first_name})
    appointment_id = data.get("appointment_id")
    transaction.on_commit(
        lambda: send_sms_task.delay(lead.id, kind, ctx, appointment_id)
    )
    return Response({"ok": True}, status=status.HTTP_200_OK)


# ═════════════════════════ frontend read / action API (Part C-1) ═════════════════════════

class LeadListView(generics.ListAPIView):
    """GET /api/leads — filter by status/service_interest/urgency_score + search; paginated."""
    serializer_class = LeadListSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Lead.objects.filter(tenant=require_tenant(self.request)).order_by("-created_at")
        p = self.request.query_params
        # Archived leads are hidden by default (Part P1.11); ?archived=1 shows ONLY them.
        if p.get("archived") in ("1", "true"):
            qs = qs.filter(is_archived=True)
        else:
            qs = qs.filter(is_archived=False)
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("service_interest"):
            qs = qs.filter(service_interest=p["service_interest"])
        if p.get("urgency_score"):
            qs = qs.filter(urgency_score=p["urgency_score"])
        search = p.get("search")
        if search:
            qs = qs.filter(
                Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(phone__icontains=search)
                | Q(email__icontains=search)
            )
        return qs


class LeadDetailView(generics.RetrieveUpdateDestroyAPIView):
    """GET /api/leads/<id> — full record with nested calls/appointments/messages.

    PATCH /api/leads/<id> — edit lead fields inline (name/phone/email/status/disposition/
    notes…); read-only computed + nested fields are protected by the serializer.

    DELETE /api/leads/<id> — ARCHIVES the lead (Part P1.11): it disappears from the
    active list and every automated workflow (retries, callbacks), but its Consent/DNC/
    audit history is fully preserved and it can be restored. Permanent removal is the
    separate, typed-confirmation `lead_purge` endpoint.
    """
    serializer_class = LeadDetailSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Lead.objects.filter(tenant=require_tenant(self.request))

    def perform_destroy(self, instance):
        from tenants import audit

        audit.log(
            "lead.archive", request=self.request, tenant=instance.tenant,
            target_type="lead", target_id=instance.id, phone=instance.phone,
        )
        instance.is_archived = True
        instance.archived_at = timezone.now()
        instance.next_retry_at = None       # cancel any pending auto-retry
        instance.callback_datetime = None   # and any scheduled callback
        instance.save(update_fields=["is_archived", "archived_at", "next_retry_at",
                                     "callback_datetime", "updated_at"])


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lead_restore(request, pk):
    """POST /api/leads/<id>/restore — bring an archived lead back into active workflows.
    DNC/consent state is untouched (archive never modified it in the first place)."""
    tenant = require_tenant(request)
    lead = Lead.objects.filter(pk=pk, tenant=tenant, is_archived=True).first()
    if not lead:
        return Response({"error": "archived lead not found", "code": "not_found"},
                        status=status.HTTP_404_NOT_FOUND)
    lead.is_archived = False
    lead.archived_at = None
    lead.save(update_fields=["is_archived", "archived_at", "updated_at"])

    from tenants import audit

    audit.log("lead.restore", request=request, tenant=tenant,
              target_type="lead", target_id=lead.id)
    return Response(LeadDetailSerializer(lead).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lead_purge(request, pk):
    """POST /api/leads/<id>/purge — PERMANENT removal (cascades calls/appointments/
    messages/consents at the DB level). Requires typed confirmation: the request body's
    `confirm` must exactly match the lead's phone number, so it can't be triggered by a
    stray click. A DNC lead's number is written to SuppressedNumber FIRST, so purging can
    never launder a do-not-contact number back into callability (Part P1.11)."""
    from crm.models import SuppressedNumber

    tenant = require_tenant(request)
    lead = Lead.objects.filter(pk=pk, tenant=tenant).first()
    if not lead:
        return Response({"error": "lead not found", "code": "not_found"},
                        status=status.HTTP_404_NOT_FOUND)
    if (request.data or {}).get("confirm", "") != lead.phone:
        return Response(
            {"error": "confirmation mismatch — send the lead's exact phone number as `confirm`",
             "code": "confirmation_required"},
            status=status.HTTP_400_BAD_REQUEST)

    if lead.is_dnc and lead.phone:
        # `SuppressedNumber.key_for`, not `lead.phone_hash` (Phase 3 remediation S1).
        # `Lead.phone_hash` is the DEDUPE key and hashes the number as stored; the
        # suppression list has its own canonical key. They coincide whenever the lead's
        # number is already E.164 and diverge silently when it is not — which would leave
        # the tombstone for a purged DNC lead filed under a digest no consent gate ever
        # looks up, i.e. re-dialable, which is the exact outcome the tombstone exists to
        # prevent.
        SuppressedNumber.objects.get_or_create(
            tenant=tenant, phone_hash=SuppressedNumber.key_for(lead.phone),
            defaults={"reason": "purged DNC lead",
                      "source": SuppressedNumber.Source.LEAD_PURGE,
                      "created_by": request.user if request.user.is_authenticated else None})

    from tenants import audit

    audit.log("lead.purge", request=request, tenant=tenant,
              target_type="lead", target_id=lead.id, was_dnc=lead.is_dnc)
    lead.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lead_call(request, pk):
    """POST /api/leads/<id>/call — manual "Call now" (spec §3)."""
    lead = Lead.objects.filter(id=pk, tenant=require_tenant(request)).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
    result = trigger_outbound_call(
        lead, call_type=request.data.get("call_type", "re-engage"),
        brain=(request.data.get("brain") or "").strip().lower(),  # "" = system default (unchanged)
    )
    code = status.HTTP_200_OK if result["started"] else status.HTTP_409_CONFLICT
    return Response(result, status=code)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lead_dnc(request, pk):
    """POST /api/leads/<id>/dnc — mark do-not-contact (spec §6, §15)."""
    lead = Lead.objects.filter(id=pk, tenant=require_tenant(request)).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
    revoke_all(lead, source="dashboard", note=request.data.get("reason", ""))
    from tenants import audit

    audit.log("lead.dnc", request=request, tenant=lead.tenant, target_type="lead", target_id=lead.id)
    return Response({"ok": True, "is_dnc": True}, status=status.HTTP_200_OK)


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def lead_script(request, pk):
    """GET/PATCH /api/leads/<id>/script — view or edit the pre-call AI Q&A script draft.

    The draft is snapshotted onto the CallLog at dial time and injected into the live agent.
    """
    lead = Lead.objects.filter(id=pk, tenant=require_tenant(request)).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
    if request.method == "PATCH":
        from voice.script import _normalize

        body = request.data.get("script", request.data)
        lead.call_script = _normalize(body if isinstance(body, dict) else {})
        lead.call_script_updated_at = timezone.now()
        lead.save(update_fields=["call_script", "call_script_updated_at", "updated_at"])
    return Response({
        "script": lead.call_script or {},
        "updated_at": lead.call_script_updated_at.isoformat() if lead.call_script_updated_at else None,
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lead_script_generate(request, pk):
    """POST /api/leads/<id>/script/generate — (re)generate the pre-call script with AI."""
    lead = Lead.objects.filter(id=pk, tenant=require_tenant(request)).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
    from voice.script import generate_call_script

    script = generate_call_script(lead, tenant=lead.tenant)
    lead.call_script = script
    lead.call_script_updated_at = timezone.now()
    lead.save(update_fields=["call_script", "call_script_updated_at", "updated_at"])
    return Response({"script": script, "updated_at": lead.call_script_updated_at.isoformat()})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lead_send_message(request, pk):
    """POST /api/leads/<id>/message — manually send an SMS or email to a lead (consent-gated)."""
    from crm.serializers import MessageSerializer
    from crm.utils.consent import can_email, can_sms

    lead = Lead.objects.filter(id=pk, tenant=require_tenant(request)).first()
    if not lead:
        return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
    channel = (request.data.get("channel") or "sms").lower()
    body = (request.data.get("body") or "").strip()
    if not body:
        return Response({"error": "Message body is required."}, status=status.HTTP_400_BAD_REQUEST)

    if channel == "email":
        ok, reason = can_email(lead)
        if not ok:
            return Response({"error": reason}, status=status.HTTP_409_CONFLICT)
        from crm.services.email_send import send_email
        msg = send_email(lead, kind=Message.Kind.MANUAL,
                         subject=(request.data.get("subject") or "A message from our team"), body=body)
    else:
        ok, reason = can_sms(lead)
        if not ok:
            return Response({"error": reason}, status=status.HTTP_409_CONFLICT)
        from crm.services.twilio_sms import send_sms
        msg = send_sms(lead, kind=Message.Kind.MANUAL, body=body)

    from tenants import usage
    kind = "email" if channel == "email" else "sms"
    usage.record(getattr(lead, "tenant", None), kind, 1,
                 external_ref=f"{kind}:{msg.id}" if msg else "")
    code = status.HTTP_201_CREATED if msg.status != "failed" else status.HTTP_502_BAD_GATEWAY
    return Response(MessageSerializer(msg).data, status=code)


class AppointmentListCreateView(generics.ListCreateAPIView):
    """GET /api/appointments — list; POST — manual booking via native scheduling."""
    serializer_class = AppointmentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = (
            Appointment.objects.filter(tenant=require_tenant(self.request))
            .select_related("lead").order_by("-start_time")
        )
        when = self.request.query_params.get("when")
        now = timezone.now()
        if when == "upcoming":
            qs = qs.filter(start_time__gte=now)
        elif when == "past":
            qs = qs.filter(start_time__lt=now)
        return qs

    def create(self, request, *args, **kwargs):
        tenant = require_tenant(request)
        lead = Lead.objects.filter(id=request.data.get("lead_id"), tenant=tenant).first()
        if not lead:
            return Response({"error": "lead not found"}, status=status.HTTP_404_NOT_FOUND)
        event_type = request.data.get("event_type") or _event_type_for_lead(lead)
        try:
            appt = scheduling.create_booking(
                lead=lead,
                start=request.data.get("start_time"),
                event_type=event_type,
                tz=lead.timezone or "America/New_York",
                notes=request.data.get("notes", ""),
            )
        except scheduling.BookingError as exc:
            logger.info("booking rejected for lead %s: %s", lead.id, exc)
            return Response({"error": str(exc), "code": exc.code}, status=status.HTTP_409_CONFLICT)
        lead.status = "booked"
        lead.disposition = Disposition.BOOKED
        lead.save(update_fields=["status", "disposition", "updated_at"])

        from crm.tasks import notify_booking
        notify_booking(appt, kind="confirmation")
        return Response(AppointmentSerializer(appt).data, status=status.HTTP_201_CREATED)


# ── self-serve reschedule / cancel (public, token-gated — Part E-3) ──

def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return ""
    name, domain = email.split("@", 1)
    return f"{name[0]}{'*' * max(1, len(name) - 1)}@{domain}"


def _mask_phone(phone: str) -> str:
    return f"•••• {phone[-4:]}" if phone else ""


def _verify_identity(appt, data) -> bool:
    """Light identity check: provided email or phone (last-4) must match the lead."""
    lead = appt.lead
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    if email and lead.email and email == lead.email.lower():
        return True
    if phone:
        digits = "".join(c for c in phone if c.isdigit())
        if digits and lead.phone and digits[-4:] == lead.phone[-4:]:
            return True
    return False


def _get_appt_or_404(token):
    """Resolve a public manage link. Token entropy is UUID4 (122 bits); expiry (Phase 2, 2J)
    applies only when manage_token_expires_at is set — rows from before the field existed
    (NULL) keep working, so no already-emailed link broke without a migration."""
    appt = Appointment.objects.select_related("lead").filter(reschedule_token=token).first()
    if appt is not None and appt.manage_token_expires_at is not None \
            and appt.manage_token_expires_at < timezone.now():
        logger.info("manage link expired for appointment %s", appt.id)
        return None
    return appt


@api_view(["GET"])
@authentication_classes([])  # public self-serve page, authenticated by the reschedule_token in the URL
@permission_classes([AllowAny])
def manage_detail(request, token):
    """GET /api/appointments/manage/<token> — masked booking info for the manage page."""
    appt = _get_appt_or_404(token)
    if not appt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response({
        "event_type": appt.event_type,
        "event_type_display": appt.get_event_type_display(),
        "start_time": appt.start_time.isoformat() if appt.start_time else None,
        "timezone": appt.timezone,
        "status": appt.status,
        "first_name": appt.lead.first_name,
        "email_masked": _mask_email(appt.lead.email),
        "phone_masked": _mask_phone(appt.lead.phone),
    })


@api_view(["POST"])
@authentication_classes([])  # public self-serve, authenticated by the reschedule_token in the URL
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])  # scope "manage_public" (set at file end) — brute-force guard
def manage_verify(request, token):
    """POST /api/appointments/manage/<token>/verify — confirm identity by email or phone."""
    appt = _get_appt_or_404(token)
    if not appt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response({"verified": _verify_identity(appt, request.data or {})})


@api_view(["GET"])
@authentication_classes([])  # public self-serve, authenticated by the reschedule_token in the URL
@permission_classes([AllowAny])
def manage_slots(request, token):
    """GET /api/appointments/manage/<token>/slots — available slots to move to."""
    appt = _get_appt_or_404(token)
    if not appt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    tz = appt.timezone or "America/New_York"
    now = timezone.now()
    slots = scheduling.get_slots(
        appt.event_type, tz, now, now + timedelta(days=14), limit=12, tenant=appt.tenant,
    )
    return Response({"timezone": tz, "slots": [s.isoformat() for s in slots]})


@api_view(["POST"])
@authentication_classes([])  # public self-serve, authenticated by the reschedule_token in the URL
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])  # scope "manage_public" (set at file end) — brute-force guard
def manage_reschedule(request, token):
    """POST /api/appointments/manage/<token>/reschedule — move to a new slot (identity-checked)."""
    appt = _get_appt_or_404(token)
    if not appt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    if not _verify_identity(appt, request.data or {}):
        return Response({"error": "verification failed"}, status=status.HTTP_403_FORBIDDEN)

    new_start = request.data.get("start_time") or _compose_start_iso(request.data or {})
    tz = appt.timezone or "America/New_York"
    try:
        scheduling.reschedule_booking(appt, new_start, tz)
    except scheduling.BookingError as exc:
        logger.info("self-serve reschedule rejected for appointment %s: %s", appt.id, exc)
        return Response({"error": str(exc), "code": exc.code}, status=status.HTTP_409_CONFLICT)

    from crm.tasks import notify_booking
    notify_booking(appt, kind="confirmation", email_kind="reschedule_confirm")
    return Response(AppointmentSerializer(appt).data, status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])  # public self-serve, authenticated by the reschedule_token in the URL
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])  # scope "manage_public" (set at file end) — brute-force guard
def manage_cancel(request, token):
    """POST /api/appointments/manage/<token>/cancel — cancel (identity-checked)."""
    appt = _get_appt_or_404(token)
    if not appt:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    if not _verify_identity(appt, request.data or {}):
        return Response({"error": "verification failed"}, status=status.HTTP_403_FORBIDDEN)

    scheduling.cancel_booking(appt)
    from crm.tasks import send_email_task

    ctx = {
        "first_name": appt.lead.first_name,
        "event_type": appt.get_event_type_display(),
    }
    # After commit, on a worker (S0-5) — an inline SMTP round-trip here held the request
    # thread for the length of the mail server's response, on a public token-auth endpoint.
    transaction.on_commit(
        lambda: send_email_task.delay(appt.lead.id, "cancelled", ctx, appt.id)
    )
    return Response({"ok": True, "status": "cancelled"}, status=status.HTTP_200_OK)


def _int_param(request, name, default, *, minimum, maximum):
    """Parse a bounded integer query param, degrading to `default` on garbage — the same
    contract every other query-param filter here uses (see _parse_range_param below).

    The clamp is load-bearing, not hygiene: an unclamped ?days=10000000000 raises
    OverflowError when the timedelta is BUILT, which is upstream of get_slots' own
    MAX_BOOKING_WINDOW_DAYS cap, so try/except around int() alone would not catch it.
    """
    try:
        value = int(request.query_params.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(value, maximum))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def availability(request):
    """GET /api/availability — native free slots (for the Appointments booking UI)."""
    tenant = require_tenant(request)
    # Keep the tenant clause: lead.timezone flows into the response, so an unscoped
    # lookup would leak another tenant's data. int() first — a raw ORM id="abc" raises.
    lead = None
    raw_lead_id = request.query_params.get("lead_id")
    if raw_lead_id:
        try:
            lead = Lead.objects.filter(id=int(raw_lead_id), tenant=tenant).first()
        except (TypeError, ValueError):
            lead = None
    tz = (lead.timezone if lead else "") or "America/New_York"
    event_type = request.query_params.get("event_type") or _event_type_for_lead(lead)
    now = timezone.now()
    # 365 (not the 90-day booking window) is purely an overflow guard — get_slots applies
    # the per-tenant MAX_BOOKING_WINDOW_DAYS policy itself; hardcoding 90 here would
    # silently under-serve a tenant configured with a longer window.
    days = _int_param(request, "days", 7, minimum=1, maximum=365)
    slots = scheduling.get_slots(
        event_type, tz, now, now + timedelta(days=days),
        limit=_int_param(request, "limit", 12, minimum=1, maximum=100), tenant=tenant,
    )
    return Response({"timezone": tz, "event_type": event_type, "slots": [s.isoformat() for s in slots]})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def metrics(request):
    """GET /api/metrics — KPI aggregates for the Overview dashboard (spec §11, §12)."""
    from django.db.models import Count

    from crm.models import Appointment as Appt
    from crm.models import LeadStatus, UrgencyScore

    tenant = require_tenant(request)
    leads = Lead.objects.filter(tenant=tenant)
    total = leads.count()
    # One grouped aggregate each instead of a COUNT per choice (T3.5): ~14 queries → 2.
    status_counts = {r["status"]: r["n"] for r in leads.values("status").annotate(n=Count("id"))}
    score_counts = {r["urgency_score"]: r["n"] for r in leads.values("urgency_score").annotate(n=Count("id"))}
    by_status = {s: status_counts.get(s, 0) for s, _ in LeadStatus.choices}
    by_score = {s: score_counts.get(s, 0) for s, _ in UrgencyScore.choices}

    today = timezone.now().date()
    calls_today = CallLog.objects.filter(tenant=tenant, created_at__date=today).count()
    booked = by_status.get(LeadStatus.BOOKED, 0)
    contacted = total - status_counts.get(LeadStatus.NEW, 0)
    conversion = round((booked / total) * 100, 1) if total else 0.0

    return Response({
        "total_leads": total,
        "hot": by_score.get(UrgencyScore.HOT, 0),
        "warm": by_score.get(UrgencyScore.WARM, 0),
        "nurture": by_score.get(UrgencyScore.NURTURE, 0),
        "booked": booked,
        "contacted": contacted,
        "calls_today": calls_today,
        "appointments_upcoming": Appt.objects.filter(tenant=tenant, start_time__gte=timezone.now(), status="booked").count(),
        "conversion_pct": conversion,
        "by_status": by_status,
        "by_score": by_score,
    })


# ════════════════════════════ calendar: tasks ════════════════════════════

class TaskListCreateView(generics.ListCreateAPIView):
    """GET /api/tasks — the current user's tasks; POST — create one.

    Optional ?start=&end= ISO bounds filter dated tasks to a window (undated tasks
    are always returned so a backlog stays visible)."""
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Task.objects.filter(tenant=require_tenant(self.request), user=self.request.user)
        start = _parse_range_param(self.request.query_params.get("start"))
        end = _parse_range_param(self.request.query_params.get("end"))
        if start and end:
            qs = qs.filter(Q(start__isnull=True) | Q(start__lt=end, start__gte=start - timedelta(days=1)))
        return qs.order_by("start", "-created_at")

    def perform_create(self, serializer):
        serializer.save(tenant=require_tenant(self.request), user=self.request.user)


class TaskDetailView(generics.RetrieveUpdateDestroyAPIView):
    """GET/PATCH/DELETE /api/tasks/<id> — owned by the current user only."""
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Task.objects.filter(tenant=require_tenant(self.request), user=self.request.user)


# ════════════════════════════ calendar: time off / day off ════════════════════════════

class TimeOffListCreateView(generics.ListCreateAPIView):
    """GET /api/timeoff — the current user's day-offs; POST — add one (blocks booking)."""
    serializer_class = TimeOffSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return TimeOff.objects.filter(
            tenant=require_tenant(self.request), user=self.request.user
        ).order_by("-start")

    def perform_create(self, serializer):
        serializer.save(tenant=require_tenant(self.request), user=self.request.user)


class TimeOffDetailView(generics.RetrieveUpdateDestroyAPIView):
    """GET/PATCH/DELETE /api/timeoff/<id> — owned by the current user only."""
    serializer_class = TimeOffSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return TimeOff.objects.filter(tenant=require_tenant(self.request), user=self.request.user)


# ════════════════════════════ unified calendar feed ════════════════════════════

def _parse_range_param(value):
    """Parse an ISO datetime or YYYY-MM-DD query param into an aware datetime, else None."""
    if not value:
        return None
    from django.utils.dateparse import parse_date, parse_datetime
    dt = parse_datetime(value)
    if dt is None:
        d = parse_date(value)
        if d is not None:
            dt = datetime(d.year, d.month, d.day)
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def calendar_feed(request):
    """GET /api/calendar?start=&end= — unified items for the calendar grid:
    appointments (tenant) + tasks/day-offs/Google events (current user)."""
    from django.conf import settings
    tenant = require_tenant(request)
    now = timezone.now()
    start = _parse_range_param(request.query_params.get("start")) or (now - timedelta(days=14))
    end = _parse_range_param(request.query_params.get("end")) or (now + timedelta(days=75))

    items = []

    appts = (
        Appointment.objects.filter(tenant=tenant, start_time__gte=start, start_time__lt=end)
        .select_related("lead")
    )
    for a in appts:
        items.append({
            "kind": "appointment",
            "id": f"appointment-{a.id}",
            "ref_id": a.id,
            "title": a.get_event_type_display(),
            "subtitle": a.lead.full_name or a.lead.phone if a.lead_id else "",
            "start": a.start_time.isoformat() if a.start_time else None,
            "end": (a.start_time + timedelta(minutes=scheduling.duration_minutes(a.event_type, tenant=tenant))).isoformat() if a.start_time else None,
            "all_day": False,
            "status": a.status,
            "lead": a.lead_id,
        })

    tasks = Task.objects.filter(tenant=tenant, user=request.user).filter(
        Q(start__isnull=True) | Q(start__lt=end, start__gte=start - timedelta(days=1))
    )
    for t in tasks:
        items.append({
            "kind": "task",
            "id": f"task-{t.id}",
            "ref_id": t.id,
            "title": t.title,
            "subtitle": t.notes[:80],
            "start": t.start.isoformat() if t.start else None,
            "end": t.end.isoformat() if t.end else None,
            "all_day": t.all_day,
            "status": "done" if t.is_done else "open",
            "color": t.color,
        })

    offs = TimeOff.objects.filter(
        tenant=tenant, user=request.user, start__lt=end, end__gt=start
    )
    for o in offs:
        items.append({
            "kind": "timeoff",
            "id": f"timeoff-{o.id}",
            "ref_id": o.id,
            "title": o.reason or "Day off",
            "subtitle": "",
            "start": o.start.isoformat(),
            "end": o.end.isoformat(),
            "all_day": o.all_day,
            "status": "off",
        })

    gevents = GoogleCalendarEvent.objects.filter(
        tenant=tenant, user=request.user, start__lt=end,
    ).filter(Q(end__gt=start) | Q(end__isnull=True, start__gte=start))
    for g in gevents:
        items.append({
            "kind": "google",
            "id": f"google-{g.id}",
            "ref_id": g.id,
            "title": g.summary or "(no title)",
            "subtitle": g.location,
            "start": g.start.isoformat() if g.start else None,
            "end": g.end.isoformat() if g.end else None,
            "all_day": g.all_day,
            "status": g.status,
            "url": g.html_link,
        })

    return Response({
        "start": start.isoformat(),
        "end": end.isoformat(),
        "timezone": settings.TIME_ZONE,
        "items": items,
    })


# ════════════════════════════ Google Calendar integration ════════════════════════════

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def google_status(request):
    """GET /api/integrations/google/status — connection + sync state for the current user."""
    tenant = require_tenant(request)
    account = GoogleAccount.objects.filter(tenant=tenant, user=request.user).first()
    return Response({
        "configured": google_calendar.is_configured(tenant),
        "connected": bool(account),
        "email": account.email if account else "",
        "sync_enabled": account.sync_enabled if account else False,
        "last_synced": account.last_synced.isoformat() if account and account.last_synced else None,
        "last_error": account.last_error if account else "",
        "event_count": GoogleCalendarEvent.objects.filter(tenant=tenant, user=request.user).count(),
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def google_connect(request):
    """POST /api/integrations/google/connect — returns the Google consent URL to visit."""
    tenant = require_tenant(request)
    if not google_calendar.is_configured(tenant):
        return Response(
            {"error": "Google integration is not configured. Paste your Google OAuth Client ID/Secret "
                      "in Settings, or set GOOGLE_OAUTH_CLIENT_ID/SECRET on the server."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    try:
        url = google_calendar.authorization_url(request.user, tenant=tenant)
    except google_calendar.GoogleNotConfigured as exc:
        logger.warning("Google OAuth authorization_url failed for tenant %s: %s", tenant.id, exc)
        return Response({"error": str(exc), "code": exc.code}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({"auth_url": url})


@api_view(["GET"])
@permission_classes([AllowAny])
def google_callback(request):
    """GET /api/integrations/google/callback — OAuth redirect target (public).
    Verifies the signed state, exchanges the code, then bounces back to the frontend."""
    from django.conf import settings as dj_settings
    from django.shortcuts import redirect

    front = dj_settings.FRONTEND_BASE_URL.rstrip("/")
    error = request.query_params.get("error")
    code = request.query_params.get("code")
    state = request.query_params.get("state")
    if error or not code or not state:
        return redirect(f"{front}/calendar?google=error")

    try:
        from django.contrib.auth import get_user_model
        from tenants.utils import tenant_for_user
        user_id = google_calendar.user_id_from_state(state)
        user = get_user_model().objects.get(id=user_id)
        tenant = tenant_for_user(user)
        google_calendar.exchange_code(code=code, state=state, tenant=tenant, user=user)
        account = GoogleAccount.objects.filter(user=user).first()
        if account:
            try:
                google_calendar.sync_events(account)
            except google_calendar.GoogleSyncError:
                pass  # connected; first sync can be retried from the UI
    except Exception:
        return redirect(f"{front}/calendar?google=error")
    return redirect(f"{front}/calendar?google=connected")


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def google_sync(request):
    """POST /api/integrations/google/sync — pull latest Google Calendar events now."""
    tenant = require_tenant(request)
    account = GoogleAccount.objects.filter(tenant=tenant, user=request.user).first()
    if not account:
        return Response({"error": "Google account not connected."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        count = google_calendar.sync_events(account)
    except (google_calendar.GoogleSyncError, google_calendar.GoogleNotConfigured) as exc:
        logger.warning("Google Calendar sync failed for tenant %s: %s", tenant.id, exc)
        return Response({"error": str(exc), "code": exc.code}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({"ok": True, "imported": count, "last_synced": account.last_synced.isoformat() if account.last_synced else None})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def google_disconnect(request):
    """POST /api/integrations/google/disconnect — remove the connection + cached events."""
    tenant = require_tenant(request)
    account = GoogleAccount.objects.filter(tenant=tenant, user=request.user).first()
    if account:
        google_calendar.disconnect(account)
    return Response({"ok": True, "connected": False})


# ScopedRateThrottle reads throttle_scope off the DRF view class api_view() builds (.cls) —
# per-surface rate policy for the public appointment-manage identity checks (Phase 2, 2J).
manage_verify.cls.throttle_scope = "manage_public"
manage_reschedule.cls.throttle_scope = "manage_public"
manage_cancel.cls.throttle_scope = "manage_public"
