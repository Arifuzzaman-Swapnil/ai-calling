"""
FastAPI server that bridges Twilio ConversationRelay ⇄ our OpenAI voice agent.

Run alongside Django (shares the same DB/models):
    uvicorn voice.relay_server:app --port 8001
Expose with: ngrok http 8001  →  set VOICE_PUBLIC_BASE to the https URL.

Twilio voice handles STT + TTS; this server only does text ↔ LLM ↔ booking tools.
"""
import asyncio
import logging
import os
from xml.sax.saxutils import quoteattr

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings  # noqa: E402
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import Response  # noqa: E402

from tenants.voices import TELNYX_VALID_IDS, VALID_IDS  # noqa: E402
from voice import agent, state, tenancy  # noqa: E402

logger = logging.getLogger("voice.relay")
app = FastAPI()


@app.on_event("startup")
async def _start_scheduler():
    """Dev-only in-process scheduler thread (no-answer retries, 30-min reminders, sheet
    polling). OPT-IN via SCHEDULER_ENABLED=true (ADR-002, Phase 2 2C): Celery Beat is the
    authoritative scheduler in staging/production, and the old default-on here meant a relay
    started without the env var silently double-ran every sweep alongside Beat. Dev keeps the
    thread by setting SCHEDULER_ENABLED=true in .env (the .env.example default)."""
    if os.environ.get("SCHEDULER_ENABLED", "false").lower() in ("1", "true", "yes"):
        from crm.services import scheduler

        await asyncio.to_thread(scheduler.start_background)


def _wss_url() -> str:
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    return base.replace("https://", "wss://").replace("http://", "ws://") + "/voice/relay"


def _wss_realtime_url() -> str:
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    return base.replace("https://", "wss://").replace("http://", "ws://") + "/voice/relay-realtime"


def _tenant_for_number(to_number: str):
    """Inbound routing: map the dialed Twilio number → tenant."""
    if not to_number:
        return None
    from tenants.models import TenantPhoneNumber

    rec = TenantPhoneNumber.objects.filter(e164=to_number).select_related("tenant").first()
    return rec.tenant if rec else None


def _twiml(lead_id, tenant_id, to_number="", provider="twilio", from_number="") -> str:
    """Build ConversationRelay markup using the tenant's voice + greeting.

    Works for both Twilio (TwiML) and Telnyx (TeXML) — the `<Connect><ConversationRelay>`
    element and its WebSocket text protocol are the same; only the voice ids and a couple
    of attributes differ. Outbound carries lead_id + tenant_id; INBOUND resolves the
    tenant from the dialed number (To) and the lead from the CALLER's number (From), so a
    returning lead is recognized and greeted by name with their history loaded.
    """
    from crm.models import Lead

    # `provider` arrives raw off /voice/twiml's query string — an unauthenticated endpoint
    # the carrier fetches for EVERY call — and is interpolated into an XML attribute below,
    # before the branch that reads it. Allowlist here so every caller of _twiml is covered.
    if provider not in ("twilio", "telnyx"):
        provider = settings.VOICE.get("PROVIDER", "twilio")

    # Direction: an explicit lead_id means WE dialed (outbound); a lead resolved from the
    # caller's number (or none) means they called us. Drives which conversation flow the
    # agent follows — never "how can I help you?" on a call we placed.
    direction = "outbound" if lead_id else "inbound"

    tenant = tenancy.resolve_tenant(tenant_id)
    lead = Lead.objects.filter(id=lead_id).first() if lead_id else None
    if tenant is None and lead is not None:
        tenant = getattr(lead, "tenant", None)
    if tenant is None:
        tenant = _tenant_for_number(to_number)

    # Inbound caller-ID lookup: no lead_id param → find the lead by the caller's number.
    if lead is None and from_number:
        from crm.utils.validate import normalize_phone

        e164 = normalize_phone(from_number)
        if e164:
            qs = Lead.objects.filter(phone=e164)
            if tenant is not None:
                qs = qs.filter(tenant=tenant)
            lead = qs.order_by("-created_at").first()
            if lead is not None:
                lead_id = lead.id
                if tenant is None:
                    tenant = getattr(lead, "tenant", None)

    # quoteattr() supplies its own quotes — `value={...}`, never `value="{...}"`. The
    # greeting interpolates a lead's first_name (Sheets/inbound imports) and the tenant's
    # free-text welcome_greeting, so an unescaped `&` in a name like "Tom & Jerry" was
    # enough to emit malformed XML and kill that lead's call.
    greeting = tenancy.greeting(tenant, lead)
    params = f'<Parameter name="provider" value={quoteattr(provider)}/>'
    params += f'<Parameter name="direction" value="{direction}"/>'
    if lead_id:
        params += f'<Parameter name="lead_id" value={quoteattr(str(lead_id))}/>'
    if tenant is not None:
        params += f'<Parameter name="tenant_id" value="{tenant.id}"/>'

    cfg = settings.VOICE
    language_el = ""
    if provider == "telnyx":
        # Telnyx TeXML: Telnyx voice ids (e.g. Telnyx.NaturalHD.astra) + an STT provider +
        # language. It does not use Twilio's interruptSensitivity attribute.
        tcfg = settings.TELNYX
        # Render-time allowlist: the DRF write path validates voice ids, but Django admin
        # and env vars both bypass that. A live call must not die over a bad config value,
        # so fall back and log rather than reject.
        voice = tenancy.telnyx_voice(tenant)
        if voice and voice not in TELNYX_VALID_IDS:
            logger.warning("telnyx voice %r not in catalog — using default", voice[:80])
            voice = tcfg.get("TTS_VOICE", "")
        voice_attr = f" voice={quoteattr(voice)}" if voice else ""
        relay_attrs = (
            f'{voice_attr}'
            f' language="{tcfg.get("LANGUAGE", "en")}"'
            f' transcriptionProvider="{tcfg.get("TRANSCRIPTION_PROVIDER", "deepgram")}"'
            f' interruptible="{cfg.get("INTERRUPTIBLE", "any")}"'
            f' welcomeGreetingInterruptible="{cfg.get("WELCOME_INTERRUPTIBLE", "any")}"'
        )
        # speechModel is only configurable via a nested <Language> element (not a top-level
        # attribute) — pin Deepgram nova-3 for markedly better accented-English accuracy.
        language_el = (
            f'<Language code="{tcfg.get("LANGUAGE", "en")}"'
            f' transcriptionProvider="{tcfg.get("TRANSCRIPTION_PROVIDER", "deepgram")}"'
            f' speechModel="{tcfg.get("SPEECH_MODEL", "nova-3")}"'
            f'{voice_attr}/>'
        )
    else:
        # Twilio TwiML: Twilio/Google voice ids + barge-in sensitivity tuning.
        voice = tenancy.tts_voice(tenant)
        if voice and voice not in VALID_IDS:
            logger.warning("twilio voice %r not in catalog — using default", voice[:80])
            voice = cfg.get("TTS_VOICE", "")
        voice_attr = f" voice={quoteattr(voice)}" if voice else ""
        relay_attrs = (
            f'{voice_attr}'
            f' interruptible="{cfg.get("INTERRUPTIBLE", "any")}"'
            f' welcomeGreetingInterruptible="{cfg.get("WELCOME_INTERRUPTIBLE", "any")}"'
            f' interruptSensitivity="{cfg.get("INTERRUPT_SENSITIVITY", "high")}"'
        )

    # action: where the carrier goes when the relay ends the session (ConversationRelay's
    # {"type": "end", "handoffData": ...} message) — /voice/action turns the handoff data
    # into <Hangup/> (end_call/mark_dnc) or <Dial> (transfer_call) TwiML. Without it the
    # session just drops; with it, transfer/hangup become real actions the agent can take.
    action_url = settings.VOICE["PUBLIC_BASE"].rstrip("/") + "/voice/action"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Connect action="{action_url}">'
        f'<ConversationRelay url="{_wss_url()}" welcomeGreeting={quoteattr(greeting)}{relay_attrs}>'
        f"{language_el}{params}"
        "</ConversationRelay>"
        "</Connect></Response>"
    )
    # lead_id is returned too (inbound resolves it from caller-ID above) so the caller can
    # tag the call recording with it for CallLog reconciliation.
    return xml, lead_id


def _stream_twiml(lead_id, tenant_id, provider="twilio") -> str:
    """Media-stream markup for REALTIME (speech-to-speech) mode: <Connect><Stream> to the
    /voice/relay-realtime WS instead of <ConversationRelay>. voice/realtime.py resolves the
    tenant/lead/prompt/voice from these <Parameter>s (they surface as the media `start` event's
    customParameters), so — unlike _twiml — no greeting/voice is baked into the markup here.
    Works for both Twilio (TwiML) and Telnyx (TeXML): both accept <Stream> under <Connect>."""
    if provider not in ("twilio", "telnyx"):
        provider = settings.VOICE.get("PROVIDER", "twilio")
    params = f'<Parameter name="provider" value={quoteattr(provider)}/>'
    if lead_id:
        params += f'<Parameter name="lead_id" value={quoteattr(str(lead_id))}/>'
    if tenant_id:
        params += f'<Parameter name="tenant_id" value={quoteattr(str(tenant_id))}/>'
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Connect><Stream url="{_wss_realtime_url()}">'
        f"{params}"
        "</Stream></Connect></Response>"
    )


@app.api_route("/voice/twiml", methods=["GET", "POST"])
async def twiml(request: Request):
    """TwiML/TeXML that connects the call to ConversationRelay. Outbound passes
    lead_id+tenant_id (+provider=telnyx for Telnyx); inbound resolves tenant from the
    dialed number (To) and defaults to the configured VOICE provider."""
    lead_id = request.query_params.get("lead_id")
    tenant_id = request.query_params.get("tenant_id")
    provider = request.query_params.get("provider") or settings.VOICE.get("PROVIDER", "twilio")
    to_number = request.query_params.get("To", "")
    from_number = request.query_params.get("From", "")
    call_sid = request.query_params.get("CallSid", "")
    if not to_number or not from_number or not call_sid:
        try:
            form = await request.form()
            to_number = to_number or form.get("To", "") or ""
            from_number = from_number or form.get("From", "") or ""
            call_sid = call_sid or form.get("CallSid", "") or ""
        except Exception:
            pass
    xml, resolved_lead_id = await asyncio.to_thread(
        _twiml, lead_id, tenant_id, to_number, provider, from_number
    )
    # Start call recording HERE, not at websocket setup: this TeXML fetch carries the
    # `v3:…` CallSid that Telnyx's recording API requires — the ws setup callSid is a UUID
    # it rejects (422, confirmed live). Covers inbound and outbound alike. Dispatched to a
    # Celery worker (not a bare thread) so the TwiML response is never delayed AND the work
    # survives a relay-process restart.
    if provider == "telnyx" and call_sid:
        from voice.recording import start_telnyx_recording_task

        await asyncio.to_thread(
            start_telnyx_recording_task.apply_async,
            args=(call_sid, resolved_lead_id),
            task_id=f"start-recording:telnyx:{call_sid}",
        )
    return Response(content=xml, media_type="text/xml")


@app.api_route("/voice/twiml-realtime", methods=["GET", "POST"])
async def twiml_realtime(request: Request):
    """Media-stream TwiML/TeXML that bridges the call to the OpenAI Realtime API (speech-to-
    speech) instead of ConversationRelay. Opt-in and non-breaking: the outbound dialer keeps
    using /voice/twiml; dialing here (or pointing an inbound number's webhook at it) runs the
    call in realtime mode. Same query params as /voice/twiml (lead_id, tenant_id, provider)."""
    lead_id = request.query_params.get("lead_id")
    tenant_id = request.query_params.get("tenant_id")
    provider = request.query_params.get("provider") or settings.VOICE.get("PROVIDER", "twilio")
    xml = _stream_twiml(lead_id, tenant_id, provider)
    return Response(content=xml, media_type="text/xml")


@app.websocket("/voice/relay-realtime")
async def relay_realtime(ws: WebSocket):
    """OpenAI Realtime (speech-to-speech) media-stream bridge — see voice/realtime.py."""
    from voice import realtime

    await realtime.handle_stream(ws)


@app.get("/voice/health")
async def health():
    return {"status": "ok", "wss": _wss_url()}


@app.get("/voice/meta")
async def meta():
    """Release identity (Phase 2, 2M). The deploy smoke asserts this git_sha equals
    /api/meta's — Django and the relay share the voice/TwiML contract and must never run
    from different builds."""
    return {
        "service": "relay",
        "environment": os.environ.get("DJANGO_ENV", "local"),
        "git_sha": os.environ.get("GIT_SHA", ""),
        "build_time": os.environ.get("BUILD_TIME", ""),
    }


def _handoff_twiml(handoff_raw: str) -> str:
    """TwiML for <Connect action> after the relay ends a session: <Dial> for an armed
    transfer, else <Hangup/>. Defaults to <Hangup/> on anything unparseable — a broken
    handoff payload must never leave the caller in dead air on an open line."""
    import json as json_mod
    import re

    try:
        handoff = json_mod.loads(handoff_raw) if handoff_raw else {}
    except (ValueError, TypeError):
        handoff = {}
    if handoff.get("reason") == "transfer":
        # Only +/digits may reach the <Dial> body — the number came through JSON on a
        # carrier round-trip, so sanitize rather than trusting it into markup.
        to = re.sub(r"[^+0-9]", "", handoff.get("to") or "")
        if to:
            return ('<?xml version="1.0" encoding="UTF-8"?>'
                    f"<Response><Dial>{to}</Dial></Response>")
    return '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'


@app.api_route("/voice/action", methods=["GET", "POST"])
async def action(request: Request):
    """<Connect action> target. The carrier calls this when the ConversationRelay session
    ends; HandoffData carries what end_call/transfer_call/mark_dnc armed on the session."""
    handoff_raw = request.query_params.get("HandoffData", "")
    if not handoff_raw:
        try:
            form = await request.form()
            handoff_raw = form.get("HandoffData", "") or ""
        except Exception:
            pass
    return Response(content=_handoff_twiml(handoff_raw), media_type="text/xml")


@app.api_route("/voice/recording-callback", methods=["GET", "POST"])
async def recording_callback(request: Request):
    """Telnyx RecordingStatusCallback target (stamped by voice/recording.py when the
    recording was started). Lives on the relay because its tunnel is the one guaranteed
    to be publicly reachable. We ignore the callback's own payload shape and just pull the
    recording via the verified Recordings.json path, keyed by our own query params."""
    call_sid = request.query_params.get("call_sid", "")
    lead_id = request.query_params.get("lead_id") or None
    if call_sid:
        from voice.recording import fetch_telnyx_recording_task

        await asyncio.to_thread(
            fetch_telnyx_recording_task.apply_async,
            args=(call_sid, lead_id),
            task_id=f"fetch-recording:telnyx:{call_sid}",
        )
    return {"received": True}


def _start_sample_recording(call_sid: str) -> None:
    """Best-effort: arm Telnyx call recording for a `generate_voice_samples` call, called from
    sample_twiml right as Telnyx fetches the TwiML — the one moment we KNOW the call is
    genuinely answered (Telnyx only fetches TeXML once a call is in-progress), so this is more
    reliable than the calling script guessing timing from a separate process."""
    try:
        import requests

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


@app.api_route("/voice/sample-twiml", methods=["GET", "POST"])
async def sample_twiml(request: Request):
    """Static TwiML/TeXML for `generate_voice_samples`: speak one fixed line in the given
    voice, then hang up. Lives on the relay (not the Django API) because in a typical
    single-tunnel dev setup only VOICE_PUBLIC_BASE is exposed — see api.views.sample_twiml
    for the Django-side twin, used if PUBLIC_BASE_URL is separately tunneled."""
    from api.auth import verify_telnyx_signature
    from voice.twiml_safe import SAFE_HANGUP, is_known_voice, sample_twiml_xml

    voice = request.query_params.get("voice", "")
    text = request.query_params.get("text", "Hello.")
    call_sid = request.query_params.get("call_sid", "")
    raw_body = await request.body()  # read once, before .form() consumes the stream
    if not call_sid:
        try:
            form = await request.form()
            call_sid = form.get("CallSid", "") or ""
        except Exception:
            pass
    # Validate before the Telnyx side effect — see the Django twin in api.views.
    if not is_known_voice(voice):
        return Response(content=SAFE_HANGUP, media_type="text/xml")
    # Only a genuinely Telnyx-signed fetch may arm recording on the supplied call_sid.
    signed = verify_telnyx_signature(
        request.headers.get("telnyx-signature-ed25519", ""),
        request.headers.get("telnyx-timestamp", ""),
        raw_body,
    )
    if call_sid and signed:
        await asyncio.to_thread(_start_sample_recording, call_sid)
    elif call_sid:
        logger.warning("sample_twiml(relay): unsigned/invalid request — skipping recording for %r",
                       call_sid[:80])
    return Response(content=sample_twiml_xml(voice, text), media_type="text/xml")


@app.websocket("/voice/relay")
async def relay(ws: WebSocket):
    await ws.accept()
    session = None
    partial = ""  # most complete interim transcript while last=false (per-connection buffer)
    try:
        while True:
            msg = await ws.receive_json()
            mtype = msg.get("type")

            if mtype == "setup":
                params = msg.get("customParameters") or {}
                session = state.get_or_create(
                    msg.get("callSid", msg.get("sessionId", "unknown")),
                    lead_id=params.get("lead_id") or None,
                    tenant_id=params.get("tenant_id") or None,
                    phone=msg.get("from", ""),
                    provider=params.get("provider") or settings.VOICE.get("PROVIDER", "twilio"),
                    direction=params.get("direction") or "outbound",
                )
                await asyncio.to_thread(agent.init_session, session)
                await asyncio.to_thread(state.save, session)
                # Best-effort call recording — one hook covers both inbound and outbound
                # (a dial-time hook in telephony.py/telephony_telnyx.py can't reach inbound).
                from voice import recording

                await asyncio.to_thread(recording.start_recording, session)

            elif mtype == "prompt":
                if session is None:
                    logger.warning("prompt before setup — ignoring (no session)")
                    continue
                text = msg.get("voicePrompt", "") or ""
                if not msg.get("last", True):
                    # Interim transcript: keep the most complete partial and wait for the final.
                    # Still heartbeats (state.save stamps last_activity) — a long uninterrupted
                    # utterance must keep protecting the call from the stale-call sweep, not
                    # just the moment a final transcript lands.
                    partial = text or partial
                    await asyncio.to_thread(state.save, session)
                    continue
                # Final turn: prefer the provider's complete utterance, fall back to the last
                # interim if the final arrived empty (so partial speech is never dropped).
                user_text = (text or partial).strip()
                partial = ""
                if not user_text:
                    continue
                reply = await asyncio.to_thread(agent.respond, session, user_text)
                await asyncio.to_thread(state.save, session)
                # interruptible=True lets the caller barge in over this reply (TwiML default,
                # set per-message too so it holds regardless of provider defaults).
                await ws.send_json(
                    {"type": "text", "token": reply, "last": True, "interruptible": True}
                )
                # A tool armed end_call/transfer_call/mark_dnc during this turn: gracefully
                # end the session AFTER the goodbye above was sent — the carrier then hits
                # <Connect action> (/voice/action) with this handoff data and gets <Hangup/>
                # or <Dial> TwiML. Breaking the loop still runs _finalize below.
                if getattr(session, "pending_end", None):
                    import json as json_mod

                    await ws.send_json({
                        "type": "end",
                        "handoffData": json_mod.dumps(session.pending_end),
                    })
                    break

            elif mtype == "interrupt":
                # Caller spoke over the agent: Twilio already muted the TTS. Trim the last
                # assistant turn to only the words actually heard so the model's memory of
                # the call matches what the caller received, then wait for their full prompt.
                if session is None:
                    continue
                spoken = msg.get("utteranceUntilInterrupt", "") or ""
                await asyncio.to_thread(agent.apply_interrupt, session, spoken)
                await asyncio.to_thread(state.save, session)

            elif mtype in ("error", "close"):
                break

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("relay error")
    finally:
        if session:
            await asyncio.to_thread(_finalize, session)


def _finalize(session):
    """Persist the call transcript + summary + lead score after the call ends (Part M-6)."""
    if session.ended:
        return
    session.ended = True
    state.pop(session.call_sid)
    try:
        from voice.postcall import save_call
        save_call(session)
    except Exception:
        logger.exception("post-call save failed")
    # Post-hangup backstop pull of the call recording (Telnyx) in case the
    # RecordingStatusCallback never lands. Dispatched to a Celery worker — polling can take
    # up to a minute and must not hold the websocket-teardown thread, and (unlike a bare
    # thread) the work survives a relay-process restart. fetch_for_session derives the real
    # `v3:…` CallSid from the CallLog — the ws session's callSid is a UUID Telnyx rejects.
    # _finalize runs sync (inside asyncio.to_thread already), so apply_async is called
    # directly rather than awaited.
    if getattr(session, "provider", "") == "telnyx" and not getattr(session, "is_test", False):
        from voice.recording import fetch_for_session_task

        fetch_for_session_task.apply_async(
            args=(session.call_sid, session.lead_id),
            task_id=f"fetch-for-session:telnyx:{session.call_sid}",
        )
