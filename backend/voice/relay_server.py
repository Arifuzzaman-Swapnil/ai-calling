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
from voice import agent, state, tenancy, tools  # noqa: E402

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


def _twiml(lead_id, tenant_id, to_number="", provider="twilio", from_number="",
           brain="", brain_model="") -> str:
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
    greeting = tenancy.greeting(tenant, lead, direction)
    params = f'<Parameter name="provider" value={quoteattr(provider)}/>'
    params += f'<Parameter name="direction" value="{direction}"/>'
    if lead_id:
        params += f'<Parameter name="lead_id" value={quoteattr(str(lead_id))}/>'
    if tenant is not None:
        params += f'<Parameter name="tenant_id" value="{tenant.id}"/>'
    # Multi-brain (Phase 1.5): carry the dial-time resolved brain into the relay setup as a
    # <Parameter> — ConversationRelay only propagates <Parameter> children as customParameters,
    # NOT the fetch URL's query string, so without this the per-call override is silently lost.
    if brain:
        params += f'<Parameter name="brain" value={quoteattr(brain)}/>'
    if brain_model:
        params += f'<Parameter name="brain_model" value={quoteattr(brain_model)}/>'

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
        # One <Language> per language the session may use — English (active, tenant voice) plus each
        # additional supported language the tenant enabled, so the agent can switch STT+TTS into them
        # mid-call via a {"type":"language"} message. speechModel is only configurable here (nested),
        # not as a top-level attribute — pin Deepgram nova-3 for accented-English accuracy.
        from voice import languages as _langs

        _tp = tcfg.get("TRANSCRIPTION_PROVIDER", "deepgram")
        _sm = tcfg.get("SPEECH_MODEL", "nova-3")
        _en_code = tcfg.get("LANGUAGE", "en")
        _els = [f'<Language code="{_en_code}" transcriptionProvider="{_tp}" speechModel="{_sm}"{voice_attr}/>']
        for _lk in _langs.twiml_languages(tenant):
            if _lk == "en":
                continue
            _els.append(f'<Language code="{_langs.code_for(_lk)}" transcriptionProvider="{_tp}"'
                        f' speechModel="{_sm}" voice={quoteattr(_langs.voice_for(_lk))}/>')
        language_el = "".join(_els)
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
    return xml, lead_id, (tenant.id if tenant is not None else None)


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
    account_sid = request.query_params.get("AccountSid", "")
    # Multi-brain (Phase 1.5): the per-call resolved brain rides the fetch URL query string; read it
    # here so _twiml can re-emit it as a <Parameter> (the query string itself never reaches setup).
    brain = request.query_params.get("brain", "")
    brain_model = request.query_params.get("brain_model", "")
    if not to_number or not from_number or not call_sid or not account_sid:
        try:
            form = await request.form()
            to_number = to_number or form.get("To", "") or ""
            from_number = from_number or form.get("From", "") or ""
            call_sid = call_sid or form.get("CallSid", "") or ""
            account_sid = account_sid or form.get("AccountSid", "") or ""
        except Exception:
            pass
    xml, resolved_lead_id, resolved_tenant_id = await asyncio.to_thread(
        _twiml, lead_id, tenant_id, to_number, provider, from_number, brain, brain_model
    )
    # Start call recording HERE, not at websocket setup: this TeXML fetch carries the
    # `v3:…` CallSid that Telnyx's recording API requires — the ws setup callSid is a UUID
    # it rejects (422, confirmed live). Covers inbound and outbound alike. Dispatched to a
    # Celery worker (not a bare thread) so the TwiML response is never delayed AND the work
    # survives a relay-process restart.
    if provider == "telnyx" and not call_sid and resolved_lead_id:
        # Telnyx does NOT send CallSid on the outbound TeXML fetch (confirmed live: the fetch
        # carries only our lead_id/tenant_id/provider). But the dial already persisted the v3
        # call_control_id on the CallLog — derive it so recording still starts. Timing is right:
        # the fetch fires when the call is answered, exactly when the Recordings API can record.
        from voice.recording import resolve_telnyx_call_sid

        call_sid = await asyncio.to_thread(resolve_telnyx_call_sid, resolved_lead_id)
    if provider == "telnyx" and not call_sid:
        # Recording can ONLY start with a CallSid. Telnyx didn't send one and none was derivable
        # from the lead (e.g. inbound, or the CallLog wasn't stored yet) — make that observable.
        logger.warning("REC-DBG twiml NO-CallSid — recording cannot start; Telnyx sent no CallSid "
                       "and none derivable from lead=%s. tenant_resolved=%s allparams=%s",
                       resolved_lead_id, resolved_tenant_id, dict(request.query_params))
    elif provider == "telnyx" and call_sid:
        # A recording failure must never break the call itself: enqueue best-effort and always
        # return the TwiML below, even if dispatch raises (e.g. broker down when not eager).
        try:
            from voice.recording import start_telnyx_recording_task

            # REC-DBG (temporary): surface exactly what the TeXML fetch carried, into SystemLog.
            logger.warning("REC-DBG twiml call_sid=%s tenant_q=%s tenant_resolved=%s account_sid=%r lead=%s "
                           "allparams=%s",
                           call_sid, tenant_id, resolved_tenant_id, account_sid, resolved_lead_id,
                           dict(request.query_params))
            await asyncio.to_thread(
                start_telnyx_recording_task.apply_async,
                args=(call_sid, resolved_lead_id, resolved_tenant_id, account_sid),
                task_id=f"start-recording:telnyx:{call_sid}",
            )
        except Exception:
            logger.exception("recording dispatch failed for call %s (call proceeds)", call_sid)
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
        try:
            from voice.recording import fetch_telnyx_recording_task

            await asyncio.to_thread(
                fetch_telnyx_recording_task.apply_async,
                args=(call_sid, lead_id),
                task_id=f"fetch-recording:telnyx:{call_sid}",
            )
        except Exception:
            logger.exception("recording fetch-dispatch failed for call %s", call_sid)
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


# ── Silence / turn-taking watchdog ───────────────────────────────────────────────────────────
# ConversationRelay emits no "caller went quiet" event, so we race each caller frame against a
# timeout (their thinking time + the playtime of the line WE last spoke, so we never rush the
# caller while our own audio is still playing). After one nudge and continued silence, wrap up.
_SILENCE_NUDGE_S = float(settings.VOICE.get("SILENCE_NUDGE_SECONDS", 9.0))
_SILENCE_END_S = float(settings.VOICE.get("SILENCE_END_SECONDS", 13.0))
_SILENCE_NUDGE_LINE = "Are you still there? Take your time — I'm happy to wait."
_SILENCE_END_LINE = "I'll let you go for now, and have the team follow up. Take care!"


def _speech_seconds(text: str) -> float:
    """Rough spoken duration of a TTS line (~2.5 words/sec) so the silence timer waits for our
    own line to finish playing before it starts counting the caller's silence."""
    words = len((text or "").split())
    return max(2.0, min(10.0, words / 2.5 + 0.6))


@app.websocket("/voice/relay")
async def relay(ws: WebSocket):
    await ws.accept()
    session = None
    partial = ""  # most complete interim transcript while last=false (per-connection buffer)
    silence_strikes = 0   # 0 = attentive, 1 = nudged once, then wrap up
    speak_secs = 0.0      # est. playtime of the last line WE sent (not counted as caller silence)
    try:
        while True:
            # Turn-taking: no caller frame within (our last line's playtime + a silence window)
            # means they went quiet. First timeout nudges; a second ends the call gracefully.
            window = _SILENCE_NUDGE_S if silence_strikes == 0 else _SILENCE_END_S
            try:
                msg = await asyncio.wait_for(ws.receive_json(), timeout=speak_secs + window)
            except asyncio.TimeoutError:
                if session is None:
                    break  # never set up and nobody's speaking — let the socket close
                if silence_strikes == 0:
                    await ws.send_json({"type": "text", "token": _SILENCE_NUDGE_LINE,
                                        "last": True, "interruptible": True})
                    silence_strikes = 1
                    speak_secs = _speech_seconds(_SILENCE_NUDGE_LINE)
                    continue
                await ws.send_json({"type": "text", "token": _SILENCE_END_LINE,
                                    "last": True, "interruptible": False})
                try:
                    await asyncio.to_thread(
                        tools.run_tool, session, "send_notification",
                        {"summary": "Caller went silent — ended the call; team to follow up."})
                except Exception:
                    logger.exception("silence-end notification failed")
                await asyncio.sleep(_speech_seconds(_SILENCE_END_LINE))
                break
            # A frame arrived → the caller is engaged: reset the silence budget.
            speak_secs = 0.0
            silence_strikes = 0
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
                # Guess the caller's language from their phone country so the agent can proactively
                # offer it (e.g. Spanish for a +34/+52 caller). Active language still starts English.
                from voice import languages as _langs

                session.likely_language = _langs.detect_language(session.phone or "")
                # Multi-brain (Phase 1.5): outbound calls carry the resolved brain as a customParameter;
                # inbound/default calls resolve from the tenant/platform default. Defaults to openai so
                # existing calls are unchanged — only an explicit gemini selection routes to the new
                # brains layer. ALL of this runs off the event loop (ORM inside) and degrades an
                # unconfigured provider to openai so a lost/missing key never yields a dead call.
                from voice import brains as _brains

                _brain = (params.get("brain") or "").strip().lower()
                _bmodel = (params.get("brain_model") or "").strip()

                def _resolve_call_brain():
                    override = _brain if _brain in ("openai", "gemini") else ""
                    res = _brains.resolve_brain(
                        manual_override=override,
                        tenant=tenancy.resolve_tenant(session.tenant_id))
                    if not res["available"]:
                        return "openai", ""  # requested/default provider isn't configured — fall back
                    # Honor the exact dial-time model when an explicit override rode the URL.
                    model = _bmodel if (override and _bmodel) else res["model"]
                    return res["provider"], model

                _brain, _bmodel = await asyncio.to_thread(_resolve_call_brain)
                session.brain_provider = _brain if _brain in ("openai", "gemini") else "openai"
                session.brain_model = _bmodel
                await asyncio.to_thread(agent.init_session, session)
                await asyncio.to_thread(state.save, session)
                # Best-effort call recording — one hook covers both inbound and outbound
                # (a dial-time hook in telephony.py/telephony_telnyx.py can't reach inbound).
                from voice import recording

                await asyncio.to_thread(recording.start_recording, session)
                # The caller is now hearing the TeXML welcome greeting — don't count it as silence.
                speak_secs = 7.0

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

                # Filler hook: if this turn triggers a tool round-trip (e.g. lookup_info at ~3s),
                # speak an instant line so it isn't dead air. agent.respond runs in a worker
                # thread, so the callback schedules the async send back onto this event loop. The
                # filler is preemptible — the real reply below stops it the moment it's ready.
                loop = asyncio.get_running_loop()
                _streamed = {"any": False}  # set when the Gemini reply was spoken chunk-by-chunk

                def _on_tool_start(names):
                    line = agent.filler_for_tools(names)
                    asyncio.run_coroutine_threadsafe(
                        ws.send_json({"type": "text", "token": line, "last": True,
                                      "interruptible": True, "preemptible": True}),
                        loop,
                    )

                # Stream the reply (Phase 1.6/2.1): speak each chunk as it's generated so the agent
                # starts talking at the first word. Block per chunk (fut.result) to keep frames in order
                # and apply natural backpressure. Runs on the worker thread → marshal to the loop.
                def _on_token(chunk):
                    _streamed["any"] = True
                    try:
                        asyncio.run_coroutine_threadsafe(
                            ws.send_json({"type": "text", "token": chunk, "last": False,
                                          "interruptible": True}),
                            loop,
                        ).result(timeout=5)
                    except Exception:
                        logger.exception("streaming token send failed")

                # Streaming is OFF by default (settings.VOICE_STREAMING) for cleaner turn-taking: with
                # no _on_token both brains return the whole reply and the relay sends it as one message
                # (the _streamed["any"] branch below stays in the non-streamed path). Flip the flag on
                # to re-enable token streaming once barge-in is hardened.
                _token_cb = _on_token if getattr(settings, "VOICE_STREAMING", False) else None

                # Multi-brain dispatch: an explicit Gemini selection takes the brains path; OpenAI/
                # default calls agent.respond directly.
                if getattr(session, "brain_provider", "openai") == "gemini":
                    from voice import brains as _brains

                    reply = await asyncio.to_thread(
                        _brains.run_turn, session, user_text, _on_tool_start, _token_cb)
                else:
                    reply = await asyncio.to_thread(
                        agent.respond, session, user_text, _on_tool_start, _token_cb)
                await asyncio.to_thread(state.save, session)
                # If switch_language ran this turn, tell ConversationRelay to change STT+TTS BEFORE
                # the (now non-English) reply is spoken. Mirrors the pending_end handling below.
                if getattr(session, "pending_language", ""):
                    from voice import languages as _langs

                    _code = _langs.code_for(session.pending_language)
                    session.pending_language = ""
                    await ws.send_json({"type": "language", "ttsLanguage": _code,
                                        "transcriptionLanguage": _code})
                # interruptible=True lets the caller barge in over this reply (TwiML default,
                # set per-message too so it holds regardless of provider defaults).
                if _streamed["any"]:
                    # Reply was already spoken chunk-by-chunk (Gemini streaming) — just close the
                    # utterance so the carrier knows the turn is complete.
                    await ws.send_json({"type": "text", "token": "", "last": True, "interruptible": True})
                else:
                    await ws.send_json(
                        {"type": "text", "token": reply, "last": True, "interruptible": True}
                    )
                # Don't count the caller as silent while our reply is still playing.
                speak_secs = _speech_seconds(reply)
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
