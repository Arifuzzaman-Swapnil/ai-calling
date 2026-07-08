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

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings  # noqa: E402
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import Response  # noqa: E402

from voice import agent, state, tenancy  # noqa: E402

logger = logging.getLogger("voice.relay")
app = FastAPI()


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

    greeting = tenancy.greeting(tenant, lead).replace('"', "'")
    params = f'<Parameter name="provider" value="{provider}"/>'
    if lead_id:
        params += f'<Parameter name="lead_id" value="{lead_id}"/>'
    if tenant is not None:
        params += f'<Parameter name="tenant_id" value="{tenant.id}"/>'

    cfg = settings.VOICE
    if provider == "telnyx":
        # Telnyx TeXML: Telnyx voice ids (e.g. Telnyx.Natural.abbie) + an STT provider +
        # language. It does not use Twilio's interruptSensitivity attribute.
        tcfg = settings.TELNYX
        voice = tenancy.telnyx_voice(tenant)
        voice_attr = f' voice="{voice}"' if voice else ""
        relay_attrs = (
            f'{voice_attr}'
            f' language="{tcfg.get("LANGUAGE", "en")}"'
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
            f' interruptible="{cfg.get("INTERRUPTIBLE", "any")}"'
            f' welcomeGreetingInterruptible="{cfg.get("WELCOME_INTERRUPTIBLE", "any")}"'
            f' interruptSensitivity="{cfg.get("INTERRUPT_SENSITIVITY", "high")}"'
        )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response><Connect>"
        f'<ConversationRelay url="{_wss_url()}" welcomeGreeting="{greeting}"{relay_attrs}>'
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
    return {"status": "ok", "wss": _wss_url()}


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
                )
                await asyncio.to_thread(agent.init_session, session)
                await asyncio.to_thread(state.save, session)

            elif mtype == "prompt":
                if session is None:
                    logger.warning("prompt before setup — ignoring (no session)")
                    continue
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
                reply = await asyncio.to_thread(agent.respond, session, user_text)
                await asyncio.to_thread(state.save, session)
                # interruptible=True lets the caller barge in over this reply (TwiML default,
                # set per-message too so it holds regardless of provider defaults).
                await ws.send_json(
                    {"type": "text", "token": reply, "last": True, "interruptible": True}
                )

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
