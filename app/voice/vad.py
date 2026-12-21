"""Voice activity detection: Silero VAD (ONNX, no torch) plus an utterance segmenter.

The segmenter turns a stream of 32 ms frames into speech_start / speech_end events with hysteresis
(start at p >= 0.5, end after `hangover_ms` of p < 0.35) and keeps a short pre-roll so the first
syllable is not clipped.
"""
from __future__ import annotations

import importlib.util
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from app.voice.audio import SAMPLE_RATE, ms

FRAME = 512  # samples per Silero frame at 16 kHz (32 ms)


class SpeechProb(Protocol):
    def __call__(self, frame: np.ndarray) -> float: ...
    def reset(self) -> None: ...


def _bundled_model() -> str:
    """Path of the ONNX model inside the silero-vad wheel, found without importing the package
    (its __init__ imports torch, which we deliberately do not depend on)."""
    spec = importlib.util.find_spec("silero_vad")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("pip install silero-vad --no-deps  (only the bundled ONNX model is used)")
    return str(Path(next(iter(spec.submodule_search_locations))) / "data" / "silero_vad.onnx")


class SileroVAD:
    """Minimal ONNX runtime wrapper for Silero VAD v5+ (the model ships inside the `silero-vad` wheel)."""

    CONTEXT = 64

    def __init__(self, model_path: str | None = None):
        import onnxruntime as ort
        path = model_path or _bundled_model()
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        self.sess = ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, self.CONTEXT), dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.context, frame.reshape(1, -1).astype(np.float32)], axis=1)
        out, self.state = self.sess.run(None, {"input": x, "state": self.state,
                                               "sr": np.array(SAMPLE_RATE, dtype=np.int64)})
        self.context = x[:, -self.CONTEXT:]
        return float(out[0][0])


class EnergyVAD:
    """Fallback / test double: RMS energy threshold. Not for production."""

    def __init__(self, threshold: float = 0.02):
        self.threshold = threshold

    def reset(self) -> None:
        pass

    def __call__(self, frame: np.ndarray) -> float:
        return 1.0 if float(np.sqrt(np.mean(frame ** 2))) > self.threshold else 0.0


@dataclass
class VADEvent:
    kind: str                 # "speech_start" | "speech_end"
    at_sample: int
    audio: np.ndarray | None = None   # the full utterance on speech_end


@dataclass
class Segmenter:
    vad: SpeechProb
    start_threshold: float = 0.5
    end_threshold: float = 0.35
    hangover_ms: float = 400
    min_speech_ms: float = 250
    preroll_ms: float = 200
    max_utterance_ms: float = 15_000
    _buf: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))
    _pre: deque = field(default_factory=deque)
    _utt: list = field(default_factory=list)
    _in_speech: bool = False
    _silence: int = 0
    _speech: int = 0
    _pos: int = 0

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def current_utterance(self) -> np.ndarray:
        return np.concatenate(self._utt) if self._utt else np.zeros(0, np.float32)

    def push(self, audio: np.ndarray) -> list[VADEvent]:
        self._buf = np.concatenate([self._buf, audio])
        events: list[VADEvent] = []
        while len(self._buf) >= FRAME:
            frame, self._buf = self._buf[:FRAME], self._buf[FRAME:]
            self._pos += FRAME
            p = self.vad(frame)
            if not self._in_speech:
                self._pre.append(frame)
                while len(self._pre) * FRAME > self.preroll_ms * SAMPLE_RATE / 1000:
                    self._pre.popleft()
                if p >= self.start_threshold:
                    self._in_speech, self._silence, self._speech = True, 0, 0
                    self._utt = list(self._pre)
                    self._pre.clear()
                    events.append(VADEvent("speech_start", self._pos))
                continue
            self._utt.append(frame)
            if p < self.end_threshold:
                self._silence += FRAME
            else:
                self._silence, self._speech = 0, self._speech + FRAME
            too_long = ms(sum(len(f) for f in self._utt)) >= self.max_utterance_ms
            if ms(self._silence) >= self.hangover_ms or too_long:
                audio_out = self.current_utterance()
                self._in_speech, self._utt = False, []
                self.vad.reset()
                if ms(self._speech) >= self.min_speech_ms or too_long:
                    events.append(VADEvent("speech_end", self._pos, audio_out))
                else:
                    events.append(VADEvent("speech_end", self._pos, None))  # a cough: dropped
        return events
