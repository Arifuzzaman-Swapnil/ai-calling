"""
FastAPI server that bridges Twilio ConversationRelay ⇄ our OpenAI voice agent.

Run alongside Django (shares the same DB/models):
    uvicorn voice.relay_server:app --port 8001
Expose with: ngrok http 8001  →  set VOICE_PUBLIC_BASE to the https URL.

Twilio voice handles STT + TTS; this server only does text ↔ LLM ↔ booking tools.
"""
import asyncio
import json
import logging
import os
from urllib.parse import urlencode

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings  # noqa: E402
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import Response  # noqa: E402

from voice import agent, state, tenancy, tools  # noqa: E402

logger = logging.getLogger("voice.relay")
app = FastAPI()

# Cross-process-safe debug log for the text/ConversationRelay path. DB (SQLite) log writes
# from the relay process race with Django and get silently dropped, so we mirror the raw WS
# protocol frames to a file — this is how we learn the exact event shape Telnyx sends
# (Twilio camelCase `setup`/`customParameters` vs Telnyx's variant) without guessing.
_dbg = logging.getLogger("voice.relay.debug")
if not _dbg.handlers:
    try:
        _h = logging.FileHandler(os.path.join(settings.BASE_DIR, "relay_text_debug.log"))
        _h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        _dbg.addHandler(_h)
        _dbg.setLevel(logging.INFO)
        _dbg.propagate = False
    except Exception:
        pass


def _speech_seconds(text: str) -> float:
    """Rough spoken duration of a TTS line (~2.5 words/sec) so we can wait for it to finish
    before redirecting a transfer. ConversationRelay gives no playout-complete event."""
    words = len((text or "").split())
    return max(2.0, min(10.0, words / 2.5 + 0.6))


@app.on_event("startup")
async def _start_scheduler():
    """The relay is the long-lived process, so it hosts the DB-driven scheduler
    (no-answer retries, 30-min reminders, Google Sheet polling). Disable with
    SCHEDULER_ENABLED=False (e.g. when running `manage.py run_scheduler` separately)."""
    if os.environ.get("SCHEDULER_ENABLED", "true").lower() in ("1", "true", "yes"):
        from crm.services import scheduler

        await asyncio.to_thread(scheduler.start_background)


def _wss_url() -> str:
    base = settings.VOICE["PUBLIC_BASE"].rstrip("/")
    return base.replace("https://", "wss://").replace("http://", "ws://") + "/voice/relay"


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
            else:
                # Auto-create inbound lead if missing
                logger.info(f"Unknown inbound caller {e164}, creating new Lead.")
                from voice.tenancy import resolve_tenant
                # Try to resolve tenant if not passed, else use global/first tenant
                if tenant is None:
                    tenant = resolve_tenant(tenant_id)
                # Create the lead
                lead = Lead.objects.create(
                    tenant=tenant,
                    phone=e164,
                    first_name="Unknown",
                    last_name="Caller",
                    source="inbound_call",
                    status="new",
                    consent_voice=True, # Implicit consent by calling us
                )
                lead_id = lead.id

    # XML-escape the greeting: an unescaped & / < / > in the welcomeGreeting (e.g. a business
    # name like "Smith & Co") makes the TeXML malformed and Telnyx rejects the whole document.
    from xml.sax.saxutils import escape as _xml_escape

    greeting = _xml_escape(tenancy.greeting(tenant, lead).replace('"', "'"))
    params = f'<Parameter name="provider" value="{provider}"/>'
    if lead_id:
        params += f'<Parameter name="lead_id" value="{lead_id}"/>'
    if tenant is not None:
        params += f'<Parameter name="tenant_id" value="{tenant.id}"/>'

    cfg = settings.VOICE
    lang = tenancy.primary_language(tenant)
    
    if provider == "telnyx":
        # Telnyx TeXML: Telnyx voice ids (e.g. Telnyx.Natural.abbie) + an STT provider +
        # language. It does not use Twilio's interruptSensitivity attribute.
        tcfg = settings.TELNYX
        voice = tenancy.telnyx_voice(tenant)
        voice_attr = f' voice="{voice}"' if voice else ""
        relay_attrs = (
            f'{voice_attr}'
            f' language="{lang}"'
            f' transcriptionProvider="{tcfg.get("TRANSCRIPTION_PROVIDER", "deepgram")}"'
            f' interruptible="{cfg.get("INTERRUPTIBLE", "any")}"'
            f' welcomeGreetingInterruptible="{cfg.get("WELCOME_INTERRUPTIBLE", "any")}"'
        )
    else:
        # Twilio TwiML: Twilio/Google voice ids + barge-in sensitivity tuning.
        voice = tenancy.tts_voice(tenant)
        voice_attr = f' voice="{voice}"' if voice else ""
        relay_attrs = (
            f'{voice_attr}'
            f' transcriptionLanguage="{lang}"'
            f' interruptible="{cfg.get("INTERRUPTIBLE", "any")}"'
            f' welcomeGreetingInterruptible="{cfg.get("WELCOME_INTERRUPTIBLE", "any")}"'
            f' interruptSensitivity="{cfg.get("INTERRUPT_SENSITIVITY", "high")}"'
        )

    # This product runs ONE path: Telnyx ConversationRelay (text — Telnyx does STT + TTS, we
    # exchange text). The raw-audio Realtime path depends on per-route codec negotiation we don't
    # control and produced noisy / dead-air calls, so it is disabled by default via
    # settings.VOICE["ALLOW_REALTIME"]. This guard keeps calls on the clean text path even if a
    # tenant's voice_mode is flipped to "realtime" in the dashboard.
    voice_mode = tenancy.voice_mode(tenant)
    if voice_mode == "realtime" and settings.VOICE.get("ALLOW_REALTIME", False):
        stream_url = _wss_url().replace("/voice/relay", "/voice/stream")
        # Telnyx negotiates the CALL codec per-route and often picks G.729 (or a-law), which the
        # OpenAI Realtime API can't decode → garbled audio + dropped calls. Force the media STREAM
        # to G.711 µ-law both directions so Telnyx transcodes for us regardless of the call codec.
        # (Twilio streams µ-law by default and doesn't accept these attributes.)
        stream_attrs = (' codec="PCMU" bidirectionalMode="rtp" bidirectionalCodec="PCMU"'
                        if provider == "telnyx" else "")
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<Response>\n'
            # Note: Twilio plays <Say> before connecting the Stream, so the caller hears this instantly
            # while the Realtime API WebSocket is connecting in the background.
            f'  <Say>{greeting}</Say>\n'
            '  <Connect>\n'
            f'    <Stream url="{stream_url}"{stream_attrs}>\n'
            f'      {params}\n'
            '    </Stream>\n'
            '  </Connect>\n'
            '</Response>'
        )

    # Belt-and-suspenders: also carry the routing context on the WS URL query string, not just
    # the <Parameter> tags. Twilio delivers <Parameter> values in the `setup` frame's
    # customParameters; if Telnyx omits/renames that frame, the query string still lets the
    # handler resolve tenant + lead from ws.query_params. Harmless for Twilio (it just ignores them).
    q = {"provider": provider}
    if lead_id:
        q["lead_id"] = lead_id
    if tenant is not None:
        q["tenant_id"] = tenant.id
    # CRITICAL: urlencode joins params with raw '&', which is illegal inside an XML attribute —
    # Telnyx's TeXML parser rejects the whole document ("application error" + hangup). Escape it
    # so '&' becomes '&amp;' (Telnyx decodes it back to a valid ws:// query string).
    relay_url = _xml_escape(f"{_wss_url()}?{urlencode(q)}")

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response><Connect>"
        f'<ConversationRelay url="{relay_url}" welcomeGreeting="{greeting}"{relay_attrs}>'
        f"{params}"
        "</ConversationRelay>"
        "</Connect></Response>"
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
    if not to_number or not from_number:
        try:
            form = await request.form()
            to_number = to_number or form.get("To", "") or ""
            from_number = from_number or form.get("From", "") or ""
        except Exception:
            pass
    xml = await asyncio.to_thread(_twiml, lead_id, tenant_id, to_number, provider, from_number)
    return Response(content=xml, media_type="text/xml")


@app.get("/voice/health")
async def health():
    try:
        from django.db import connection
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception as e:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=503, content={"status": "error", "db_error": str(e)})
    return {"status": "ok", "wss": _wss_url()}


@app.post("/voice/amd-webhook")
async def amd_webhook(request: Request):
    """Twilio async AMD callback. Drops the call if it hits a machine."""
    form = await request.form()
    answered_by = form.get("AnsweredBy", "")
    call_sid = form.get("CallSid", "")
    
    if answered_by and answered_by.startswith("machine"):
        def _handle_machine():
            from crm.models import CallLog
            from crm.services.telephony import _client
            from voice import tenancy

            log = CallLog.objects.filter(retell_call_id=f"twilio:{call_sid}").select_related("tenant", "tenant__config", "lead").first()
            if not log:
                return
            log.status = "voicemail"
            log.disposition = "no_answer"
            log.save(update_fields=["status", "disposition"])
            
            account_sid, auth_token, _ = tenancy.twilio_creds(log.tenant)
            try:
                # Play voicemail message and hang up
                config = getattr(log.tenant, "config", None)
                business = getattr(config, "business_name", "us") if config else "us"
                agent_name = getattr(config, "agent_name", "Our team") if config else "Our team"
                
                msg = f"Hi, this is {agent_name} from {business}. Sorry I missed you! Please give me a call back at your convenience, or reply to my text message."
                twiml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Say>{msg}</Say><Hangup/></Response>'
                _client(account_sid, auth_token).calls(call_sid).update(twiml=twiml)
            except Exception as e:
                logger.error("Failed to inject voicemail for call %s: %s", call_sid, e)

            # Mark lead as no_answer and trigger retry sequence
            if log.lead:
                from crm.services.scheduler import mark_no_answer
                mark_no_answer(log)

        await asyncio.to_thread(_handle_machine)
        
    return Response(status_code=200)


@app.post("/voice/recording-callback")
async def recording_callback(request: Request):
    """Webhook triggered by Twilio when a call recording completes."""
    form = await request.form()
    call_sid = form.get("CallSid", "")
    recording_url = form.get("RecordingUrl", "")
    
    if call_sid and recording_url:
        def _save_recording():
            from crm.models import CallLog
            # Twilio recordings are usually returned as JSON/XML, append .mp3 for audio
            if not recording_url.endswith(".mp3"):
                url = f"{recording_url}.mp3"
            else:
                url = recording_url
                
            CallLog.objects.filter(retell_call_id=f"twilio:{call_sid}").update(recording_url=url)
            
        await asyncio.to_thread(_save_recording)
        
    return Response(status_code=200)


# ── Thinking-filler: mask LLM latency with a short spoken backchannel so the caller hears a
#    person thinking, not dead air. NEUTRAL phrases only — they precede the REAL reply, which may
#    itself be an apology/fallback ("Sorry, I didn't catch that"), so a "let me check…" would
#    contradict it. Each ends in terminal punctuation so the provider's TTS flushes it immediately.
_FILLER_DELAY = 0.5  # seconds to wait for a fast reply before bothering to speak a filler
_FILLERS = ["Okay.", "Sure.", "Alright.", "Got it.", "One moment.", "Let me see.", "Mm-hmm.", "Right."]

# Turn-taking / silence policy. ConversationRelay emits NO "caller went quiet" event, so we watch
# for it: while waiting for the caller, if no prompt frame arrives for a bit, nudge once ("still
# there?"), then after a longer gap wrap up gracefully instead of leaving dead air until the carrier
# times out. Windows are configurable per deployment; the last-spoken audio's playtime is added on
# top so the caller is never rushed while our own line is still playing.
_SILENCE_NUDGE_S = float(settings.VOICE.get("SILENCE_NUDGE_SECONDS", 9.0))
_SILENCE_END_S = float(settings.VOICE.get("SILENCE_END_SECONDS", 13.0))
_SILENCE_NUDGE_LINE = "Are you still there? Take your time — I'm happy to wait."
_SILENCE_END_LINE = "I'll let you go for now, and have the team follow up. Take care!"


def _next_filler(session) -> str:
    """Pick a filler avoiding recent repeats (per-session rolling window of 4) so it never sounds
    like a verbal tic across a call."""
    import random

    recent = list(getattr(session, "_recent_fillers", []))
    pool = [f for f in _FILLERS if f not in recent] or _FILLERS
    choice = random.choice(pool)
    try:
        session._recent_fillers = (recent + [choice])[-4:]
    except Exception:
        pass
    return choice


def _open_session(ws: WebSocket, msg: dict):
    """Create/find the call session from a ConversationRelay control frame.

    Tolerant of provider differences: Twilio sends a `setup` frame with camelCase
    `customParameters`/`callSid`/`from`; Telnyx's shape may differ or omit the frame. We read
    the routing context (lead_id/tenant_id/provider) from the frame's parameters if present,
    else fall back to the WS URL query string (which _twiml always appends). This guarantees
    the right tenant/lead even when the `setup` frame is missing or uses different field names.
    """
    params = (msg.get("customParameters") or msg.get("custom_parameters")
              or msg.get("parameters") or {})
    qp = ws.query_params
    call_id = (msg.get("callSid") or msg.get("call_control_id") or msg.get("call_sid")
               or msg.get("sessionId") or msg.get("session_id")
               or qp.get("call_control_id") or "unknown")
    return state.get_or_create(
        call_id,
        lead_id=params.get("lead_id") or qp.get("lead_id") or None,
        tenant_id=params.get("tenant_id") or qp.get("tenant_id") or None,
        phone=msg.get("from") or msg.get("From") or qp.get("from") or "",
        provider=(params.get("provider") or qp.get("provider")
                  or settings.VOICE.get("PROVIDER", "twilio")),
    )


@app.websocket("/voice/relay")
async def relay(ws: WebSocket):
    await ws.accept()
    session = None
    partial = ""  # most complete interim transcript while last=false (per-connection buffer)
    _seen = 0  # raw frames mirrored to relay_text_debug.log for protocol diagnosis
    silence_strikes = 0   # 0 = attentive, 1 = nudged once, then wrap up
    speak_secs = 0.0      # est. playtime of the last audio WE sent (not counted as caller silence)
    try:
        while True:
            # Turn-taking: race the caller's next frame against a silence timeout (their thinking
            # time + our last line's playtime). No frame in that window == the caller went quiet.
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
                # Still silent after the nudge → wrap up gracefully and end the call.
                await ws.send_json({"type": "text", "token": _SILENCE_END_LINE,
                                    "last": True, "interruptible": False})
                try:
                    await asyncio.to_thread(tools.run_tool, session, "send_notification",
                                            {"summary": "Caller went silent — ended the call; team to follow up."})
                except Exception:
                    logger.exception("silence-end notification failed")
                await asyncio.sleep(_speech_seconds(_SILENCE_END_LINE))
                break
            speak_secs = 0.0  # a frame arrived → the caller is engaged; reset the playtime budget
            mtype = msg.get("type")
            if _seen < 8:
                _seen += 1
                _dbg.info("relay<< #%d %s", _seen, json.dumps(msg)[:600])

            if mtype == "setup":
                session = _open_session(ws, msg)
                await asyncio.to_thread(agent.init_session, session)
                await asyncio.to_thread(state.save, session)
                # The caller is now hearing the welcome greeting — don't count that as silence.
                greet = session.transcript[0][1] if getattr(session, "transcript", None) else ""
                speak_secs = _speech_seconds(greet) if greet else 5.0

            elif mtype == "prompt":
                if session is None:
                    # Telnyx may not emit a Twilio-style `setup`; don't drop the caller —
                    # lazily open a session from this frame + the WS query string.
                    _dbg.info("relay<< prompt before setup — lazily opening session")
                    session = _open_session(ws, msg)
                    await asyncio.to_thread(agent.init_session, session)
                    await asyncio.to_thread(state.save, session)
                text = msg.get("voicePrompt", "") or ""
                if not msg.get("last", True):
                    # Interim transcript: keep the most complete partial and wait for the final.
                    partial = text or partial
                    continue
                # Final turn: prefer the provider's complete utterance, fall back to the last
                # interim if the final arrived empty (so partial speech is never dropped).
                user_text = (text or partial).strip()
                partial = ""
                if not user_text:
                    continue
                silence_strikes = 0  # the caller responded — back to attentive
                # Fire the LLM turn as a task. If it's slow (> _FILLER_DELAY) — the common case with
                # a reasoning model — cover the dead air with ONE short, neutral, UN-interruptible
                # "thinking" filler so the caller hears a person thinking, not silence. Fast/trivial
                # turns (a bare "yes") finish before the timer and skip the filler entirely.
                resp_task = asyncio.ensure_future(asyncio.to_thread(agent.respond, session, user_text))
                filler = ""
                done, _pending = await asyncio.wait({resp_task}, timeout=_FILLER_DELAY)
                if not done:
                    filler = _next_filler(session)
                    # interruptible:False — the caller can't talk over the filler. This also closes a
                    # corruption window: a barge-over-filler `interrupt` frame (a filler fragment)
                    # would otherwise be processed AFTER the real reply and overwrite its history.
                    # The filler is deliberately NOT added to session.messages / transcript.
                    await ws.send_json({"type": "text", "token": filler, "last": True, "interruptible": False})
                # A per-turn brain failure (e.g. a transient OpenAI TLS/connect timeout) must NOT
                # end the call. Catch it, speak a short recovery line, and keep the WS open.
                try:
                    reply = await resp_task
                except Exception:
                    logger.exception("respond failed — recovering, keeping call alive")
                    await ws.send_json({
                        "type": "text",
                        "token": "Sorry, I didn't catch that — could you say it again?",
                        "last": True, "interruptible": True,
                    })
                    continue
                await asyncio.to_thread(state.save, session)
                # If the agent armed a live-agent handoff this turn, speak the handoff line
                # UN-interruptibly, wait for it to play, then redirect — so the caller isn't cut off.
                is_transfer = getattr(session, "pending_transfer", False) and not getattr(session, "transferred", False)
                # interruptible=True lets the caller barge in over this reply (TwiML default,
                # set per-message too so it holds regardless of provider defaults).
                await ws.send_json(
                    {"type": "text", "token": reply, "last": True, "interruptible": not is_transfer}
                )
                # Remember how long this reply (plus any filler queued ahead of it) will play, so the
                # next silence window doesn't start counting until the caller has actually heard it.
                speak_secs = _speech_seconds(reply) + (_speech_seconds(filler) if filler else 0.0)
                if is_transfer:
                    # Wait out BOTH the filler (queued ahead of the handoff line) and the handoff
                    # line before redirecting, or we'd cut the caller off mid-sentence.
                    await asyncio.sleep((_speech_seconds(filler) if filler else 0.0) + _speech_seconds(reply))
                    await asyncio.to_thread(tools.perform_transfer, session)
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
        # End of call: save conversation to the CRM (Part M-7)
        if session:
            await asyncio.to_thread(_finalize, session)


@app.websocket("/voice/stream")
async def realtime_stream(ws: WebSocket):
    """Handles raw audio streaming for the OpenAI Realtime API."""
    from voice import realtime
    await realtime.handle_stream(ws)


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
