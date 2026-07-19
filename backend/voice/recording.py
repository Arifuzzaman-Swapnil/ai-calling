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


def _remember_telnyx_account_sid(tenant, account_sid: str) -> None:
    """Persist the AccountSid Telnyx supplied on the TeXML request onto the tenant config (once,
    only if unset) so a later recording fetch — which has no request to read it from — resolves it."""
    try:
        cfg = getattr(tenant, "config", None)
        if cfg is not None and account_sid and not cfg.telnyx_account_sid:
            cfg.telnyx_account_sid = account_sid
            cfg.save(update_fields=["telnyx_account_sid"])
    except Exception:
        pass


def start_telnyx_recording(call_sid: str, lead_id=None, tenant_id=None, account_sid_hint: str = "") -> None:
    """Start recording a live Telnyx call. `call_sid` MUST be the `v3:…` TeXML CallSid —
    from either the TeXML-fetch form (inbound + outbound, the relay's /voice/twiml handler)
    or the dial response — NOT the websocket setup callSid (a UUID Telnyx rejects with 422).
    Called in a thread from the TwiML handler; never raises."""
    try:
        from voice import tenancy

        tenant = tenancy.resolve_tenant(tenant_id) if tenant_id else None
        if tenant is None:
            _cl = find_call_log("telnyx", call_sid, lead_id=lead_id)
            tenant = getattr(_cl, "tenant", None)
        api_key, account_sid = tenancy.telnyx_recording_creds(tenant, account_sid_hint)
        if not (api_key and account_sid):
            logger.warning("Telnyx recording skipped for %s: no api_key/account_sid resolved "
                           "(configure Telnyx in Settings -> Telephony)", call_sid)
            return
        if account_sid_hint:
            _remember_telnyx_account_sid(tenant, account_sid)
        # TeXML's Recordings sub-resource mirrors Twilio's Compatibility API. {account_sid}
        # is the Telnyx ACCOUNT sid (settings.TELNYX ACCOUNT_SID) — confirmed by decoding a
        # live TeXML fetch request; the TeXML app/connection id silently fails here.
        url = f"https://api.telnyx.com/v2/texml/Accounts/{account_sid}/Calls/{call_sid}/Recordings.json"
        # Callback goes to the RELAY's public base — the one tunnel guaranteed live (Telnyx
        # is already fetching TwiML from it); PUBLIC_BASE_URL (Django) may not be exposed.
        relay_base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
        lead_q = f"&lead_id={lead_id}" if lead_id else ""
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            data={
                "RecordingChannels": "dual",
                "RecordingStatusCallback":
                    f"{relay_base}/voice/recording-callback?call_sid={call_sid}{lead_q}",
            },
            timeout=10,
        )
        if r.status_code not in (200, 201):
            logger.warning("Telnyx recording-start failed for call %s: %s %s",
                           call_sid, r.status_code, r.text[:300])
            return
        _mark_pending("telnyx", call_sid, lead_id)
    except Exception:
        logger.exception("start_telnyx_recording failed for call %s", call_sid)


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


def fetch_telnyx_recording(call_sid: str, lead_id=None, timeout_s: int = 60, tenant_id=None) -> None:
    """Pull a finished Telnyx recording: poll the TeXML Recordings list for this call and
    download the mp3 once it appears. `call_sid` must be the `v3:…` TeXML CallSid. Fired
    from the relay's /voice/recording-callback (Telnyx says it's ready) and as a
    post-hangup backstop from _finalize — whichever runs first wins, the other no-ops on
    recording_file. Runs in a background thread; never raises.

    The CallLog is re-resolved inside the loop, not just once: for inbound calls the row is
    only created by save_call at hangup, which can land AFTER the recording-ready callback."""
    import time

    try:
        from voice import tenancy

        tenant = tenancy.resolve_tenant(tenant_id) if tenant_id else None
        if tenant is None:
            _cl = find_call_log("telnyx", call_sid, lead_id=lead_id)
            tenant = getattr(_cl, "tenant", None)
        api_key, account_sid = tenancy.telnyx_recording_creds(tenant)
        if not (api_key and account_sid):
            logger.warning("Telnyx recording fetch skipped for %s: no api_key/account_sid", call_sid)
            return
        url = f"https://api.telnyx.com/v2/texml/Accounts/{account_sid}/Calls/{call_sid}/Recordings.json"
        headers = {"Authorization": f"Bearer {api_key}"}
        call_log, media = None, ""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if call_log is None:
                call_log = find_call_log("telnyx", call_sid, lead_id=lead_id)
                if call_log is not None and call_log.recording_file:
                    return
            if not media:
                r = requests.get(url, headers=headers, timeout=15)
                if r.status_code == 200:
                    items = (r.json() or {}).get("recordings") or (r.json() or {}).get("data") or []
                    if items:
                        media = (items[0].get("recording_urls", {}).get("mp3")
                                 or items[0].get("media_url", ""))
            if call_log is not None and media:
                # Pre-signed S3 URL — self-authenticating; adding our Bearer header makes
                # S3 reject it with 400 (confirmed live), so no headers here.
                store_recording(call_log, media)
                return
            time.sleep(3)
        if call_log is not None and call_log.recording_status == "pending":
            call_log.recording_status = "failed"
            call_log.save(update_fields=["recording_status"])
        logger.warning("Telnyx recording for call %s not stored within %ss (call_log=%s, media=%s)",
                       call_sid, timeout_s, getattr(call_log, "pk", None), bool(media))
    except Exception:
        logger.exception("fetch_telnyx_recording failed for call %s", call_sid)


def fetch_for_session(call_sid: str, lead_id=None) -> None:
    """Post-hangup backstop for the relay's _finalize: derive the `v3:…` TeXML CallSid from
    the CallLog (the ws-session callSid is a useless UUID for Telnyx's recording API) and
    pull the recording. Outbound rows carry the dial-time `telnyx:v3:…` id; inbound rows
    carry the UUID → nothing to derive, and the /voice/recording-callback path covers them.

    Takes primitives, not a Session object — this is Celery-task-dispatched (see
    fetch_for_session_task below) and task args must be JSON-serializable."""
    try:
        call_log = find_call_log("telnyx", call_sid, lead_id=lead_id)
        rid = getattr(call_log, "retell_call_id", "") or ""
        sid = rid.split(":", 1)[1] if rid.startswith("telnyx:") else ""
        if sid and sid != call_sid:
            fetch_telnyx_recording(sid, lead_id=lead_id)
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


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def start_telnyx_recording_task(self, call_sid: str, lead_id=None, tenant_id=None, account_sid_hint: str = ""):
    start_telnyx_recording(call_sid, lead_id, tenant_id=tenant_id, account_sid_hint=account_sid_hint)


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def fetch_telnyx_recording_task(self, call_sid: str, lead_id=None, timeout_s: int = 60, tenant_id=None):
    fetch_telnyx_recording(call_sid, lead_id=lead_id, timeout_s=timeout_s, tenant_id=tenant_id)


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def fetch_for_session_task(self, call_sid: str, lead_id=None):
    fetch_for_session(call_sid, lead_id=lead_id)


@shared_task
def purge_expired_recordings_task():
    """Beat-scheduled daily (config/celery.py): enforce the recording retention window."""
    return purge_expired_recordings()


def store_recording(call_log, download_url: str, auth=None, headers=None) -> bool:
    """Download a finished recording, validate it, and attach it to `call_log`. Returns
    True on success. Never raises — webhook handlers must still 200 so the carrier
    doesn't retry forever.

    Hardening (Part P1.10):
    - Idempotent: a duplicate carrier webhook (redelivery, both the callback AND the
      post-hangup poll racing) hits the recording_file guard and produces ONE file.
    - Size-capped (RECORDING_MAX_MB) and content-type-sanity-checked (audio/* or
      octet-stream) so a wrong/hostile URL can't fill the disk or store an HTML error
      page as a "recording".
    - A sha256 of the stored bytes goes on CallLog.recording_sha256 for later integrity
      checks (e.g. after a storage migration)."""
    import hashlib

    from django.conf import settings as dj_settings
    from django.core.files.base import ContentFile

    if call_log.recording_file:
        logger.info("CallLog %s already has a recording — skipping duplicate store", call_log.pk)
        return True

    max_bytes = int(getattr(dj_settings, "RECORDING_MAX_MB", 100)) * 1024 * 1024
    try:
        resp = requests.get(download_url, auth=auth, headers=headers, timeout=30)
        resp.raise_for_status()

        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype and not (ctype.startswith("audio/") or ctype == "application/octet-stream"):
            raise ValueError(f"unexpected content-type {ctype!r} for a recording")
        if len(resp.content) > max_bytes:
            raise ValueError(f"recording too large ({len(resp.content)} bytes > {max_bytes})")
        if not resp.content:
            raise ValueError("empty recording body")

        call_log.recording_sha256 = hashlib.sha256(resp.content).hexdigest()
        call_log.recording_file.save(f"{call_log.pk}.mp3", ContentFile(resp.content), save=False)
        call_log.recording_status = "ready"
        call_log.save(update_fields=["recording_file", "recording_status", "recording_sha256"])
        return True
    except Exception:
        logger.exception("Recording download failed for CallLog %s", call_log.pk)
        call_log.recording_status = "failed"
        call_log.save(update_fields=["recording_status"])
        return False


def purge_expired_recordings(retention_days: int | None = None) -> int:
    """Delete recording files older than the retention window (Part P1.10). The CallLog
    row itself (transcript, summary, metadata) is kept — only the audio is removed, with
    recording_status flipped to "expired" so the UI explains why playback is gone.
    Returns the number of recordings purged."""
    from datetime import timedelta

    from django.conf import settings as dj_settings
    from django.utils import timezone as djtz

    from crm.models import CallLog

    days = retention_days if retention_days is not None else int(
        getattr(dj_settings, "RECORDING_RETENTION_DAYS", 90))
    cutoff = djtz.now() - timedelta(days=days)
    purged = 0
    qs = (CallLog.objects.filter(recording_status="ready", created_at__lt=cutoff)
          .exclude(recording_file=""))
    for call_log in qs.iterator():
        try:
            call_log.recording_file.delete(save=False)
            call_log.recording_file = ""
            call_log.recording_status = "expired"
            call_log.save(update_fields=["recording_file", "recording_status"])
            purged += 1
        except Exception:
            logger.exception("Failed to purge recording for CallLog %s", call_log.pk)
    if purged:
        logger.info("Purged %d expired recording(s) (retention %sd)", purged, days)
    return purged
