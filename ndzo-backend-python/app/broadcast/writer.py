"""Écrit les sous-titres : aperçus, phrases terminées, phrases à compléter.

Une phrase affichée garde son id : la republier remplace le texte sur place.
"""

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.broadcast.backlog import Backlog, Job
from app.broadcast.hub import Room
from app.pipeline.base import PipelineError
from app.pipeline.orchestrator import Pipeline
from app.pipeline.sentences import MAX_OPEN_CHARS, is_unfinished, split_tail
from app.pipeline.vad import BYTES_PER_SAMPLE, SAMPLE_RATE

# Silence au-delà duquel une phrase inachevée n'est plus complétée.
MAX_PAUSE_SECONDS = 3.0


@dataclass(frozen=True)
class Sentence:
    """Dernier sous-titre terminé."""

    id: int
    src: str
    dst: str | None
    ended: float  # heure de fin de la parole


@dataclass(frozen=True)
class Start:
    """Début de phrase à compléter par l'audio qui arrive."""

    text: str
    # Sous-titre précédent trop long : ses phrases terminées y restent, et
    # `text` passe dans un nouveau sous-titre. Vide : on complète sur place.
    keep: str = ""


class CaptionWriter:
    def __init__(
        self, room: Room, pipeline: Pipeline, send: Callable[[str], Awaitable[None]]
    ) -> None:
        self.room = room
        self.pipeline = pipeline
        self.send = send  # copie à la source (programme de capture)
        self.last: Sentence | None = None
        self.moved = False  # la fin de `last` est passée dans le sous-titre suivant
        self.preview_id: int | None = None  # sous-titre provisoire affiché
        self.start: Start | None = None  # début choisi par ce sous-titre

    async def run(self, backlog: Backlog) -> None:
        while (job := await backlog.take()) is not None:
            if self.preview_id is None:
                self.start = self.find_start(job)
            if not job.final:
                if not self.room.paused:
                    await self._preview(job)
                continue
            sentence = None if self.room.paused else await self._publish(job)
            if sentence is None:
                self._withdraw()
            else:
                self.last = sentence
            self.moved = False
            self.preview_id = None
        self._withdraw()

    def find_start(self, job: Job) -> Start | None:
        """Le début de phrase que ce nouvel audio continue, s'il y en a un."""
        last = self.last
        if last is None or not is_unfinished(last.src) or self.room.is_deleted(last.id):
            return None
        began = job.arrived - len(job.audio) / (SAMPLE_RATE * BYTES_PER_SAMPLE)
        if began - last.ended >= MAX_PAUSE_SECONDS:
            return None
        if len(last.src) <= MAX_OPEN_CHARS:
            return Start(last.src)
        keep, tail = split_tail(last.src)
        return Start(tail, keep) if keep and len(tail) <= MAX_OPEN_CHARS else None

    async def _open_caption(self) -> int:
        """Id du sous-titre à écrire : le précédent s'il faut le compléter."""
        if self.preview_id is not None:
            return self.preview_id
        if self.start is None or self.last is None:
            return self.room.new_caption_id()
        if not self.start.keep:
            return self.last.id
        try:
            kept = await self.pipeline.translator.translate(
                self.start.keep, self.room.src_lang, self.room.dst_lang
            )
        except PipelineError:
            kept = None  # l'anglais reste affiché
        self.room.publish_caption(self.last.id, self.start.keep, kept, final=True)
        self.moved = True
        return self.room.new_caption_id()

    async def _preview(self, job: Job) -> None:
        text = self.start.text if self.start else ""
        preview = await self.pipeline.preview(
            job.audio, self.room.src_lang, self.room.dst_lang, text
        )
        if preview is None or self.room.paused:
            return
        self.preview_id = await self._open_caption()
        self.room.publish_caption(self.preview_id, *preview, final=False)

    async def _publish(self, job: Job) -> Sentence | None:
        """Transcrit, traduit et diffuse une phrase terminée. Rend None si rien
        n'a été affiché."""
        room = self.room
        caption_id = 0
        src_text = ""
        dst_text: str | None = None
        async for out in self.pipeline.process(
            job.audio, room.src_lang, room.dst_lang, self.start.text if self.start else ""
        ):
            if isinstance(out, bytes):
                continue  # pas de voix en diffusion : sous-titres seulement
            if room.paused and not src_text:
                break  # pause demandée avant l'affichage de cette phrase
            message: str | None = None
            if out["type"] == "transcript":
                src_text = out["text"]
                is_new = self.preview_id is None and (self.start is None or bool(self.start.keep))
                caption_id = await self._open_caption()
                if is_new:
                    message = room.publish_caption(caption_id, src_text, None)
                # Sinon le texte déjà traduit reste affiché jusqu'à la version finale.
            elif out["type"] == "translation":
                dst_text = out["text"]
                latency = int((time.monotonic() - job.arrived) * 1000)
                message = room.publish_caption(caption_id, src_text, dst_text, latency)
            elif out["type"] == "error":
                room.record_error(out["code"])
                if src_text:
                    # Traduction en échec : l'anglais reste affiché tel quel.
                    room.publish_caption(caption_id, src_text, None, final=True)
                message = json.dumps(out)
            if message is not None:
                await self.send(message)
        return Sentence(caption_id, src_text, dst_text, job.arrived) if src_text else None

    def _withdraw(self) -> None:
        """La suite n'a rien donné : on retire l'aperçu et on remet le
        sous-titre précédent comme il était."""
        if self.preview_id is None:
            return
        last = self.last
        if last is None or last.id != self.preview_id:
            self.room.delete_caption(self.preview_id)
        if last is not None and (self.moved or last.id == self.preview_id):
            self.room.publish_caption(last.id, last.src, last.dst, final=True)
