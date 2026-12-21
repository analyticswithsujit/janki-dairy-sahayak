"""WebSocket voice endpoint.

Protocol (ws://host/ws/voice?token=<JWT>&lang=hinglish):
  client -> server  binary: 16 kHz mono PCM16 frames (any size; 20-100 ms is typical)
                    text:   {"type": "text", "text": "..."}   typed input, same pipeline
  server -> client  text:   {"type": "speech_start" | "partial" | "final" | "reply" | "tts_end" | "error", ...}
                    binary: MP3 chunks of the spoken reply (between "reply" and "tts_end")
Browsers cannot set headers on a WebSocket, so the JWT travels as a query parameter over TLS.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass

import anyio
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app.db import transaction
from app.domain.agent import handle_turn
from app.llm.client import LLM, get_llm
from app.security.auth import Principal, decode_token
from app.sheets.export import request_sync
from app.voice.audio import pcm16_to_float
from app.voice.session import VoiceSession
from app.voice.stt import STTEngine, get_stt
from app.voice.tts import EdgeTTS, TTSEngine
from app.voice.vad import Segmenter, SileroVAD

router = APIRouter(tags=["voice"])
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
    # Resolved only after auth, so an unauthenticated socket never triggers model loading.
    factory = getattr(ws.app.state, "voice_deps", None) or voice_deps
    deps = await anyio.to_thread.run_sync(factory)
    await ws.accept()
    session = VoiceSession(deps.stt, deps.make_segmenter())

    async def respond(text: str, t_final: float) -> None:
        reply = await anyio.to_thread.run_sync(_run_agent, deps.llm, principal, text, lang)
        reply["metrics"] = {"agent_ms": round((time.perf_counter() - t_final) * 1000)}
        await ws.send_json(reply)
        first = True
        async for chunk in deps.tts.stream(reply["text"], lang):
            if first:
                await ws.send_json({"type": "tts_start",
                                    "first_audio_ms": round((time.perf_counter() - t_final) * 1000)})
                first = False
            await ws.send_bytes(chunk)
        await ws.send_json({"type": "tts_end"})

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                data = msg["bytes"]
                if len(data) > MAX_FRAME_BYTES or len(data) % 2:
                    await ws.send_json({"type": "error", "error": "bad_frame"})
                    continue
                events = await anyio.to_thread.run_sync(session.feed, pcm16_to_float(data))
                for ev in events:
                    await ws.send_json(ev.as_json())
                    if ev.type == "final" and ev.text.strip():
                        await respond(ev.text, time.perf_counter())
            elif msg.get("text"):
                try:
                    payload = json.loads(msg["text"])
                except json.JSONDecodeError:
                    await ws.send_json({"type": "error", "error": "bad_json"})
                    continue
                if payload.get("type") == "text" and str(payload.get("text", "")).strip():
                    await respond(str(payload["text"])[:500], time.perf_counter())
    except WebSocketDisconnect:
        pass
