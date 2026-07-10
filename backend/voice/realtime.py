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
        stream_sid = start_data.get("streamSid")
        custom_params = start_data.get("customParameters", {})
        
        # Determine identifiers
        call_sid = start_data.get("callSid", data.get("streamSid"))
        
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
        model = settings.VOICE.get("OPENAI_REALTIME_MODEL", "gpt-4o-realtime-preview-2024-10-01")
        url = REALTIME_URL_TEMPLATE.format(model=model)
        
        # 3. Connect to OpenAI Realtime
        headers = {
            "Authorization": f"Bearer {api_key}",
            "OpenAI-Beta": "realtime=v1"
        }
        
        async with websockets.connect(url, extra_headers=headers, ping_interval=None) as oai_ws:
            openai_ws = oai_ws
            
            # Fetch custom silence threshold
            vad_silence_ms = 500
            if hasattr(tenant, 'config') and hasattr(tenant.config, 'vad_silence_ms'):
                vad_silence_ms = tenant.config.vad_silence_ms
            
            # Send session configuration
            session_update = {
                "type": "session.update",
                "session": {
                    "modalities": ["audio", "text"],
                    "instructions": system_instructions,
                    "voice": "alloy",
                    "input_audio_format": "g711_ulaw",
                    "output_audio_format": "g711_ulaw",
                    "turn_detection": {
                        "type": "server_vad",
                        "silence_duration_ms": vad_silence_ms
                    },
                    "tools": _build_tools_config(),
                }
            }
            await oai_ws.send(json.dumps(session_update))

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
                        if data["event"] == "media":
                            audio_chunk = {
                                "type": "input_audio_buffer.append",
                                "audio": data["media"]["payload"]
                            }
                            await oai_ws.send(json.dumps(audio_chunk))
                        elif data["event"] == "mark":
                            # Twilio finished playing our handoff line → now redirect the call.
                            if data.get("mark", {}).get("name") == "handoff":
                                await _do_transfer_once()
                                break
                        elif data["event"] == "stop":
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
                        
                        if evt_type == "input_audio_buffer.speech_started":
                            # Caller started talking. Tell Twilio to clear its playback buffer
                            # so the AI stops talking immediately (barge-in).
                            await ws.send_json({
                                "event": "clear",
                                "streamSid": stream_sid
                            })

                        elif evt_type == "response.audio.delta":
                            # Send audio back to Twilio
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
                            
                        elif evt_type == "response.audio_transcript.done":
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
