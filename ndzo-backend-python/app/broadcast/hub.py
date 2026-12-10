"""Diffusion des sous-titres : une source, des centaines d'auditeurs.

Chaque phrase est transcrite et traduite UNE fois, puis le même message JSON
(sérialisé une seule fois) est déposé dans la file de chaque auditeur. Un
auditeur trop lent (réseau saturé) est déconnecté au lieu de ralentir les
autres : sa page se reconnecte et récupère l'historique.
"""

import asyncio
import json
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from app.schemas.messages import PROTOCOL_VERSION

# Sentinelle : « ferme cette connexion ».
CLOSE = None


@dataclass(eq=False)
class Listener:
    queue: asyncio.Queue[str | None]


@dataclass
class Room:
    name: str
    src_lang: str
    dst_lang: str
    history_size: int
    queue_size: int
    listeners: set[Listener] = field(default_factory=set)
    history: OrderedDict[int, str] = field(default_factory=OrderedDict)
    source_generation: int = 0
    source_connected: bool = False
    last_caption_at: float | None = None
    last_latency_ms: int | None = None
    dropped_listeners: int = 0
    _next_id: int = 0

    # --- Auditeurs ---------------------------------------------------------

    def subscribe(self) -> Listener:
        listener = Listener(asyncio.Queue(maxsize=self.queue_size))
        # Le nouveau venu reçoit d'abord l'état, puis les dernières phrases.
        listener.queue.put_nowait(self._hello())
        for message in list(self.history.values())[-(self.queue_size - 2) :]:
            listener.queue.put_nowait(message)
        self.listeners.add(listener)
        return listener

    def unsubscribe(self, listener: Listener) -> None:
        self.listeners.discard(listener)

    def _publish(self, message: str) -> None:
        for listener in list(self.listeners):
            try:
                listener.queue.put_nowait(message)
            except asyncio.QueueFull:
                self._drop(listener)

    def _drop(self, listener: Listener) -> None:
        self.listeners.discard(listener)
        self.dropped_listeners += 1
        while not listener.queue.empty():
            listener.queue.get_nowait()
        listener.queue.put_nowait(CLOSE)

    # --- Source --------------------------------------------------------------

    def attach_source(self) -> int:
        """Une seule source à la fois : la plus récente remplace l'ancienne
        (cas typique : le PC de capture se reconnecte après une coupure)."""
        self.source_generation += 1
        self.source_connected = True
        self._publish(self._status())
        return self.source_generation

    def is_current_source(self, generation: int) -> bool:
        return generation == self.source_generation

    def detach_source(self, generation: int) -> None:
        if self.is_current_source(generation):
            self.source_connected = False
            self._publish(self._status())

    def new_caption_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def publish_caption(
        self,
        caption_id: int,
        src_text: str,
        dst_text: str | None,
        latency_ms: int | None = None,
    ) -> str:
        """Publie une phrase. Elle part deux fois : d'abord l'anglais seul
        (dst_text=None) dès la transcription, puis complétée par le français.
        Les pages remplacent la phrase qui porte le même id."""
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "caption",
            "id": caption_id,
            "src": src_text,
            "dst": dst_text,
            "final": dst_text is not None,
        }
        if latency_ms is not None:
            payload["latency_ms"] = latency_ms
            self.last_latency_ms = latency_ms
        message = json.dumps(payload, ensure_ascii=False)
        self.history[caption_id] = message
        self.history.move_to_end(caption_id)
        while len(self.history) > self.history_size:
            self.history.popitem(last=False)
        self.last_caption_at = time.monotonic()
        self._publish(message)
        return message

    # --- État ----------------------------------------------------------------

    def _hello(self) -> str:
        return json.dumps(
            {
                "v": PROTOCOL_VERSION,
                "type": "hello",
                "room": self.name,
                "src_lang": self.src_lang,
                "dst_lang": self.dst_lang,
                "live": self.source_connected,
            }
        )

    def _status(self) -> str:
        return json.dumps({"v": PROTOCOL_VERSION, "type": "status", "live": self.source_connected})

    def stats(self) -> dict[str, Any]:
        age = None
        if self.last_caption_at is not None:
            age = round(time.monotonic() - self.last_caption_at, 1)
        return {
            "room": self.name,
            "live": self.source_connected,
            "listeners": len(self.listeners),
            "dropped_listeners": self.dropped_listeners,
            "captions": self._next_id,
            "last_caption_age_s": age,
            "last_latency_ms": self.last_latency_ms,
        }


class Hub:
    def __init__(
        self,
        names: set[str],
        src_lang: str,
        dst_lang: str,
        history_size: int,
        queue_size: int,
        max_listeners: int,
    ) -> None:
        self.max_listeners = max_listeners
        self.rooms = {
            name: Room(name, src_lang, dst_lang, history_size, queue_size) for name in names
        }

    def get(self, name: str) -> Room | None:
        return self.rooms.get(name)

    def total_listeners(self) -> int:
        return sum(len(room.listeners) for room in self.rooms.values())

    def has_capacity(self) -> bool:
        return self.total_listeners() < self.max_listeners
