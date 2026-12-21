"""Voice pipeline tests with a real Silero VAD (if installed) and a scripted STT engine."""
import numpy as np
import pytest

from app.voice.audio import SAMPLE_RATE, float_to_pcm16
from app.voice.session import VoiceSession
from app.voice.stt import Transcript
from app.voice.vad import EnergyVAD, Segmenter


class ScriptedSTT:
    def __init__(self, text="kal ke liye 2 kilo paneer"):
        self.text, self.calls = text, []

    def transcribe(self, audio, partial=False):
        self.calls.append((len(audio), partial))
        return Transcript(self.text, "hi", -0.2, len(audio) / 16.0, 5.0)


def tone(seconds, amp=0.3, f=220):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    # harmonic-rich "voiced" signal with syllable-like amplitude modulation
    sig = sum(np.sin(2 * np.pi * f * k * t) / k for k in range(1, 8))
    return (amp * sig / 2 * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SAMPLE_RATE), np.float32)


def stream(session, audio, chunk_ms=40):
    n = int(SAMPLE_RATE * chunk_ms / 1000)
    events = []
    for i in range(0, len(audio), n):
        events += session.feed(audio[i:i + n])
    return events


def test_segmenter_emits_partials_then_one_final():
    stt = ScriptedSTT()
    s = VoiceSession(stt, Segmenter(EnergyVAD()))
    ev = stream(s, np.concatenate([silence(0.5), tone(2.0), silence(0.8)]))
    kinds = [e.type for e in ev]
    assert kinds[0] == "speech_start" and kinds[-1] == "final"
    assert kinds.count("final") == 1 and kinds.count("partial") >= 2
    final = ev[-1]
    assert 2000 <= final.metrics["audio_ms"] <= 2700   # utterance + preroll + hangover
    assert any("first_partial_ms" in e.metrics for e in ev if e.type == "partial")
    assert stt.calls[-1][1] is False and all(p for _, p in stt.calls[:-1])


def test_engine_without_partials_gets_only_the_final():
    stt = ScriptedSTT()
    stt.supports_partials = False   # hosted STT: one request per utterance
    s = VoiceSession(stt, Segmenter(EnergyVAD()))
    ev = stream(s, np.concatenate([silence(0.5), tone(2.0), silence(0.8)]))
    assert [e.type for e in ev] == ["speech_start", "final"]
    assert [p for _, p in stt.calls] == [False]


def test_short_noise_is_dropped():
    s = VoiceSession(ScriptedSTT(), Segmenter(EnergyVAD()))
    ev = stream(s, np.concatenate([silence(0.3), tone(0.1), silence(0.8)]))
    assert [e.type for e in ev] == ["speech_start", "dropped"]


def test_two_utterances_are_split():
    s = VoiceSession(ScriptedSTT(), Segmenter(EnergyVAD()))
    ev = stream(s, np.concatenate([tone(1.0), silence(0.8), tone(1.0), silence(0.8)]))
    assert [e.type for e in ev].count("final") == 2


def test_silero_vad_runs_on_onnx_without_torch():
    pytest.importorskip("onnxruntime")
    import importlib.util
    if importlib.util.find_spec("silero_vad") is None:
        pytest.skip("silero-vad not installed")
    from app.voice.vad import SileroVAD
    vad = SileroVAD()
    p_sil = max(vad(silence(0.032)) for _ in range(10))
    assert 0.0 <= p_sil < 0.2


@pytest.mark.db
def test_websocket_typed_turn_and_audio_turn(client, customer_h, monkeypatch):
    from app.api.main import app
    from app.api.routers import voice
    from app.llm.client import RulesLLM
    from app.voice.tts import SilentTTS

    app.state.voice_deps = lambda: voice.VoiceDeps(
        ScriptedSTT("kal ke liye 2 kilo paneer"), lambda: Segmenter(EnergyVAD()), SilentTTS(), RulesLLM())
    token = customer_h["Authorization"].split()[1]
    try:
        with client.websocket_connect(f"/ws/voice?token={token}") as ws:
            ws.send_json({"type": "text", "text": "namaste"})
            assert ws.receive_json()["intent"] == "smalltalk"
            assert ws.receive_json()["type"] == "tts_end"
            audio = np.concatenate([tone(1.5), silence(0.8)])
            pcm = float_to_pcm16(audio)
            for i in range(0, len(pcm), 1280):          # 40 ms frames, like the browser worklet
                ws.send_bytes(pcm[i:i + 1280])
            msgs = []
            while not msgs or msgs[-1]["type"] not in ("tts_end", "error"):
                msgs.append(ws.receive_json())
            types = [m["type"] for m in msgs]
            assert "speech_start" in types and "final" in types
            reply = next(m for m in msgs if m["type"] == "reply")
            assert reply["intent"] == "quote_readback" and "2 kg Fresh paneer" in reply["text"]
            ws.send_bytes(b"x" * 70_000)
            assert ws.receive_json() == {"type": "error", "error": "bad_frame"}
    finally:
        app.state.voice_deps = None


@pytest.mark.db
def test_websocket_rejects_missing_token(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/voice") as ws:
            ws.receive_json()


class SlowTTS:
    """Speaks for ~4 s in 40 chunks, so there is time to barge in."""
    async def stream(self, text, language="hinglish"):
        import asyncio
        for _ in range(40):
            await asyncio.sleep(0.1)
            yield b"\xff\xf3" + b"\x00" * 100


def _with_deps(app, voice, tts, stt_text="kal ke liye 2 kilo paneer"):
    from app.llm.client import RulesLLM
    app.state.voice_deps = lambda: voice.VoiceDeps(ScriptedSTT(stt_text), lambda: Segmenter(EnergyVAD()), tts, RulesLLM())


@pytest.mark.db
def test_barge_in_stops_the_spoken_reply(client, customer_h):
    from app.api.main import app
    from app.api.routers import voice
    _with_deps(app, voice, SlowTTS())
    token = customer_h["Authorization"].split()[1]
    try:
        with client.websocket_connect(f"/ws/voice?token={token}") as ws:
            ws.send_json({"type": "text", "text": "namaste"})
            assert ws.receive_json()["type"] == "reply"
            assert ws.receive_json()["type"] == "tts_start"
            assert isinstance(ws.receive_bytes(), bytes)            # the reply is being spoken...
            pcm = float_to_pcm16(np.concatenate([tone(1.0), silence(0.8)]))
            for i in range(0, len(pcm), 1280):                      # ...and the customer talks over it
                ws.send_bytes(pcm[i:i + 1280])
            seen = []
            while True:
                m = ws.receive()
                if m.get("text"):
                    seen.append(__import__("json").loads(m["text"])["type"])
                    if seen[-1] == "reply":
                        break
            assert "tts_interrupt" in seen and "tts_end" not in seen   # first reply cut short, never finished
            assert seen.index("tts_interrupt") < seen.index("final")   # stopped as soon as speech started
    finally:
        app.state.voice_deps = None


@pytest.mark.db
def test_interrupt_during_agent_step_keeps_the_reply_text_but_skips_audio(client, customer_h, monkeypatch):
    import time as _t

    from app.api.main import app
    from app.api.routers import voice
    from app.voice.tts import SilentTTS
    real = voice._run_agent

    def slow_agent(*a):
        _t.sleep(0.5)
        return real(*a)
    monkeypatch.setattr(voice, "_run_agent", slow_agent)
    _with_deps(app, voice, SilentTTS())
    token = customer_h["Authorization"].split()[1]
    try:
        with client.websocket_connect(f"/ws/voice?token={token}") as ws:
            ws.send_json({"type": "text", "text": "namaste"})
            ws.send_json({"type": "text", "text": "mera order kahan hai"})     # arrives while the agent works
            msgs = [ws.receive_json() for _ in range(4)]
            assert [m["type"] for m in msgs] == ["reply", "tts_interrupt", "reply", "tts_end"]
            assert msgs[0]["intent"] == "smalltalk" and msgs[2]["intent"] == "order_status"
    finally:
        app.state.voice_deps = None
