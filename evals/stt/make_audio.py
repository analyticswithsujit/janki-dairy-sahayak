"""Build the eval audio set.

1. Synthetic: every utterance in dataset.jsonl is rendered with 2 Indian neural voices (edge-tts) and
   mixed with shop-like noise at 20 dB and 10 dB SNR. Synthetic speech is *optimistic*; treat it as a
   regression set, not as a claim about real customers.
2. Real (recommended): record yourself and family reading dataset.jsonl into
   evals/stt/audio/real/<id>_<speaker>.wav (16 kHz mono). run_eval.py picks them up automatically.

Usage: python -m evals.stt.make_audio   (needs: pip install -e ".[voice]" and ffmpeg)
"""
from __future__ import annotations

import asyncio
import json
import os
import ssl
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).parent
OUT = HERE / "audio" / "synthetic"
VOICES = {"hi": ["hi-IN-SwaraNeural", "hi-IN-MadhurNeural"], "hinglish": ["hi-IN-SwaraNeural", "hi-IN-MadhurNeural"],
          "en": ["en-IN-NeerjaNeural", "en-IN-PrabhatNeural"]}
SNRS = [None, 20, 10]


def shop_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    """Pink-ish background noise with a little 50 Hz fan hum: a stand-in for a shop counter."""
    white = rng.standard_normal(n)
    pink = np.cumsum(white) * 0.02
    pink -= np.convolve(pink, np.ones(400) / 400, mode="same")
    hum = 0.3 * np.sin(2 * np.pi * 50 * np.arange(n) / 16000)
    x = pink + hum + 0.3 * white
    return (x / (np.abs(x).max() + 1e-9)).astype(np.float32)


def mix(clean: np.ndarray, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    noise = shop_noise(len(clean), rng)
    p_s, p_n = np.mean(clean ** 2), np.mean(noise ** 2)
    noise *= np.sqrt(p_s / (p_n * 10 ** (snr_db / 10)))
    return np.clip(clean + noise, -1, 1).astype(np.float32)


def _respect_ssl_cert_file() -> None:
    """edge-tts pins certifi's CA bundle; honour SSL_CERT_FILE (corporate / proxy CAs) when it is set."""
    cafile = os.environ.get("SSL_CERT_FILE")
    if cafile:
        import edge_tts.communicate as c
        c.SSL_CTX = ssl.create_default_context(cafile=cafile)


async def tts_to_wav(text: str, voice: str, wav: Path) -> None:
    import edge_tts
    mp3 = wav.with_suffix(".mp3")
    await edge_tts.Communicate(text, voice).save(str(mp3))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(mp3), "-ar", "16000", "-ac", "1", str(wav)],
                   check=True)
    mp3.unlink()


async def main() -> None:
    _respect_ssl_cert_file()
    OUT.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    rows = [json.loads(line) for line in (HERE / "dataset.jsonl").read_text(encoding="utf-8").splitlines()]
    for r in rows:
        for v in VOICES[r["lang"]]:
            clean_path = OUT / f"{r['id']}_{v}_clean.wav"
            if not clean_path.exists():
                await tts_to_wav(r["ref"], v, clean_path)
            clean, _ = sf.read(clean_path, dtype="float32")
            for snr in SNRS[1:]:
                sf.write(OUT / f"{r['id']}_{v}_snr{snr}.wav", mix(clean, snr, rng), 16000)
    print(f"wrote audio for {len(rows)} utterances to {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
