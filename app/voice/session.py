"""Streaming voice session: frames in -> VAD -> partial/final transcripts out, with latency metrics.

Transport-agnostic so the same code runs behind the WebSocket and inside the offline eval harness.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from app.voice.audio import SAMPLE_RATE
from app.voice.stt import STTEngine
from app.voice.vad import Segmenter


@dataclass
class VoiceEvent:
    type: str                      # speech_start | partial | final | dropped
    text: str = ""
    language: str | None = None
    metrics: dict = field(default_factory=dict)

    def as_json(self) -> dict:
        return {"type": self.type, "text": self.text, "language": self.language, "metrics": self.metrics}


@dataclass
class VoiceSession:
    stt: STTEngine
    segmenter: Segmenter
    partial_every_ms: float = 700
    min_partial_ms: float = 600
    clock: callable = time.perf_counter
    _last_partial_len: int = 0
    _speech_started_at: float | None = None
    _first_partial_sent: bool = False

    def feed(self, audio: np.ndarray) -> list[VoiceEvent]:
        """Push audio (float32, 16 kHz). Returns events produced by this chunk."""
        out: list[VoiceEvent] = []
        for ev in self.segmenter.push(audio):
            if ev.kind == "speech_start":
                self._speech_started_at = self.clock()
                self._last_partial_len, self._first_partial_sent = 0, False
                out.append(VoiceEvent("speech_start"))
            elif ev.kind == "speech_end":
                end_at = self.clock()
                if ev.audio is None:
                    out.append(VoiceEvent("dropped"))
                    continue
                tr = self.stt.transcribe(ev.audio, partial=False)
                out.append(VoiceEvent("final", tr.text, tr.language, {
                    "audio_ms": round(tr.audio_ms), "stt_ms": round(tr.compute_ms),
                    "final_latency_ms": round((self.clock() - end_at) * 1000),
                    "rtf": round(tr.compute_ms / max(tr.audio_ms, 1), 3), "avg_logprob": tr.avg_logprob}))
        if self.segmenter.in_speech and getattr(self.stt, "supports_partials", True):
            utt = self.segmenter.current_utterance()
            grown = (len(utt) - self._last_partial_len) * 1000 / SAMPLE_RATE
            if len(utt) * 1000 / SAMPLE_RATE >= self.min_partial_ms and grown >= self.partial_every_ms:
                self._last_partial_len = len(utt)
                tr = self.stt.transcribe(utt, partial=True)
                m = {"stt_ms": round(tr.compute_ms)}
                if not self._first_partial_sent and self._speech_started_at is not None:
                    m["first_partial_ms"] = round((self.clock() - self._speech_started_at) * 1000)
                    self._first_partial_sent = True
                out.append(VoiceEvent("partial", tr.text, tr.language, m))
        return out
