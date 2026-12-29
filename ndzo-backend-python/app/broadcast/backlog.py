"""Phrases en attente de calcul, avec rattrapage du retard.

Whisper met presque le même temps pour 3 s ou 12 s de son : il complète
toujours l'audio à 30 s. Quand l'orateur va plus vite que le serveur, on
transcrit donc ensemble les phrases en attente, ce qui résorbe le retard sans
rien perdre.
"""

import asyncio
import time
from collections import deque
from dataclasses import dataclass

from app.pipeline.vad import BYTES_PER_SAMPLE, SAMPLE_RATE

MERGE_MAX_SECONDS = 12  # au-delà, le sous-titre serait trop long à lire
MERGE_MAX_BYTES = MERGE_MAX_SECONDS * SAMPLE_RATE * BYTES_PER_SAMPLE


PREVIEW_STEP_BYTES = SAMPLE_RATE * BYTES_PER_SAMPLE // 2  # 0,5 s de son nouveau


@dataclass(frozen=True)
class Job:
    audio: bytes
    arrived: float  # heure d'arrivée de la plus ancienne phrase
    final: bool  # False : aperçu d'une phrase en cours


class Backlog:
    def __init__(self, max_pending: int) -> None:
        self.max_pending = max_pending
        self._items: deque[tuple[bytes, float]] = deque()  # (audio, heure d'arrivée)
        self._preview: bytes | None = None
        self._previewed = 0  # taille du dernier aperçu calculé
        self._closed = False
        self._changed = asyncio.Event()

    def put(self, segment: bytes) -> bool:
        """Ajoute une phrase. Rend True si la plus ancienne a été abandonnée :
        mieux vaut perdre une phrase qu'avoir une minute de décalage."""
        dropped = len(self._items) >= self.max_pending
        if dropped:
            self._items.popleft()
        self._items.append((segment, time.monotonic()))
        self._preview = None  # la phrase est finie, son aperçu ne sert plus
        self._previewed = 0
        self._changed.set()
        return dropped

    def offer_preview(self, audio: bytes | None) -> None:
        """Propose la phrase en cours. Seule la version la plus récente compte,
        et elle passe toujours après les phrases terminées."""
        if audio is not None and len(audio) < self._previewed + PREVIEW_STEP_BYTES:
            return
        self._preview = audio
        if audio is not None:
            self._changed.set()

    def close(self) -> None:
        """Plus rien n'arrivera : take() rend les phrases restantes puis None."""
        self._closed = True
        self._changed.set()

    async def take(self) -> Job | None:
        """Prochain calcul : les phrases terminées d'abord (regroupées si on est
        en retard), sinon l'aperçu de la phrase en cours."""
        while not self._items:
            if self._closed:
                return None
            if self._preview is not None:
                audio, self._preview = self._preview, None
                self._previewed = len(audio)
                return Job(audio, time.monotonic(), final=False)
            self._changed.clear()
            await self._changed.wait()
        segment, arrived = self._items.popleft()
        merged = bytearray(segment)
        while self._items and len(merged) + len(self._items[0][0]) <= MERGE_MAX_BYTES:
            merged += self._items.popleft()[0]
        return Job(bytes(merged), arrived, final=True)
