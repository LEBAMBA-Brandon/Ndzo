"""Fabrique de faux audio PCM 16 kHz 16 bits pour les tests."""

import array
import math


def tone(seconds: float, amplitude: int = 8000, freq: float = 440.0) -> bytes:
    n = int(16000 * seconds)
    return array.array(
        "h", (int(amplitude * math.sin(2 * math.pi * freq * i / 16000)) for i in range(n))
    ).tobytes()


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(16000 * seconds)


def chunks(pcm: bytes, size: int = 16000) -> list[bytes]:
    return [pcm[i : i + size] for i in range(0, len(pcm), size)]
