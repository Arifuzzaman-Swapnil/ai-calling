"""
OpenAI Realtime API bridge for raw audio streaming (Speech-to-Speech).
This replaces the discrete text-turn logic in `agent.py` when voice_mode=realtime.
"""
import asyncio
import json
import logging
from typing import Dict, Any

import websockets
from django.conf import settings
from fastapi import WebSocket, WebSocketDisconnect

from voice import agent, state, tenancy, tools

logger = logging.getLogger("voice.realtime")

# ── temporary: mirror realtime diagnostics to a file (SQLite log contention drops DB logs) ──
try:
    import os as _os
    if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
        _dbg = logging.FileHandler(_os.path.join(settings.BASE_DIR, "realtime_debug.log"))
        _dbg.setLevel(logging.WARNING)
        _dbg.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(_dbg)
        logger.setLevel(logging.WARNING)
        logger.propagate = True
except Exception:
    pass

REALTIME_URL_TEMPLATE = "wss://api.openai.com/v1/realtime?model={model}"

# The transfer redirect fires when Twilio confirms the handoff line finished PLAYING (a "mark"
# echo). MARK_TIMEOUT is the fallback measured from when the line was generated (playout start),
# in case the carrier never echoes the mark. BACKSTOP is a generous liveness net measured from
# tool-execution time — it only trips if the whole handoff flow stalls (e.g. no transcript event
# ever arrives), so it must be long enough never to preempt a normal, arbitrarily long line.
TRANSFER_MARK_TIMEOUT_SEC = 8.0
TRANSFER_BACKSTOP_SEC = 30.0


def _build_tools_config() -> list:
    """Map our tools.OPENAI_TOOLS format to the Realtime API format."""
    rt_tools = []
    for t in tools.OPENAI_TOOLS:
        if t["type"] == "function":
            rt_tools.append({
                "type": "function",
                "name": t["function"]["name"],
                "description": t["function"].get("description", ""),
                "parameters": t["function"].get("parameters", {}),
            })
    return rt_tools


async def handle_stream(ws: WebSocket):
    """
    Bridge a Twilio/Telnyx Media Stream (over FastAPI WebSocket)
    to the OpenAI Realtime API.
    """
    await ws.accept()
    
    session = None
    stream_sid = None
    openai_ws = None
    
    # We will build the transcript by collecting conversation.item.created events
    transcript_builder = []
    # ── temporary audio-flow diagnostics (remove once realtime-over-Telnyx is confirmed) ──
    stats = {"in": 0, "out": 0, "in_types": set(), "oai_types": set()}

    try:
        # 1. Wait for the initial connection message from Twilio/Telnyx
        msg = await ws.receive_text()
        data = json.loads(msg)
        
        if data.get("event") != "start":
            if data.get("event") == "connected":
                # Twilio sometimes sends 'connected' first. Wait for 'start'
                msg = await ws.receive_text()
                data = json.loads(msg)
            
        if data.get("event") != "start":
            logger.warning(f"Expected 'start' event, got {data.get('event')}")
            return
            
        start_data = data.get("start", {})
        # Telnyx uses snake_case (custom_parameters, call_control_id, stream_id); Twilio uses
        # camelCase (customParameters, callSid, streamSid). Handle both or the lead/tenant context
        # (and thus the whole per-tenant prompt) is silently lost on Telnyx calls.
        stream_sid = start_data.get("streamSid") or start_data.get("stream_id") or data.get("stream_id")
        custom_params = start_data.get("customParameters") or start_data.get("custom_parameters") or {}

        # Determine identifiers
        call_sid = (start_data.get("callSid") or start_data.get("call_control_id")
                    or stream_sid or data.get("streamSid"))

        media_format = start_data.get("mediaFormat") or start_data.get("media_format") or {}
        logger.warning(
            "REALTIME start: provider=%s streamSid=%r callSid=%r media_format=%s params=%s raw=%.700s",
            custom_params.get("provider"), stream_sid, call_sid, media_format, dict(custom_params), json.dumps(data),
        )
        # Match OpenAI's audio codec to whatever the carrier actually negotiated: µ-law (PCMU, North
        # America) vs a-law (PCMA, Bangladesh/Asia/EU). A mismatch = garbled audio both directions.
        _enc = str(media_format.get("encoding") or "").upper()
        oai_format = {"PCMU": {"type": "audio/pcmu"}, "PCMA": {"type": "audio/pcma"}}.get(_enc, {"type": "audio/pcmu"})
        if _enc and _enc not in ("PCMU", "PCMA"):
            logger.warning("REALTIME: stream codec %r isn't a G.711 variant OpenAI supports — audio will be garbled.", _enc)

        # 2. Init session
        session = state.get_or_create(
            call_sid,
            lead_id=custom_params.get("lead_id"),
            tenant_id=custom_params.get("tenant_id"),
            provider=custom_params.get("provider") or settings.VOICE.get("PROVIDER", "twilio"),
        )
        
        tenant = tenancy.resolve_tenant(session.tenant_id)
        lead = await asyncio.to_thread(tools.get_lead, session)
        
        # Resolve script and agent prompt just like text mode
        script = await asyncio.to_thread(agent._resolve_call_script, session, lead)
        system_instructions = await asyncio.to_thread(agent.system_prompt, lead, tenant, script)
        
        api_key = tenancy.openai_key()
        model = settings.VOICE.get("OPENAI_REALTIME_MODEL", "gpt-realtime-2.1")
        voice = tenancy.realtime_voice(tenant)
        url = REALTIME_URL_TEMPLATE.format(model=model)

        # 3. Connect to OpenAI Realtime — GA /v1/realtime. The 2024 beta shape (OpenAI-Beta header
        #    + flat session fields) was retired by OpenAI ("beta_api_shape_disabled"), so we use the
        #    GA schema: no beta header, session.type=realtime, nested session.audio.*.
        headers = {"Authorization": f"Bearer {api_key}"}

        async with websockets.connect(url, extra_headers=headers, ping_interval=None) as oai_ws:
            openai_ws = oai_ws

            # Custom VAD silence threshold (tenant override), default 500ms.
            vad_silence_ms = 500
            if hasattr(tenant, 'config') and getattr(tenant.config, 'vad_silence_ms', None):
                vad_silence_ms = tenant.config.vad_silence_ms

            # GA session config. Telephony audio is G.711 u-law = {"type":"audio/pcmu"}; audio-only
            # output (GA can't do audio+text together); voice is per-tenant (Marin/Cedar recommended).
            session_update = {
                "type": "session.update",
                "session": {
                    "type": "realtime",
                    "output_modalities": ["audio"],
                    "instructions": system_instructions,
                    "audio": {
                        "input": {
                            "format": oai_format,
                            "turn_detection": {"type": "server_vad", "silence_duration_ms": vad_silence_ms},
                            "transcription": {"model": "gpt-4o-mini-transcribe"},
                        },
                        "output": {
                            "format": oai_format,
                            "voice": voice,
                        },
                    },
                    "tools": _build_tools_config(),
                }
            }
            await oai_ws.send(json.dumps(session_update))

            # Make the agent speak first so the caller immediately hears the (Marin) voice, and to
            # exercise the OUTBOUND audio path for diagnostics.
            await oai_ws.send(json.dumps({
                "type": "response.create",
                "response": {"instructions": "Greet the caller warmly in one short sentence, then ask how you can help."},
            }))

            # ── deferred live-agent transfer ──
            # transfer_to_agent only ARMS session.pending_transfer; we redirect the call to the
            # human ONLY after the handoff line has finished playing, so the caller isn't cut off.
            # Fast path: on the handoff line's transcript.done we send Twilio a "mark"; its echo
            # means playout finished → redirect. Backstop: a timer armed the moment the tool runs
            # guarantees the redirect still fires even if the transcript/mark events never arrive.
            transfer_state = {"done": False, "marked": False, "backstop": False, "mark_wait": False}

            async def _do_transfer_once():
                if transfer_state["done"]:
                    return
                transfer_state["done"] = True
                ok = await asyncio.to_thread(tools.perform_transfer, session)
                if not ok:
                    logger.warning("deferred transfer did not complete for %s", session.call_sid)
                # The AI leg is finished; close both sockets. On success Twilio has already
                # redirected the leg to the broker; either way the media stream ends cleanly.
                for closer in (oai_ws.close, ws.close):
                    try:
                        await closer()
                    except Exception:
                        pass

            def _arm_timer(key: str, delay: float):
                if transfer_state[key]:
                    return
                transfer_state[key] = True

                async def _run():
                    await asyncio.sleep(delay)
                    await _do_transfer_once()

                asyncio.create_task(_run())

            # Liveness net from tool-execution time — generous so it never preempts a normal
            # handoff line; only trips if the whole flow stalls (e.g. no transcript event arrives).
            def _arm_backstop():
                _arm_timer("backstop", TRANSFER_BACKSTOP_SEC)

            # Fallback from PLAYOUT START (handoff line generated) — redirect if Twilio never
            # echoes the mark, without generation latency eating the budget.
            def _arm_mark_wait():
                _arm_timer("mark_wait", TRANSFER_MARK_TIMEOUT_SEC)

            # Start bidirectional pump
            async def receive_from_twilio():
                try:
                    while True:
                        msg_str = await ws.receive_text()
                        data = json.loads(msg_str)
                        ev = data.get("event")
                        stats["in_types"].add(ev)
                        if ev == "media":
                            payload = (data.get("media") or {}).get("payload")
                            if payload:
                                if stats["in"] == 0:
                                    import base64 as _b64
                                    try:
                                        _dec = len(_b64.b64decode(payload))
                                    except Exception:
                                        _dec = -1
                                    logger.warning("REALTIME first IN frame: b64_len=%s decoded_bytes=%s media_keys=%s",
                                                   len(payload), _dec, list((data.get("media") or {}).keys()))
                                stats["in"] += 1
                                await oai_ws.send(json.dumps({
                                    "type": "input_audio_buffer.append",
                                    "audio": payload,
                                }))
                        elif ev == "mark":
                            # Twilio finished playing our handoff line → now redirect the call.
                            if data.get("mark", {}).get("name") == "handoff":
                                await _do_transfer_once()
                                break
                        elif ev == "stop":
                            break
                except WebSocketDisconnect:
                    pass
                except Exception as e:
                    logger.error(f"Error reading from Twilio: {e}")

            async def receive_from_openai():
                turn_count = 0
                try:
                    while True:
                        msg_str = await oai_ws.recv()
                        evt = json.loads(msg_str)
                        evt_type = evt.get("type")
                        stats["oai_types"].add(evt_type)

                        if evt_type == "error":
                            # Surface API errors (e.g. a retired model / bad schema) instead of
                            # failing silently into a dropped call — this is what caught today's outage.
                            logger.error("OpenAI realtime error: %s", evt.get("error"))
                            continue

                        if evt_type == "input_audio_buffer.speech_started":
                            # Caller started talking. Tell Twilio to clear its playback buffer
                            # so the AI stops talking immediately (barge-in).
                            await ws.send_json({
                                "event": "clear",
                                "streamSid": stream_sid
                            })

                        elif evt_type == "response.output_audio.delta":
                            # Send audio back to Twilio/Telnyx
                            if stats["out"] == 0:
                                import base64 as _b64
                                _d = evt.get("delta") or ""
                                try:
                                    _dec = len(_b64.b64decode(_d))
                                except Exception:
                                    _dec = -1
                                logger.warning("REALTIME first OUT delta: b64_len=%s decoded_bytes=%s", len(_d), _dec)
                            stats["out"] += 1
                            media_msg = {
                                "event": "media",
                                "streamSid": stream_sid,
                                "media": {
                                    "payload": evt.get("delta")
                                }
                            }
                            await ws.send_json(media_msg)
                            
                        elif evt_type == "conversation.item.input_audio_transcription.completed":
                            transcript_builder.append(("user", evt.get("transcript", "")))
                            
                        elif evt_type == "response.output_audio_transcript.done":
                            transcript_builder.append(("assistant", evt.get("transcript", "")))
                            turn_count += 1
                            if turn_count > 0 and turn_count % 30 == 0:
                                # Inject a hidden system prompt to ask the AI to summarize
                                # internal context, helping prevent context window overflow
                                # on very long calls.
                                sum_msg = {
                                    "type": "conversation.item.create",
                                    "item": {
                                        "type": "message",
                                        "role": "system",
                                        "content": [
                                            {
                                                "type": "input_text",
                                                "text": "SYSTEM INSTRUCTION: You have been talking for a while. Please silently summarize the key facts gathered so far in your internal context to prevent losing track of the lead's information."
                                            }
                                        ]
                                    }
                                }
                                await oai_ws.send(json.dumps(sum_msg))

                            # If a transfer is armed, this transcript.done is the handoff line
                            # finishing generation — ask Twilio to signal when it's done PLAYING
                            # (mark echo), then redirect. This only fires for the spoken line, not
                            # the (audio-less) tool-call turn, so the caller always hears it first.
                            if getattr(session, "pending_transfer", False) and not transfer_state["marked"]:
                                transfer_state["marked"] = True
                                try:
                                    await ws.send_json({
                                        "event": "mark",
                                        "streamSid": stream_sid,
                                        "mark": {"name": "handoff"},
                                    })
                                except Exception:
                                    pass
                                _arm_mark_wait()

                        elif evt_type == "response.function_call_arguments.done":
                            # Execute tool
                            call_id = evt.get("call_id")
                            name = evt.get("name")
                            args_str = evt.get("arguments", "{}")
                            
                            try:
                                args = json.loads(args_str)
                            except json.JSONDecodeError:
                                args = {}
                                
                            try:
                                result = await asyncio.to_thread(tools.run_tool, session, name, args)
                            except Exception as e:
                                logger.error(f"Tool {name} failed: {e}")
                                result = f"System Error: The tool '{name}' failed unexpectedly. Do not read this error code out loud. Politely inform the user that the system is currently experiencing an issue and ask to try again later."
                            
                            # Send result back
                            tool_res = {
                                "type": "conversation.item.create",
                                "item": {
                                    "type": "function_call_output",
                                    "call_id": call_id,
                                    "output": str(result)
                                }
                            }
                            await oai_ws.send(json.dumps(tool_res))
                            
                            # Request a new response so the AI can speak the result
                            await oai_ws.send(json.dumps({"type": "response.create"}))

                            # If this tool armed a transfer, guarantee the redirect fires even if
                            # the transcript/mark events never arrive (liveness backstop).
                            if getattr(session, "pending_transfer", False):
                                _arm_backstop()
                            
                except websockets.exceptions.ConnectionClosed:
                    pass
                except Exception as e:
                    logger.error(f"Error reading from OpenAI: {e}")

            await asyncio.gather(
                receive_from_twilio(),
                receive_from_openai(),
            )
            
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("Realtime stream error")
    finally:
        logger.warning(
            "REALTIME summary: caller_frames_in=%s ai_frames_out=%s stream_evt_types=%s openai_evt_types=%s",
            stats["in"], stats["out"],
            sorted(x for x in stats["in_types"] if x),
            sorted(x for x in stats["oai_types"] if x),
        )
        # Wrap up the session and save the call
        if session:
            # Inject the collected transcript into the session
            for role, text in transcript_builder:
                if text.strip():
                    session.transcript.append((role, text.strip()))
                    
            await asyncio.to_thread(_finalize, session)


def _finalize(session):
    """Persist the call transcript + summary + lead score after the call ends."""
    if session.ended:
        return
    session.ended = True
    state.pop(session.call_sid)
    try:
        from voice.postcall import save_call
        save_call(session)
    except Exception:
        logger.exception("post-call save failed")
