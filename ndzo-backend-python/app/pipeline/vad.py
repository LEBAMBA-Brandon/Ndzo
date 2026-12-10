"""Découpe le flux audio continu en phrases, à partir des silences.

Whisper a besoin de phrases entières : transcrire des morceaux de 0,5 s
donne des mots coupés et un texte incohérent. Le Segmenter accumule l'audio
PCM 16 kHz 16 bits mono et rend un segment quand l'orateur fait une pause,
ou quand le segment devient trop long.
"""

import array
import math

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2


def frame_rms(frame: bytes) -> int:
    samples = array.array("h", frame[: len(frame) // 2 * 2])
    if not samples:
        return 0
    return int(math.sqrt(sum(s * s for s in samples) / len(samples)))


class Segmenter:
    def __init__(
        self,
        frame_ms: int,
        energy_threshold: int,
        silence_ms: int,
        min_speech_ms: int,
        max_segment_seconds: float,
    ) -> None:
        self.frame_bytes = SAMPLE_RATE * BYTES_PER_SAMPLE * frame_ms // 1000
        self.frame_ms = frame_ms
        self.energy_threshold = energy_threshold
        self.silence_frames = max(1, silence_ms // frame_ms)
        self.min_speech_frames = max(1, min_speech_ms // frame_ms)
        self.max_frames = max(1, int(max_segment_seconds * 1000) // frame_ms)
        self._pending = bytearray()  # octets pas encore regroupés en trame
        self._segment = bytearray()  # trames de la phrase en cours
        self._speech_frames = 0
        self._trailing_silence = 0

    def feed(self, pcm: bytes) -> list[bytes]:
        """Ajoute de l'audio et rend les phrases terminées (souvent aucune)."""
        self._pending.extend(pcm)
        segments: list[bytes] = []
        while len(self._pending) >= self.frame_bytes:
            frame = bytes(self._pending[: self.frame_bytes])
            del self._pending[: self.frame_bytes]
            segment = self._push_frame(frame)
            if segment is not None:
                segments.append(segment)
        return segments

    def flush(self) -> bytes | None:
        """Rend la phrase en cours, à appeler quand le flux s'arrête."""
        self._segment.extend(self._pending)
        self._pending.clear()
        return self._emit()

    def _push_frame(self, frame: bytes) -> bytes | None:
        is_speech = frame_rms(frame) >= self.energy_threshold
        if is_speech:
            self._speech_frames += 1
            self._trailing_silence = 0
            self._segment.extend(frame)
        elif self._segment:
            self._trailing_silence += 1
            self._segment.extend(frame)
        # Silence avant toute parole : on jette, inutile de l'envoyer à Whisper.

        frames = len(self._segment) // self.frame_bytes
        if self._trailing_silence >= self.silence_frames or frames >= self.max_frames:
            return self._emit()
        return None

    def _emit(self) -> bytes | None:
        segment = bytes(self._segment)
        enough_speech = self._speech_frames >= self.min_speech_frames
        self._segment.clear()
        self._speech_frames = 0
        self._trailing_silence = 0
        return segment if enough_speech and segment else None
