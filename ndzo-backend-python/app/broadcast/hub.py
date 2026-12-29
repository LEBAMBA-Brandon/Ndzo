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
    regie: bool = False  # la console de régie n'est pas comptée dans le public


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
    # Contrôles de la régie.
    paused: bool = False  # musique, pause, passage privé : rien n'est publié
    banner: dict[str, str] | None = None  # message affiché sur tous les écrans
    errors: dict[str, int] = field(default_factory=dict)
    _deleted: set[int] = field(default_factory=set)
    _next_id: int = 0

    # --- Auditeurs ---------------------------------------------------------

    def subscribe(self, regie: bool = False) -> Listener:
        listener = Listener(asyncio.Queue(maxsize=self.queue_size), regie=regie)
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
        final: bool | None = None,
    ) -> str | None:
        """Publie une phrase. Elle part deux fois : d'abord l'anglais seul
        (dst_text=None) dès la transcription, puis complétée par le français.
        Les pages remplacent la phrase qui porte le même id. Rend None si la
        régie a supprimé la phrase entre-temps."""
        if caption_id in self._deleted:
            return None
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "caption",
            "id": caption_id,
            "src": src_text,
            "dst": dst_text,
            # final=True sans traduction : elle a échoué, l'anglais reste seul.
            "final": dst_text is not None if final is None else final,
            # Heure serveur (ms) : sert au test de charge à mesurer la diffusion.
            "ts": int(time.time() * 1000),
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

    # --- Régie ---------------------------------------------------------------

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self._publish(self._status())

    def set_banner(self, fr: str, en: str) -> None:
        """Message sur tous les écrans (ex. « Pause, reprise à 15 h »).
        Deux textes vides retirent le message."""
        fr, en = fr.strip()[:200], en.strip()[:200]
        self.banner = {"fr": fr, "en": en} if (fr or en) else None
        self._publish(
            json.dumps(
                {"v": PROTOCOL_VERSION, "type": "banner", "banner": self.banner},
                ensure_ascii=False,
            )
        )

    def delete_caption(self, caption_id: int) -> None:
        """Retire une phrase mal transcrite ou mal traduite de tous les écrans."""
        self._deleted.add(caption_id)
        self.history.pop(caption_id, None)
        self._publish(json.dumps({"v": PROTOCOL_VERSION, "type": "delete", "id": caption_id}))

    def is_deleted(self, caption_id: int) -> bool:
        return caption_id in self._deleted

    def clear(self) -> None:
        """Vide les écrans (ex. entre deux intervenants). Les phrases encore
        en cours de traduction ne doivent pas réapparaître ensuite."""
        self._deleted.update(self.history)
        self.history.clear()
        self._publish(json.dumps({"v": PROTOCOL_VERSION, "type": "clear"}))

    def record_error(self, code: str) -> None:
        self.errors[code] = self.errors.get(code, 0) + 1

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
                "paused": self.paused,
                "banner": self.banner,
            },
            ensure_ascii=False,
        )

    def _status(self) -> str:
        return json.dumps(
            {
                "v": PROTOCOL_VERSION,
                "type": "status",
                "live": self.source_connected,
                "paused": self.paused,
            }
        )

    def stats(self) -> dict[str, Any]:
        age = None
        if self.last_caption_at is not None:
            age = round(time.monotonic() - self.last_caption_at, 1)
        return {
            "room": self.name,
            "live": self.source_connected,
            "listeners": sum(1 for listener in self.listeners if not listener.regie),
            "dropped_listeners": self.dropped_listeners,
            "captions": self._next_id,
            "last_caption_age_s": age,
            "last_latency_ms": self.last_latency_ms,
            "paused": self.paused,
            "banner": self.banner,
            "errors": dict(self.errors),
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
