"""Hosted (OpenAI-compatible) STT: request shape, parsing, partials skipped, config selection."""
import io
import wave

import httpx
import numpy as np
import pytest

from app.voice.stt import VOCAB_PROMPT, OpenAICompatSTT, pcm_to_wav


def _engine(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"Authorization": "Bearer k"})
    return OpenAICompatSTT("https://stt.example/v1/", "k", "whisper-large-v3-turbo", client=client)


def test_pcm_to_wav_is_16k_mono_16bit():
    wav = pcm_to_wav(np.zeros(1600, dtype=np.float32))
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 16000, 1600)


def test_final_transcript_posts_wav_and_parses_verbose_json():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["authorization"]
        seen["body"] = req.content
        return httpx.Response(200, json={"text": " do kilo ghee ", "language": "hindi",
                                         "segments": [{"avg_logprob": -0.2}, {"avg_logprob": -0.4}]})

    tr = _engine(handler).transcribe(np.zeros(16000, dtype=np.float32))
    assert seen["url"] == "https://stt.example/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer k"
    assert b"whisper-large-v3-turbo" in seen["body"] and b"RIFF" in seen["body"]
    assert VOCAB_PROMPT.split(".")[0].encode() in seen["body"]
    assert tr.text == "do kilo ghee" and tr.language == "hindi"
    assert tr.avg_logprob == pytest.approx(-0.3) and tr.audio_ms == 1000


def test_partials_make_no_request():
    def handler(req):
        raise AssertionError("partials must not call the API")

    eng = _engine(handler)
    assert eng.supports_partials is False
    assert eng.transcribe(np.zeros(8000, dtype=np.float32), partial=True).text == ""


def test_http_error_raises():
    eng = _engine(lambda req: httpx.Response(429, json={"error": "rate"}))
    with pytest.raises(httpx.HTTPStatusError):
        eng.transcribe(np.zeros(1600, dtype=np.float32))


def test_missing_key_fails_fast():
    with pytest.raises(RuntimeError, match="STT_API_KEY"):
        OpenAICompatSTT("https://x/v1", "", "m")


def test_get_stt_selects_provider(monkeypatch):
    from app.config import get_settings
    from app.voice import stt
    monkeypatch.setenv("STT_PROVIDER", "openai_compat")
    monkeypatch.setenv("STT_API_KEY", "k")
    get_settings.cache_clear()
    stt.get_stt.cache_clear()
    try:
        assert isinstance(stt.get_stt(), OpenAICompatSTT)
        monkeypatch.setenv("STT_PROVIDER", "bogus")
        get_settings.cache_clear()
        stt.get_stt.cache_clear()
        with pytest.raises(RuntimeError, match="unknown STT_PROVIDER"):
            stt.get_stt()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        stt.get_stt.cache_clear()


