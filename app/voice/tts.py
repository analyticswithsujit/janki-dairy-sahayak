"""Text-to-speech with edge-tts (free Microsoft neural voices). Streams MP3 chunks."""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

VOICES = {"hi": "hi-IN-SwaraNeural", "hinglish": "hi-IN-SwaraNeural", "en": "en-IN-NeerjaNeural"}


class TTSEngine(Protocol):
    def stream(self, text: str, language: str = "hinglish") -> AsyncIterator[bytes]: ...


class EdgeTTS:
    def __init__(self, voice: str | None = None, rate: str = "+0%"):
        self.voice, self.rate = voice, rate

    async def stream(self, text: str, language: str = "hinglish") -> AsyncIterator[bytes]:
        import edge_tts
        comm = edge_tts.Communicate(text, self.voice or VOICES.get(language, VOICES["hi"]), rate=self.rate)
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                yield chunk["data"]


class SilentTTS:
    """For tests and offline demos: yields nothing; the client shows the text reply."""

    async def stream(self, text: str, language: str = "hinglish") -> AsyncIterator[bytes]:
        if False:
            yield b""
