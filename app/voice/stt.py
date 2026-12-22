"""Speech-to-text with faster-whisper (CTranslate2), tuned for short Hinglish order utterances."""
from __future__ import annotations

import io
import logging
import threading
import time
import wave
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import numpy as np

from app.config import get_settings

log = logging.getLogger(__name__)

# Biases decoding toward the shop's vocabulary in both scripts (Whisper's prompt conditioning).
VOCAB_PROMPT = ("Janki Ghee Bhandar. ghee, desi ghee, makhan, butter, paneer, malai paneer, bread, kilo, gram, packet, "
                "aadha kilo, dedh kilo, dhai kilo, kal, parson, haan, nahi. घी, मक्खन, पनीर, ब्रेड, किलो, आधा, डेढ़, ढाई.")


@dataclass
class Transcript:
    text: str
    language: str | None
    avg_logprob: float | None
    audio_ms: float
    compute_ms: float


class STTEngine(Protocol):
    supports_partials: bool

    def transcribe(self, audio: np.ndarray, partial: bool = False) -> Transcript: ...


class FasterWhisperSTT:
    supports_partials = True

    def __init__(self, model: str = "small", compute_type: str = "int8", device: str = "cpu",
                 language: str | None = None, cpu_threads: int = 4):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(model, device=device, compute_type=compute_type, cpu_threads=cpu_threads)
        self.language = language
        self._lock = threading.Lock()   # CTranslate2 models are not re-entrant per instance

    def transcribe(self, audio: np.ndarray, partial: bool = False) -> Transcript:
        t0 = time.perf_counter()
        with self._lock:
            segments, info = self.model.transcribe(
                audio, language=self.language, task="transcribe", initial_prompt=VOCAB_PROMPT,
                beam_size=1 if partial else 5, best_of=1, temperature=0.0, condition_on_previous_text=False,
                vad_filter=False, without_timestamps=True, no_speech_threshold=0.6)
            segs = list(segments)
        text = " ".join(s.text.strip() for s in segs).strip()
        lp = float(np.mean([s.avg_logprob for s in segs])) if segs else None
        return Transcript(text, info.language, lp, len(audio) / 16.0, (time.perf_counter() - t0) * 1000)


def pcm_to_wav(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    """float32 mono [-1, 1] to 16-bit PCM WAV bytes."""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


class OpenAICompatSTT:
    """Hosted Whisper through an OpenAI-compatible /audio/transcriptions endpoint.

    Used on small hosts (Render free has 512 MB; local whisper-base peaks near 550 MB with the app).
    Partials are skipped: one request per finished utterance keeps within free-tier rate limits.
    """
    supports_partials = False

    def __init__(self, base_url: str, api_key: str, model: str, language: str | None = None,
                 timeout_s: float = 20.0, client=None):
        if not api_key:
            raise RuntimeError("STT_PROVIDER=openai_compat needs STT_API_KEY")
        import httpx
        self.url = f"{base_url.rstrip('/')}/audio/transcriptions"
        self.model, self.language = model, language
        self.client = client or httpx.Client(timeout=timeout_s, headers={"Authorization": f"Bearer {api_key}"})

    def transcribe(self, audio: np.ndarray, partial: bool = False) -> Transcript:
        audio_ms = len(audio) / 16.0
        if partial:
            return Transcript("", None, None, audio_ms, 0.0)
        t0 = time.perf_counter()
        data = {"model": self.model, "prompt": VOCAB_PROMPT, "response_format": "verbose_json", "temperature": "0"}
        if self.language:
            data["language"] = self.language
        r = self.client.post(self.url, data=data, files={"file": ("utterance.wav", pcm_to_wav(audio), "audio/wav")})
        if r.status_code >= 400:
            log.warning("stt_http_error", extra={"status": r.status_code})
            r.raise_for_status()
        body = r.json()
        segs = body.get("segments") or []
        lps = [s["avg_logprob"] for s in segs if isinstance(s, dict) and "avg_logprob" in s]
        return Transcript((body.get("text") or "").strip(), body.get("language"),
                          float(np.mean(lps)) if lps else None, audio_ms, (time.perf_counter() - t0) * 1000)


@lru_cache
def get_stt() -> STTEngine:
    s = get_settings()
    if s.stt_provider == "openai_compat":
        return OpenAICompatSTT(s.stt_base_url, s.stt_api_key, s.stt_model, timeout_s=s.stt_timeout_s)
    if s.stt_provider != "local":
        raise RuntimeError(f"unknown STT_PROVIDER {s.stt_provider!r} (use local or openai_compat)")
    return FasterWhisperSTT(s.whisper_model, s.whisper_compute_type)
