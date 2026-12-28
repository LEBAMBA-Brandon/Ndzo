"""Conversion du son de la carte USB vers le format attendu par le serveur :
PCM 16 bits, mono, 16 kHz. Fonctions pures, testées sans carte son."""

import math
from typing import Literal

import numpy as np
import numpy.typing as npt

TARGET_RATE = 16000
CHUNK_BYTES = 3200  # 100 ms à 16 kHz 16 bits

Channel = Literal["left", "right", "mix"]


def pick_channel(block: npt.NDArray[np.int16], channel: Channel) -> npt.NDArray[np.float32]:
    """Garde le canal voulu. Sur une carte stéréo, la console peut envoyer le
    micro de l'orateur à gauche seulement : on ne garde alors que la gauche."""
    data = block.astype(np.float32)
    if data.ndim == 1 or data.shape[1] == 1:
        return data.reshape(-1)
    if channel == "left":
        return data[:, 0]
    if channel == "right":
        return data[:, 1]
    return data.mean(axis=1)


def resample(samples: npt.NDArray[np.float32], rate: int) -> npt.NDArray[np.float32]:
    """Ramène à 16 kHz. 48 kHz -> 16 kHz : moyenne de 3 échantillons (filtre
    simple contre le repliement, suffisant pour la voix). Autres fréquences
    (44,1 kHz) : interpolation linéaire."""
    if rate == TARGET_RATE or samples.size == 0:
        return samples
    if rate % TARGET_RATE == 0:
        factor = rate // TARGET_RATE
        usable = samples.size - samples.size % factor
        return samples[:usable].reshape(-1, factor).mean(axis=1)
    count = int(round(samples.size * TARGET_RATE / rate))
    positions = np.linspace(0, samples.size - 1, count)
    return np.interp(positions, np.arange(samples.size), samples).astype(np.float32)


def to_pcm16(samples: npt.NDArray[np.float32], gain: float = 1.0) -> bytes:
    scaled = np.clip(samples * gain, -32768, 32767)
    return scaled.astype("<i2").tobytes()


def convert(block: npt.NDArray[np.int16], rate: int, channel: Channel, gain: float = 1.0) -> bytes:
    return to_pcm16(resample(pick_channel(block, channel), rate), gain)


def level_dbfs(pcm: bytes) -> float:
    """Niveau moyen en dBFS (0 = maximum, -90 = silence)."""
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    if samples.size == 0:
        return -90.0
    rms = math.sqrt(float(np.mean(samples * samples)))
    return max(-90.0, 20 * math.log10(rms / 32768)) if rms > 0 else -90.0


def meter(db: float, width: int = 20) -> str:
    """Barre de niveau lisible dans un terminal : ▮▮▮▮▯▯…"""
    filled = int(round((min(0.0, max(-60.0, db)) + 60) / 60 * width))
    return "▮" * filled + "▯" * (width - filled)


def level_advice(db: float, peak_db: float) -> str | None:
    if peak_db > -1.0:
        return "SATURATION : baisse la sortie de la console"
    if db < -50.0:
        return "pas de son : vérifie la sortie de la console et le câble"
    return None


def peak_dbfs(pcm: bytes) -> float:
    samples = np.frombuffer(pcm, dtype="<i2")
    if samples.size == 0:
        return -90.0
    peak = int(np.max(np.abs(samples.astype(np.int32))))
    return max(-90.0, 20 * math.log10(peak / 32768)) if peak > 0 else -90.0


class Chunker:
    """Regroupe le flux en paquets de 100 ms, la taille attendue par le serveur."""

    def __init__(self, size: int = CHUNK_BYTES) -> None:
        self.size = size
        self._buffer = bytearray()

    def push(self, pcm: bytes) -> list[bytes]:
        self._buffer.extend(pcm)
        chunks: list[bytes] = []
        while len(self._buffer) >= self.size:
            chunks.append(bytes(self._buffer[: self.size]))
            del self._buffer[: self.size]
        return chunks
