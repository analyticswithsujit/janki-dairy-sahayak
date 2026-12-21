"""WebSocket voice endpoint.

Protocol (ws://host/ws/voice?token=<JWT>&lang=hinglish):
  client -> server  binary: 16 kHz mono PCM16 frames (any size; 20-100 ms is typical)
                    text:   {"type": "text", "text": "..."}   typed input, same pipeline
  server -> client  text:   {"type": "speech_start" | "partial" | "final" | "reply" | "tts_start" | "tts_end"
                             | "tts_interrupt" | "error", ...}
                    binary: MP3 chunks of the spoken reply (between "reply" and "tts_end")

Barge-in: each reply runs as a background task, so the socket keeps reading the mic while the reply
is spoken. When the VAD hears the customer start talking (or a new typed message arrives), the
spoken part of the reply is cancelled and "tts_interrupt" tells the browser to stop playback.
The agent step itself is never cancelled half way: a database write (e.g. confirm_order) finishes,
its text reply is still sent, and only the audio is skipped.
Browsers cannot set headers on a WebSocket, so the JWT travels as a query parameter over TLS.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

import anyio
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app.db import transaction
from app.domain.agent import handle_turn
from app.llm.client import LLM, get_llm
from app.obs import new_id
from app.security.auth import Principal, decode_token
from app.security.ratelimit import hit, limits
from app.sheets.export import request_sync
from app.voice.audio import pcm16_to_float
from app.voice.session import VoiceSession
from app.voice.stt import STTEngine, get_stt
from app.voice.tts import EdgeTTS, TTSEngine
from app.voice.vad import Segmenter, SileroVAD

router = APIRouter(tags=["voice"])
log = logging.getLogger(__name__)
MAX_FRAME_BYTES = 64_000


@dataclass
class VoiceDeps:
    stt: STTEngine
    make_segmenter: Callable[[], Segmenter]
    tts: TTSEngine
    llm: LLM


def voice_deps() -> VoiceDeps:
    return VoiceDeps(get_stt(), lambda: Segmenter(SileroVAD()), EdgeTTS(), get_llm())


def _run_agent(llm: LLM, p: Principal, text: str, lang: str) -> dict:
    with transaction() as conn:
        r = handle_turn(conn, llm, p, text, language=lang)
    if r.intent in ("order_confirmed", "cancel_order"):
        request_sync()
    return {"type": "reply", "intent": r.intent, "text": r.reply, "source": r.reply_source,
            "grounded": r.grounded, "data": json.loads(json.dumps(r.data, default=str))}


@router.websocket("/ws/voice")
async def voice_ws(ws: WebSocket, token: str = "", lang: str = "hinglish"):
    try:
        principal = decode_token(token)
    except HTTPException:
        await ws.close(code=4401)
        return
    who = f"user:{principal.user_id}" if principal.user_id else f"name:{principal.username}"
    v = await anyio.to_thread.run_sync(hit, limits()["voice_conn"], who)
    if not v.allowed:
        await ws.close(code=4429)   # app-defined close code: too many connections
        return
    # Resolved only after auth, so an unauthenticated socket never triggers model loading.
    factory = getattr(ws.app.state, "voice_deps", None) or voice_deps
    deps = await anyio.to_thread.run_sync(factory)
    await ws.accept()
    session = VoiceSession(deps.stt, deps.make_segmenter())
    send_lock = asyncio.Lock()          # partials (main loop) and TTS chunks (reply task) share the socket
    job: dict = {"task": None, "phase": None, "mute": False}

    async def send_json(obj: dict) -> None:
        async with send_lock:
            await ws.send_json(obj)

    async def respond(text: str, t_final: float, stt_ms: int | None) -> None:
        job["phase"], job["mute"] = "agent", False
        m: dict = {"turn_id": new_id(), "stt_ms": stt_ms, "outcome": "spoken"}
        try:
            reply = await anyio.to_thread.run_sync(_run_agent, deps.llm, principal, text, lang)
            m["agent_ms"], m["intent"] = round((time.perf_counter() - t_final) * 1000), reply["intent"]
            reply["metrics"] = {"agent_ms": m["agent_ms"], "turn_id": m["turn_id"]}
            await send_json(reply)
            if job["mute"]:                  # the customer started talking while we were thinking
                m["outcome"] = "interrupted_before_audio"
                await send_json({"type": "tts_interrupt"})
                return
            job["phase"] = "tts"
            first, t_tts = True, time.perf_counter()
            async for chunk in deps.tts.stream(reply["text"], lang):
                if first:
                    m["first_audio_ms"] = round((time.perf_counter() - t_final) * 1000)
                    await send_json({"type": "tts_start", "first_audio_ms": m["first_audio_ms"]})
                    first = False
                async with send_lock:
                    await ws.send_bytes(chunk)
            m["tts_ms"] = round((time.perf_counter() - t_tts) * 1000)
            await send_json({"type": "tts_end", "tts_ms": m["tts_ms"]})
        except asyncio.CancelledError:
            m["outcome"] = "barge_in"
            raise
        except Exception:
            m["outcome"] = "error"
            raise
        finally:
            log.info("voice_turn", extra=m)

    async def interrupt() -> None:
        """Stop speaking. The agent phase is allowed to finish (it may be writing an order); only audio stops."""
        t = job["task"]
        if t is None or t.done():
            return
        if job["phase"] == "tts":
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
            await send_json({"type": "tts_interrupt"})
        else:
            job["mute"] = True

    async def start_reply(text: str, stt_ms: int | None = None) -> None:
        v = await anyio.to_thread.run_sync(hit, limits()["turn"], who)   # same budget as /chat and WhatsApp
        if not v.allowed:
            await send_json({"type": "error", "error": "rate_limited", "retry_after_s": v.retry_after_s})
            return
        job["task"] = asyncio.create_task(respond(text, time.perf_counter(), stt_ms))
        job["task"].add_done_callback(_log_failure)

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                data = msg["bytes"]
                if len(data) > MAX_FRAME_BYTES or len(data) % 2:
                    await send_json({"type": "error", "error": "bad_frame"})
                    continue
                events = await anyio.to_thread.run_sync(session.feed, pcm16_to_float(data))
                for ev in events:
                    if ev.type == "speech_start":
                        await interrupt()
                    await send_json(ev.as_json())
                    if ev.type == "final" and ev.text.strip():
                        await _wait_previous(job)
                        await start_reply(ev.text, (ev.metrics or {}).get("stt_ms"))
            elif msg.get("text"):
                try:
                    payload = json.loads(msg["text"])
                except json.JSONDecodeError:
                    await send_json({"type": "error", "error": "bad_json"})
                    continue
                if payload.get("type") == "text" and str(payload.get("text", "")).strip():
                    await interrupt()
                    await _wait_previous(job)
                    await start_reply(str(payload["text"])[:500])
    except WebSocketDisconnect:
        pass
    finally:
        t = job["task"]
        if t is not None and not t.done():
            t.cancel()


async def _wait_previous(job: dict) -> None:
    """Turns are handled in order: a new turn starts after the previous agent step has finished."""
    t = job["task"]
    if t is not None and not t.done():
        try:
            await t
        except (asyncio.CancelledError, Exception):  # noqa: S110 - its failure is logged by _log_failure
            pass


def _log_failure(t: asyncio.Task) -> None:
    if not t.cancelled() and t.exception() is not None:
        log.error("voice reply failed", exc_info=t.exception())
