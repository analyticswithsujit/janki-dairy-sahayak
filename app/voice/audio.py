"""PCM helpers. The browser sends 16 kHz mono little-endian int16 frames."""
import numpy as np

SAMPLE_RATE = 16_000


def pcm16_to_float(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype="<i2").astype(np.float32) / 32768.0


def float_to_pcm16(x: np.ndarray) -> bytes:
    return (np.clip(x, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def ms(samples: int) -> float:
    return samples * 1000.0 / SAMPLE_RATE
