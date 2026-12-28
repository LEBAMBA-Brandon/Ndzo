"""Fabrique de faux audio PCM 16 kHz 16 bits pour les tests."""

import array
import math
import random


def tone(seconds: float, amplitude: int = 8000, freq: float = 440.0) -> bytes:
    """Fausse parole : un son modulé 4 fois par seconde, comme des syllabes.
    Un son parfaitement constant serait pris, à raison, pour un bruit de fond."""
    n = int(16000 * seconds)
    return array.array(
        "h",
        (
            int(
                amplitude
                * abs(math.sin(4 * math.pi * i / 16000))
                * math.sin(2 * math.pi * freq * i / 16000)
            )
            for i in range(n)
        ),
    ).tobytes()


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(16000 * seconds)


def chunks(pcm: bytes, size: int = 16000) -> list[bytes]:
    return [pcm[i : i + size] for i in range(0, len(pcm), size)]


def noise(seconds: float, rms: int, seed: int = 1) -> bytes:
    """Bruit de salle constant (ventilation, public)."""
    rng = random.Random(seed)  # noqa: S311 : pas un usage de sécurité
    return array.array("h", (int(rng.gauss(0, rms)) for _ in range(int(16000 * seconds)))).tobytes()


def mix(a: bytes, b: bytes) -> bytes:
    left, right = array.array("h", a), array.array("h", b)
    return array.array("h", (x + y for x, y in zip(left, right, strict=True))).tobytes()
