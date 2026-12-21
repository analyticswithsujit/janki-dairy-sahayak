"""Voice notes: fetch the media bytes and decode them to 16 kHz mono float32 for Whisper."""
from __future__ import annotations

import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from typing import Protocol

import httpx
import numpy as np


class MediaSource(Protocol):
    def fetch(self, media_id: str) -> bytes: ...


@dataclass
class CloudMedia:
    """WhatsApp Cloud API: GET /{media-id} gives a short-lived URL, which needs the same bearer token."""
    token: str
    api_version: str = "v26.0"
    timeout_s: float = 20.0

    def fetch(self, media_id: str) -> bytes:
        h = {"Authorization": f"Bearer {self.token}"}
        meta = httpx.get(f"https://graph.facebook.com/{self.api_version}/{media_id}", headers=h, timeout=self.timeout_s)
        meta.raise_for_status()
        r = httpx.get(meta.json()["url"], headers=h, timeout=self.timeout_s)
        r.raise_for_status()
        return r.content


@dataclass
class SimMedia:
    """In-memory media store used by the local WhatsApp simulator and tests."""
    store: dict[str, bytes] = field(default_factory=dict)

    def put(self, data: bytes) -> str:
        mid = f"sim-{uuid.uuid4().hex[:12]}"
        self.store[mid] = data
        return mid

    def fetch(self, media_id: str) -> bytes:
        return self.store[media_id]


MAX_SECONDS = 60


def decode_to_pcm16k(data: bytes) -> np.ndarray:
    """Any container ffmpeg understands (WhatsApp sends OGG/Opus) -> float32 mono 16 kHz, max 60 s."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required for voice notes")
    out = subprocess.run(  # noqa: S603 - fixed argv, input via stdin
        [ffmpeg, "-loglevel", "error", "-i", "pipe:0", "-t", str(MAX_SECONDS), "-f", "s16le", "-ac", "1",
         "-ar", "16000", "pipe:1"], input=data, capture_output=True, check=True, timeout=30)
    return np.frombuffer(out.stdout, dtype="<i2").astype(np.float32) / 32768.0
