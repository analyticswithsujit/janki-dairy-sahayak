"""Speech-to-text with faster-whisper (CTranslate2), tuned for short Hinglish order utterances."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import numpy as np

from app.config import get_settings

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
    def transcribe(self, audio: np.ndarray, partial: bool = False) -> Transcript: ...


class FasterWhisperSTT:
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


@lru_cache
def get_stt() -> STTEngine:
    s = get_settings()
    return FasterWhisperSTT(s.whisper_model, s.whisper_compute_type)
