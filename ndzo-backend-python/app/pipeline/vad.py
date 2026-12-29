"""Découpe le flux audio continu en phrases, à partir des silences.

Whisper a besoin de phrases entières : transcrire des morceaux de 0,5 s
donne des mots coupés et un texte incohérent. Le Segmenter accumule l'audio
PCM 16 kHz 16 bits mono et rend un segment quand l'orateur fait une pause,
ou quand le segment devient trop long.

Le seuil qui sépare la parole du silence suit le bruit de la salle : avec un
seuil fixe, une ventilation ou un public bruyant masquerait toutes les pauses.
"""

import array
import math
from collections import deque

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2

PREVIEW_MIN_MS = 800  # parole minimale avant un premier aperçu
PREVIEW_MAX_PAUSE_MS = 200  # au-delà, la phrase se termine : on attend sa fin
NOISE_WINDOW_MS = 10_000  # durée observée pour estimer le bruit de fond
NOISE_WARMUP_MS = 3_000  # avant, trop peu de recul : seuil fixe
NOISE_PERCENTILE = 0.1  # même un orateur rapide laisse 10 % de creux
SPEECH_TO_NOISE = 2.0  # la parole doit dépasser le bruit de fond de 6 dB
PREROLL_MS = 200  # son gardé avant la phrase : une attaque douce est sous le seuil
CUT_SEARCH_MS = 2_000  # coupe forcée : on cherche un creux dans les 2 dernières s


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
        self.cut_frames = min(CUT_SEARCH_MS // frame_ms, self.max_frames // 2)
        self._levels: deque[int] = deque(maxlen=NOISE_WINDOW_MS // frame_ms)
        self._segment_levels: list[int] = []  # un niveau par trame du segment
        # Dernières trames calmes, avec leur niveau.
        self._preroll: deque[tuple[bytes, int]] = deque(maxlen=PREROLL_MS // frame_ms)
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

    def current(self) -> bytes | None:
        """Phrase en cours, pour l'aperçu en direct. None s'il est trop tôt ou
        si l'orateur vient de s'arrêter."""
        if self._speech_frames * self.frame_ms < PREVIEW_MIN_MS:
            return None
        if self._trailing_silence * self.frame_ms > PREVIEW_MAX_PAUSE_MS:
            return None
        return bytes(self._segment)

    def flush(self) -> bytes | None:
        """Rend la phrase en cours, à appeler quand le flux s'arrête."""
        self._segment.extend(self._pending)
        self._pending.clear()
        return self._emit()

    def _threshold(self) -> float:
        """Seuil de parole : jamais sous energy_threshold, plus haut si la
        salle est bruyante."""
        if len(self._levels) * self.frame_ms < NOISE_WARMUP_MS:
            return self.energy_threshold
        ordered = sorted(self._levels)
        floor = ordered[int(len(ordered) * NOISE_PERCENTILE)]
        return max(self.energy_threshold, floor * SPEECH_TO_NOISE)

    def _push_frame(self, frame: bytes) -> bytes | None:
        level = frame_rms(frame)
        # Un silence numérique (canal coupé) ne dit rien du bruit de la salle.
        if level > 0:
            self._levels.append(level)
        is_speech = level > 0 and level >= self._threshold()
        if is_speech:
            self._speech_frames += 1
            self._trailing_silence = 0
        elif self._segment:
            self._trailing_silence += 1
        if is_speech and not self._segment:
            for quiet, quiet_level in self._preroll:
                self._segment.extend(quiet)
                self._segment_levels.append(quiet_level)
            self._preroll.clear()
        if is_speech or self._segment:
            self._segment.extend(frame)
            self._segment_levels.append(level)
        else:
            # Silence avant toute parole : inutile de l'envoyer à Whisper, on
            # n'en garde que la toute fin.
            self._preroll.append((frame, level))

        if self._trailing_silence >= self.silence_frames:
            return self._emit()
        if len(self._segment_levels) >= self.max_frames:
            return self._cut_at_quietest()
        return None

    def _cut_at_quietest(self) -> bytes | None:
        """Coupe forcée d'un orateur qui enchaîne : au moment le plus calme des
        dernières secondes, donc entre deux mots. Le reste ouvre la phrase
        suivante, rien n'est perdu."""
        tail = self._segment_levels[-self.cut_frames :]
        # À niveau égal, le creux le plus tardif garde le segment le plus long.
        offset = min(range(len(tail)), key=lambda i: (tail[i], -i))
        cut = len(self._segment_levels) - len(tail) + offset + 1
        rest = bytes(self._segment[cut * self.frame_bytes :])
        rest_levels = self._segment_levels[cut:]
        del self._segment[cut * self.frame_bytes :]
        segment = self._emit()
        self._segment.extend(rest)
        self._segment_levels = rest_levels
        self._speech_frames = sum(1 for v in rest_levels if v >= self._threshold())
        return segment

    def _emit(self) -> bytes | None:
        segment = bytes(self._segment)
        enough_speech = self._speech_frames >= self.min_speech_frames
        self._segment.clear()
        self._segment_levels = []
        self._speech_frames = 0
        self._trailing_silence = 0
        return segment if enough_speech and segment else None
