"""
Call audio recording — start it carrier-side, receive the finished file via webhook,
download it into our own storage, and resolve it back to the right CallLog row.

ConversationRelay only ever gives the relay text (carrier-side STT/TTS) — the relay process
never sees raw audio — so recording MUST be requested from the carrier (Twilio/Telnyx REST)
and consumed via a webhook, exactly like any IVR call-recording setup. This module is the
one place that logic lives; `voice/relay_server.py` calls `start_recording` at call setup
(the one hook that fires for both inbound and outbound), and `api/views.py`'s webhooks call
`store_recording` when the carrier reports a finished recording.

We never trust the carrier's own call-id fields for reconciliation (Telnyx in particular
exposes two different ids for the same call — see voice/postcall.py's comment on the same
problem). Instead we stamp OUR OWN identifiers (provider, call_sid, lead_id) onto the
recording_status_callback URL when we start the recording, so the webhook always knows
exactly which call a finished recording belongs to without guessing at carrier payload shape.
"""
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class _RecordingFailure(Exception):
    """Carries a CallLog.RecordingError code alongside the message (Phase 3, P3-07).

    Lets each failure branch inside store_recording's single try/except name its own cause
    without restructuring the function into nested handlers. The message stays for the log;
    only `.code` ever reaches a client.
    """

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def _fail_recording(call_log, code: str) -> None:
    """Mark a recording FAILED and leave nothing playable behind (Phase 3 remediation S17).

    The invariant this exists to hold is `failed ⇒ no audio`. Verification runs AFTER the
    file is saved, so a checksum mismatch used to leave `recording_file` populated on a row
    marked "failed". Two things then went wrong at once: the dashboard tests `has_recording`
    before it tests the status, so the operator was offered a player for audio we had just
    proven does not match what the carrier sent — and the retry endpoint short-circuits on a
    present file, so the Retry button next to it did nothing.

    Deleting rather than quarantining is deliberate: the bytes are unverified and therefore
    worthless as evidence, and `recording_source_url` is on the row, so a retry re-fetches
    from the carrier.
    """
    call_log.recording_status = "failed"
    call_log.recording_error = code
    fields = ["recording_status", "recording_error"]
    if call_log.recording_file:
        try:
            call_log.recording_file.delete(save=False)
        except Exception:
            # A storage outage must not stop us recording the failure — the point of the
            # call is the status flip, and an orphaned object is a cleanup problem, not a
            # correctness one.
            logger.warning("could not remove unverified object for CallLog %s",
                           call_log.pk, exc_info=True)
        call_log.recording_file = None
        fields.append("recording_file")
    call_log.save(update_fields=fields)


def start_recording(session) -> None:
    """Best-effort: ask the carrier to record this call. Never raises — a recording
    failure must never break the call itself.

    Twilio only. Telnyx recording is started earlier, at TwiML-fetch time
    (start_telnyx_recording, called from the relay's /voice/twiml handler) — the websocket
    `setup` callSid Telnyx sends here is a UUID that its recording API rejects with
    422 "Invalid Call Control ID" (confirmed live); only the `v3:…` TeXML CallSid works,
    and the TeXML fetch is where we receive it."""
    try:
        provider = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
        if provider == "twilio" and _start_twilio_recording(session):
            _mark_pending("twilio", session.call_sid, session.lead_id)
    except Exception:
        logger.exception("start_recording failed for call %s (provider=%s)",
                         getattr(session, "call_sid", "?"), getattr(session, "provider", "?"))


def _mark_pending(provider: str, call_sid: str, lead_id=None) -> None:
    """Mark the matched CallLog "pending" so the UI shows a real in-progress state — the
    frontend renders the processing spinner ONLY for this status, never guesses."""
    call_log = find_call_log(provider, call_sid, lead_id=lead_id)
    if call_log and not call_log.recording_file:
        call_log.recording_status = "pending"
        call_log.save(update_fields=["recording_status"])


def _callback_url(provider: str, session) -> str:
    # The recording webhook lives on the Django API (not the FastAPI voice relay), whose
    # public base is PUBLIC_BASE_URL — may be the same ngrok host as VOICE["PUBLIC_BASE"] in
    # a single-process dev setup, but they're configured independently.
    api_base = settings.PUBLIC_BASE_URL.rstrip("/")
    lead_q = f"&lead_id={session.lead_id}" if session.lead_id else ""
    return (f"{api_base}/api/webhooks/recording/{provider}"
            f"?call_sid={session.call_sid}{lead_q}")


def _start_twilio_recording(session) -> bool:
    from twilio.rest import Client

    from voice import tenancy

    tenant = tenancy.resolve_tenant(session.tenant_id)
    account_sid, auth_token, _from = tenancy.twilio_creds(tenant)
    if not (account_sid and auth_token):
        return False
    Client(account_sid, auth_token).calls(session.call_sid).recordings.create(
        recording_channels="dual",
        recording_status_callback=_callback_url("twilio", session),
        recording_status_callback_event=["completed"],
    )
    return True


def start_telnyx_recording(call_sid: str, lead_id=None, tenant_id=None, account_sid_hint: str = "") -> None:
    """Telnyx AUTO-records every call — recording is enabled at the TeXML Application level, so
    finished audio always lands in the native Recordings API (GET /v2/recordings) keyed by
    call_session_id. Confirmed live: every call has a recording there with a downloadable URL.

    So we do NOT issue a start-recording API call here. (The old TeXML-compat Recordings.json
    POST 404s for a <Connect><ConversationRelay> call anyway — wrong surface.) We only mark the
    CallLog 'pending' so the UI shows a real in-progress state; the audio itself is pulled at
    hangup by fetch_for_session -> fetch_telnyx_recording. Never raises.

    `account_sid_hint`/`tenant_id` are kept for signature compatibility but unused now that the
    native recordings endpoint needs only the api_key."""
    try:
        _mark_pending("telnyx", call_sid, lead_id)
    except Exception:
        logger.exception("start_telnyx_recording (mark pending) failed for call %s", call_sid)


# ─────────────────────── receiving + storing the finished recording ───────────────────────

def find_call_log(provider: str, call_sid: str, lead_id=None):
    """Resolve the CallLog a finished recording belongs to. Tiered, same spirit as
    voice/postcall.save_call's matcher, but must also match rows already `ended` — the
    recording callback typically lands seconds after hangup, once save_call already ran."""
    from crm.models import CallLog

    key = f"{provider}:{call_sid}"
    call_log = CallLog.objects.filter(retell_call_id=key).first()
    if call_log or not lead_id:
        return call_log
    return (CallLog.objects.filter(lead_id=lead_id, provider=provider)
            .order_by("-created_at").first())


def resolve_telnyx_call_sid(lead_id) -> str:
    """Return the `v3:…` TeXML CallSid for an outbound call, derived from the CallLog the dial
    persisted (retell_call_id = 'telnyx:v3:…', telephony_telnyx.start_outbound_call).

    Telnyx does NOT send CallSid on the outbound TeXML fetch — confirmed live: the fetch carries
    only our own lead_id/tenant_id/provider query params (REC-DBG 'NO-CallSid'). So recording
    can't key off the request; but the dial already stored the v3 call_control_id, which IS the
    id the Recordings API needs. Returns '' when no matching row/id exists (e.g. inbound)."""
    if not lead_id:
        return ""
    cl = find_call_log("telnyx", "", lead_id=lead_id)
    rid = getattr(cl, "retell_call_id", "") or ""
    return rid.split(":", 1)[1] if rid.startswith("telnyx:") else ""


def fetch_telnyx_recording(session_id: str, lead_id=None, timeout_s: int = 120, tenant_id=None) -> None:
    """Pull the finished auto-recording for a Telnyx call and store it. `session_id` is the
    ConversationRelay call_session_id (the ws-setup callSid the relay holds) — which is exactly
    the key the native Recordings API indexes auto-recordings by (confirmed live). We poll
    GET /v2/recordings?filter[call_session_id]=<session_id> until the audio appears, then download
    it. Needs only the api_key — NO account_sid, and NOT the v3 call_control_id (auto-recordings
    carry call_control_id=null). Fired post-hangup from _finalize; never raises.

    The CallLog is re-resolved inside the loop: for inbound calls the row is created by save_call
    at hangup, which can land after the recording is ready. Telnyx finalizes a recording a handful
    of seconds after the call ends, so we poll rather than expect it immediately."""
    import time

    try:
        from voice import tenancy

        tenant = tenancy.resolve_tenant(tenant_id) if tenant_id else None
        if tenant is None:
            _cl = find_call_log("telnyx", session_id, lead_id=lead_id)
            tenant = getattr(_cl, "tenant", None)
        api_key, _account_sid = tenancy.telnyx_recording_creds(tenant)
        if not api_key:
            logger.warning("Telnyx recording fetch skipped for %s: no api_key", session_id)
            return
        url = "https://api.telnyx.com/v2/recordings"
        headers = {"Authorization": f"Bearer {api_key}"}
        params = {"filter[call_session_id]": session_id}
        call_log, media = None, ""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if call_log is None:
                call_log = find_call_log("telnyx", session_id, lead_id=lead_id)
                if call_log is not None and call_log.recording_file:
                    return
            if not media:
                r = requests.get(url, headers=headers, params=params, timeout=15)
                if r.status_code == 200:
                    for item in (r.json() or {}).get("data") or []:
                        dl = item.get("download_urls") or {}
                        media = dl.get("mp3") or dl.get("wav") or ""
                        if media:
                            break
            if call_log is not None and media:
                # Pre-signed S3 URL — self-authenticating; adding our Bearer header makes
                # S3 reject it with 400 (confirmed live), so no headers here.
                store_recording(call_log, media)
                return
            time.sleep(3)
        if call_log is not None and call_log.recording_status == "pending":
            call_log.recording_status = "failed"
            call_log.save(update_fields=["recording_status"])
        logger.warning("Telnyx recording for session %s not stored within %ss (call_log=%s, media=%s)",
                       session_id, timeout_s, getattr(call_log, "pk", None), bool(media))
    except Exception:
        logger.exception("fetch_telnyx_recording failed for session %s", session_id)


def fetch_for_session(call_sid: str, lead_id=None) -> None:
    """Post-hangup pull of the call recording, fired for every Telnyx call from the relay's
    _finalize. `call_sid` is the ConversationRelay session id (the ws-setup callSid), which IS
    the recording's call_session_id — so we pull the auto-recording keyed by it directly.

    Takes primitives, not a Session object — this is Celery-task-dispatched (see
    fetch_for_session_task below) and task args must be JSON-serializable."""
    try:
        fetch_telnyx_recording(call_sid, lead_id=lead_id)
    except Exception:
        logger.exception("fetch_for_session failed for call %s", call_sid)


# ─────────────────────── Celery dispatch (durability across process restarts) ───────────────────────
# The functions above are all "never raises" by design (best-effort against a long tail of
# carrier-API quirks) and stay that way — these wrappers don't change their behavior, they
# just move *where* the call happens: onto the broker-backed queue instead of a bare
# threading.Thread, whose in-flight work is lost outright if the relay process restarts
# before it runs. `bind=True`/`max_retries` are wired for forward compatibility (a future
# change that lets the wrapped functions raise on transient errors gets automatic retry for
# free); today's durability gain is the broker redelivering the task to another worker after
# a crash, not exception-triggered retry. Callers pass a deterministic task_id so an
# accidental duplicate dispatch for the same call is at least visible as the same task in
# Celery's bookkeeping, not full duplicate-suppression (that's Phase 4's recording-hardening
# job — checksum/dedup/retention).

from celery import shared_task  # noqa: E402


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_jitter=True)
def start_telnyx_recording_task(self, call_sid: str, lead_id=None, tenant_id=None, account_sid_hint: str = ""):
    start_telnyx_recording(call_sid, lead_id, tenant_id=tenant_id, account_sid_hint=account_sid_hint)


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_jitter=True)
def fetch_telnyx_recording_task(self, call_sid: str, lead_id=None, timeout_s: int = 60, tenant_id=None):
    fetch_telnyx_recording(call_sid, lead_id=lead_id, timeout_s=timeout_s, tenant_id=tenant_id)


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_jitter=True)
def fetch_for_session_task(self, call_sid: str, lead_id=None):
    fetch_for_session(call_sid, lead_id=lead_id)


@shared_task
def purge_expired_recordings_task():
    """Beat-scheduled daily (config/celery.py): enforce the recording retention window."""
    return purge_expired_recordings()


@shared_task(bind=True, max_retries=2, retry_backoff=True)
def retry_store_recording_task(self, call_log_id: int, force: bool = False):
    """Operator-triggered re-ingestion (Phase 3, P3-07).

    Picks the strategy the provider actually supports:
      * Telnyx re-derives a fresh download URL from the native Recordings API, so a stale
        link is not a problem.
      * Twilio has no such lookup here, so it replays the persisted recording_source_url
        (or the legacy recording_url). This is exactly why that column exists.
    """
    from crm.models import CallLog

    call_log = CallLog.objects.select_related("tenant").filter(pk=call_log_id).first()
    if call_log is None or call_log.recording_file:
        return "skipped"

    provider = (call_log.provider or "").lower()
    if provider == "telnyx":
        session_id = (call_log.retell_call_id or "").split(":", 1)[-1]
        if not session_id:
            return "no_session"
        fetch_telnyx_recording(session_id, lead_id=call_log.lead_id, timeout_s=60,
                               tenant_id=call_log.tenant_id)
        return "telnyx_refetch"

    url = call_log.recording_source_url or call_log.recording_url
    if not url:
        return "no_source_url"
    auth = None
    if "api.twilio.com" in url:
        from voice.tenancy import twilio_creds

        sid, token, _ = twilio_creds(call_log.tenant)
        auth = (sid, token) if (sid and token) else None
    store_recording(call_log, url, auth=auth)
    return "replayed"


def store_recording(call_log, download_url: str, auth=None, headers=None) -> bool:
    """Download a finished recording, validate it, store it privately, VERIFY the stored
    object, and attach it to `call_log`. Returns True on success. Never raises — webhook
    handlers must still 200 so the carrier doesn't retry forever.

    Lifecycle (Phase 2, 2D): pending → stored → verified (failure: failed / expired /
    deleted). "pending" doubles as the provider_pending/download_pending phase — it is the
    exact token the frontend's processing spinner keys on. "verified" means the stored bytes
    were re-read and their sha256 matched the download's ("ready" is the pre-2D legacy value,
    still honored by the purge/serving paths).

    Hardening (Part P1.10 + Phase 2 2D/2E):
    - Idempotent TWO ways: the recording_file guard (cheap, legacy) plus an IdempotencyRecord
      lease ("recording:store") that makes the check-then-act atomic — the callback and the
      post-hangup poll racing concurrently can no longer both pass the file check.
    - STREAMED to a temp file (no 100MB body buffered in RAM), size-capped during the stream,
      content-type-sanity-checked, sha256 computed while streaming.
    - Post-upload verification: the stored object is re-opened and re-hashed; a mismatch (torn
      write, storage failure) marks "failed" instead of silently serving corrupt audio.
    - Retention stamped at store time (recording_expires_at) so purge is driven by explicit
      metadata, not recomputed heuristics.
    """
    import hashlib
    import os
    import tempfile
    from datetime import timedelta
    from urllib.parse import urlparse

    from django.conf import settings as dj_settings
    from django.core.files import File
    from django.utils import timezone as djtz

    from crm.services import idempotency

    if call_log.recording_file:
        logger.info("CallLog %s already has a recording — skipping duplicate store", call_log.pk)
        return True

    acq = idempotency.acquire("recording:store", f"cl{call_log.pk}", tenant=call_log.tenant,
                              lease_seconds=300, ttl_days=2)
    if acq.replay:
        return bool((acq.response or {}).get("stored"))
    if acq.in_progress:
        logger.info("CallLog %s recording store already in progress — skipping", call_log.pk)
        return False
    # acq.proceed (or fail-open on ledger trouble) → do the work.

    # SSRF guard (Phase 2, 2J): the download URL arrives via carrier webhook/API — even
    # signature-verified, never fetch a URL that resolves to private/loopback/metadata space.
    try:
        from voice.url_guard import is_safe_public_url

        safe, reason = is_safe_public_url(download_url)
        if not safe:
            logger.error("SECURITY: refusing recording download for CallLog %s — %s",
                         call_log.pk, reason)
            call_log.recording_status = "failed"
            call_log.recording_error = "unsafe_url"
            call_log.save(update_fields=["recording_status", "recording_error"])
            idempotency.mark_failed(acq.record, error_code="UNSAFE_URL", retryable=False)
            return False
    except ImportError:  # pragma: no cover
        pass

    # Remember where this came from so an operator can retry later (Phase 3, P3-07). Twilio
    # hands the URL over exactly once, on the webhook; without this, retry is impossible.
    if download_url and call_log.recording_source_url != download_url:
        call_log.recording_source_url = download_url
        call_log.save(update_fields=["recording_source_url"])

    max_bytes = int(getattr(dj_settings, "RECORDING_MAX_MB", 100)) * 1024 * 1024
    tmp_path = None
    try:
        digest = hashlib.sha256()
        received = 0
        with requests.get(download_url, auth=auth, headers=headers, timeout=30,
                          stream=True) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype and not (ctype.startswith("audio/") or ctype == "application/octet-stream"):
                raise _RecordingFailure("bad_content_type",
                                        f"unexpected content-type {ctype!r} for a recording")
            with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
                tmp_path = tmp.name
                for chunk in resp.iter_content(chunk_size=1024 * 256):
                    if not chunk:
                        continue
                    received += len(chunk)
                    if received > max_bytes:
                        raise _RecordingFailure("too_large",
                                                f"recording too large (> {max_bytes} bytes)")
                    digest.update(chunk)
                    tmp.write(chunk)
        if not received:
            raise _RecordingFailure("empty_body", "empty recording body")

        expected_sha = digest.hexdigest()
        # Name the file by its real format — Telnyx auto-recordings are .wav; the compat/native
        # paths can hand back .mp3. The player decodes by content regardless, but a correct
        # extension keeps the download button honest.
        ext = "wav" if urlparse(download_url).path.lower().endswith(".wav") else "mp3"
        with open(tmp_path, "rb") as fh:
            call_log.recording_file.save(f"{call_log.pk}.{ext}", File(fh), save=False)
        call_log.recording_sha256 = expected_sha
        call_log.recording_status = "stored"
        call_log.recording_expires_at = djtz.now() + timedelta(
            days=int(getattr(dj_settings, "RECORDING_RETENTION_DAYS", 90)))
        call_log.save(update_fields=["recording_file", "recording_status",
                                     "recording_sha256", "recording_expires_at"])

        # Object verification: re-read what storage actually persisted and re-hash it.
        verify = hashlib.sha256()
        with call_log.recording_file.open("rb") as stored:
            for chunk in iter(lambda: stored.read(1024 * 256), b""):
                verify.update(chunk)
        if verify.hexdigest() != expected_sha:
            raise _RecordingFailure("checksum_mismatch",
                                    "stored object hash mismatch — storage write not verified")
        call_log.recording_status = "verified"
        call_log.recording_error = ""      # a successful store clears any earlier failure
        call_log.save(update_fields=["recording_status", "recording_error"])

        idempotency.mark_succeeded(acq.record, payload={"stored": True},
                                   result_type="call_log", result_id=call_log.pk)
        return True
    except Exception as exc:
        logger.exception("Recording download failed for CallLog %s", call_log.pk)
        # A stable machine code per branch (Phase 3, P3-07) so the dashboard can say WHY
        # without ever surfacing exception text.
        _fail_recording(call_log, getattr(exc, "code", "") or "download_failed")
        idempotency.mark_failed(acq.record, error_code="RECORDING_STORE_FAILED", retryable=True)
        return False
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def purge_expired_recordings(retention_days: int | None = None) -> int:
    """Delete recording files past their retention window (Part P1.10 / Phase 2 2D). The
    CallLog row itself (transcript, summary, metadata) is kept — only the audio is removed,
    with recording_status flipped to "expired" and recording_deleted_at stamped so the UI
    explains why playback is gone and audits can see when the audio left the system.

    Retention source of truth: recording_expires_at when stamped (2D store path); rows from
    before that field existed fall back to created_at + retention. Covers the new
    stored/verified states and the legacy "ready". Returns the number purged."""
    from datetime import timedelta

    from django.conf import settings as dj_settings
    from django.db.models import Q
    from django.utils import timezone as djtz

    from crm.models import CallLog

    days = retention_days if retention_days is not None else int(
        getattr(dj_settings, "RECORDING_RETENTION_DAYS", 90))
    now = djtz.now()
    cutoff = now - timedelta(days=days)
    purged = 0
    qs = (CallLog.objects.filter(recording_status__in=["ready", "stored", "verified"])
          .filter(Q(recording_expires_at__lt=now)
                  | Q(recording_expires_at__isnull=True, created_at__lt=cutoff))
          .exclude(recording_file=""))
    for call_log in qs.iterator():
        try:
            call_log.recording_file.delete(save=False)
            call_log.recording_file = ""
            call_log.recording_status = "expired"
            call_log.recording_deleted_at = now
            call_log.save(update_fields=["recording_file", "recording_status",
                                         "recording_deleted_at"])
            purged += 1
        except Exception:
            logger.exception("Failed to purge recording for CallLog %s", call_log.pk)
    if purged:
        logger.info("Purged %d expired recording(s) (retention %sd)", purged, days)
    return purged
