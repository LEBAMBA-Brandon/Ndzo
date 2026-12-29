"""Diffusion pour l'événement.

- /ws/source           : le PC de la salle envoie l'audio (clé SOURCE_KEY)
- /ws/listen/{salle}   : chaque téléphone reçoit les sous-titres (sans compte)
- /live/{salle}        : page web des sous-titres (?mode=ecran pour le projecteur)
- /live/{salle}/affiche, /qr.svg, /status : affiche QR, QR code, état
- /regie/{salle} et /ws/regie/{salle} : console de l'opérateur (clé SOURCE_KEY)
"""

import asyncio
import hmac
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError

from app.api.ws import pipeline
from app.broadcast.backlog import Backlog, Job
from app.broadcast.hub import CLOSE, Hub, Listener, Room
from app.config import settings
from app.pipeline.sentences import is_unfinished
from app.pipeline.vad import BYTES_PER_SAMPLE, SAMPLE_RATE, Segmenter
from app.schemas.messages import PROTOCOL_VERSION, error_message

log = logging.getLogger(__name__)
router = APIRouter()

# Silence au-delà duquel une phrase inachevée n'est plus complétée.
MAX_PAUSE_SECONDS = 3.0

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"

# Sécurité de la page : aucun script ou style externe, connexions vers ce
# serveur uniquement.
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; "
        "style-src 'self'; script-src 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

hub = Hub(
    names=settings.room_names,
    src_lang=settings.broadcast_src_lang,
    dst_lang=settings.broadcast_dst_lang,
    history_size=settings.caption_history,
    queue_size=settings.listener_queue_size,
    max_listeners=settings.max_listeners,
)


class SourceStart(BaseModel):
    v: int = PROTOCOL_VERSION
    type: str = Field(pattern="^start$")
    key: str = Field(max_length=200)
    room: str = Field(max_length=32)


# --- Source : le PC de capture ---------------------------------------------


def _key_is_valid(key: str) -> bool:
    expected = settings.source_key.get_secret_value() if settings.source_key else ""
    # compare_digest : temps constant, ne révèle pas la clé caractère par caractère.
    return bool(expected) and hmac.compare_digest(key.encode(), expected.encode())


async def _read_source_start(ws: WebSocket) -> Room | None:
    try:
        raw = await asyncio.wait_for(ws.receive_json(), timeout=5)
        start = SourceStart.model_validate(raw)
    except (TimeoutError, ValueError, ValidationError, KeyError):
        await ws.close(code=1008)
        return None
    room = hub.get(start.room)
    code = None
    if not _key_is_valid(start.key):
        code = "invalid_key"
    elif room is None:
        code = "unknown_room"
    elif not pipeline.supports(room.src_lang, room.dst_lang):
        code = "unsupported_language"
    if code is not None or room is None:
        if code == "invalid_key":
            await asyncio.sleep(1)  # ralentit les essais de clé au hasard
        await ws.send_json(error_message(code or "unknown_room"))
        await ws.close(code=1008)
        return None
    return room


async def _safe_send(ws: WebSocket, text: str) -> None:
    """La source peut être partie pendant un calcul : on publie quand même
    aux auditeurs, sans planter sur l'envoi de la copie à la régie."""
    try:
        await ws.send_text(text)
    except (WebSocketDisconnect, RuntimeError):
        pass


@dataclass(frozen=True)
class Sentence:
    """Dernière phrase affichée, à compléter si l'orateur ne l'a pas finie."""

    id: int
    src: str
    dst: str | None
    ended: float  # heure de fin de la parole


def _to_complete(room: Room, last: Sentence | None, job: Job) -> Sentence | None:
    """La phrase que ce nouvel audio continue, s'il y en a une."""
    if last is None or not is_unfinished(last.src) or room.is_deleted(last.id):
        return None
    began = job.arrived - len(job.audio) / (SAMPLE_RATE * BYTES_PER_SAMPLE)
    return last if began - last.ended < MAX_PAUSE_SECONDS else None


async def _process_segments(ws: WebSocket, room: Room, backlog: Backlog) -> None:
    last: Sentence | None = None
    # Sous-titre provisoire de la phrase en cours. La phrase terminée reprend le
    # même id : les écrans remplacent le texte sur place.
    preview_id: int | None = None

    def withdraw_preview() -> None:
        """La suite n'a rien donné : on retire l'aperçu, ou on remet le début
        de phrase déjà affiché."""
        if preview_id is None:
            return
        if last is not None and last.id == preview_id:
            room.publish_caption(last.id, last.src, last.dst, final=True)
        else:
            room.delete_caption(preview_id)

    while (job := await backlog.take()) is not None:
        start = _to_complete(room, last, job)
        if not job.final:
            if room.paused:
                continue
            preview = await pipeline.preview(
                job.audio, room.src_lang, room.dst_lang, start.src if start else ""
            )
            if preview is not None and not room.paused:
                if preview_id is None:
                    preview_id = start.id if start else room.new_caption_id()
                room.publish_caption(preview_id, *preview, final=False)
            continue
        # L'aperçu a déjà choisi : compléter la phrase d'avant, ou en ouvrir une.
        if preview_id is not None and (start is None or start.id != preview_id):
            start = last if last is not None and last.id == preview_id else None
        sentence = None
        if not room.paused:
            caption_id = start.id if start else preview_id
            sentence = await _publish_sentence(ws, room, job, caption_id, start)
        if sentence is None:
            withdraw_preview()
        else:
            last = sentence
        preview_id = None
    withdraw_preview()


async def _publish_sentence(
    ws: WebSocket, room: Room, job: Job, caption_id: int | None, start: Sentence | None
) -> Sentence | None:
    """Transcrit, traduit et diffuse une phrase terminée, à la suite de `start`
    si l'orateur ne l'avait pas finie. Rend None si rien n'a été affiché."""
    src_text = ""
    dst_text: str | None = None
    async for out in pipeline.process(
        job.audio, room.src_lang, room.dst_lang, start.src if start else ""
    ):
        if isinstance(out, bytes):
            continue  # pas de voix en diffusion : sous-titres seulement
        if room.paused and not src_text:
            break  # pause demandée avant l'affichage de cette phrase
        message: str | None = None
        if out["type"] == "transcript":
            src_text = out["text"]
            if caption_id is None:
                caption_id = room.new_caption_id()
                message = room.publish_caption(caption_id, src_text, None)
            # Sinon le texte déjà traduit reste affiché jusqu'à la version finale.
        elif out["type"] == "translation" and caption_id is not None:
            dst_text = out["text"]
            latency = int((time.monotonic() - job.arrived) * 1000)
            message = room.publish_caption(caption_id, src_text, dst_text, latency)
        elif out["type"] == "error":
            room.record_error(out["code"])
            if caption_id is not None and src_text:
                # Traduction en échec : l'anglais reste affiché tel quel.
                room.publish_caption(caption_id, src_text, None, final=True)
            message = json.dumps(out)
        if message is not None:
            await _safe_send(ws, message)
    if caption_id is None or not src_text:
        return None
    return Sentence(caption_id, src_text, dst_text, job.arrived)


async def _receive_audio(ws: WebSocket, room: Room, generation: int, backlog: Backlog) -> None:
    segmenter = pipeline.new_segmenter()
    while True:
        if not room.is_current_source(generation):
            await ws.close(code=4000)  # remplacée par une source plus récente
            return
        try:
            msg = await asyncio.wait_for(ws.receive(), timeout=settings.idle_timeout_seconds)
        except TimeoutError:
            await ws.close(code=1001)
            return
        if msg["type"] == "websocket.disconnect":
            _finish_sentence(segmenter, backlog)
            return
        data = msg.get("bytes")
        if data is not None:
            if len(data) > settings.max_chunk_bytes:
                await ws.close(code=1009)
                return
            for segment in segmenter.feed(data):
                if backlog.put(segment):
                    log.warning("Salle %s : retard, phrase abandonnée", room.name)
                    room.record_error("overloaded")
                    await _safe_send(ws, json.dumps(error_message("overloaded")))
            if settings.partial_captions:
                backlog.offer_preview(segmenter.current())
        elif msg.get("text") and _is_stop(msg["text"]):
            _finish_sentence(segmenter, backlog)
            return


def _finish_sentence(segmenter: Segmenter, backlog: Backlog) -> None:
    """Fin du flux ou coupure : la phrase commencée est quand même traitée."""
    last = segmenter.flush()
    if last is not None:
        backlog.put(last)


def _is_stop(text: str) -> bool:
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("type") == "stop"


@router.websocket("/ws/source")
async def source(ws: WebSocket) -> None:
    await ws.accept()
    room = await _read_source_start(ws)
    if room is None:
        return
    generation = room.attach_source()
    log.info("Salle %s : source connectée", room.name)
    await ws.send_json(
        {
            "v": PROTOCOL_VERSION,
            "type": "ready",
            "room": room.name,
            "src_lang": room.src_lang,
            "dst_lang": room.dst_lang,
        }
    )
    # Réception et calcul séparés : on continue de lire l'audio pendant que
    # Whisper travaille, sinon la connexion se bloquerait.
    backlog = Backlog(settings.max_pending_segments)
    worker = asyncio.create_task(_process_segments(ws, room, backlog))
    try:
        await _receive_audio(ws, room, generation, backlog)
    except WebSocketDisconnect:
        pass
    finally:
        backlog.close()  # termine les phrases en attente puis s'arrête
        try:
            await worker
        finally:
            room.detach_source(generation)
            log.info("Salle %s : source déconnectée", room.name)
    try:
        await ws.close(code=1000)
    except RuntimeError:
        pass  # déjà fermée


# --- Auditeurs : les téléphones et l'écran géant ----------------------------


async def _pump(ws: WebSocket, listener: Listener) -> None:
    while True:
        message = await listener.queue.get()
        if message is CLOSE:
            await ws.close(code=1013)  # trop lent : la page se reconnecte
            return
        await ws.send_text(message)


async def _drain(ws: WebSocket) -> None:
    """Les auditeurs n'envoient rien d'utile : on attend juste leur départ."""
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return


@router.websocket("/ws/listen/{room_name}")
async def listen(ws: WebSocket, room_name: str) -> None:
    room = hub.get(room_name)
    if room is None or not hub.has_capacity():
        await ws.close(code=1013 if room else 1008)
        return
    await ws.accept()
    listener = room.subscribe()
    tasks = {asyncio.create_task(_pump(ws, listener)), asyncio.create_task(_drain(ws))}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        # Avant tout await : si le serveur annule cette connexion, la suite
        # peut être interrompue et l'auditeur resterait compté pour toujours.
        room.unsubscribe(listener)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# --- Régie : console de l'opérateur ------------------------------------------


class RegieCommand(BaseModel):
    type: str = Field(pattern="^(pause|banner|delete|clear)$")
    paused: bool = False
    fr: str = Field(default="", max_length=200)
    en: str = Field(default="", max_length=200)
    id: int = 0


async def _regie_stats(ws: WebSocket, room: Room) -> None:
    while True:
        await ws.send_json(
            {"v": PROTOCOL_VERSION, "type": "stats", **room.stats(), "total": hub.total_listeners()}
        )
        await asyncio.sleep(2)


async def _regie_commands(ws: WebSocket, room: Room) -> None:
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return
        try:
            command = RegieCommand.model_validate_json(msg.get("text") or "")
        except ValidationError:
            await ws.send_json(error_message("invalid_command"))
            continue
        log.info("Salle %s : commande régie %s", room.name, command.type)
        if command.type == "pause":
            room.set_paused(command.paused)
        elif command.type == "banner":
            room.set_banner(command.fr, command.en)
        elif command.type == "delete":
            room.delete_caption(command.id)
        elif command.type == "clear":
            room.clear()


@router.websocket("/ws/regie/{room_name}")
async def regie(ws: WebSocket, room_name: str) -> None:
    room = hub.get(room_name)
    if room is None:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        raw = await asyncio.wait_for(ws.receive_json(), timeout=5)
        key = raw.get("key", "") if isinstance(raw, dict) else ""
    except (TimeoutError, ValueError, WebSocketDisconnect):
        await ws.close(code=1008)
        return
    if not isinstance(key, str) or not _key_is_valid(key):
        await asyncio.sleep(1)  # ralentit les essais de clé au hasard
        await ws.send_json(error_message("invalid_key"))
        await ws.close(code=1008)
        return
    listener = room.subscribe(regie=True)
    tasks = {
        asyncio.create_task(_pump(ws, listener)),
        asyncio.create_task(_regie_stats(ws, room)),
        asyncio.create_task(_regie_commands(ws, room)),
    }
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # Avant tout await : si le serveur annule cette connexion, la suite
        # peut être interrompue et l'auditeur resterait compté pour toujours.
        room.unsubscribe(listener)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# --- Pages HTTP ---------------------------------------------------------------


def _room_or_404(room_name: str) -> Room:
    room = hub.get(room_name)
    if room is None:
        raise HTTPException(status_code=404, detail="Salle inconnue")
    return room


@router.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse(f"/live/{sorted(hub.rooms)[0]}")


@router.get("/live/{room_name}", include_in_schema=False)
def live_page(room_name: str) -> FileResponse:
    _room_or_404(room_name)
    return FileResponse(STATIC_DIR / "index.html", headers=PAGE_HEADERS)


@router.get("/live/{room_name}/affiche", include_in_schema=False)
def poster_page(room_name: str) -> FileResponse:
    _room_or_404(room_name)
    return FileResponse(STATIC_DIR / "affiche.html", headers=PAGE_HEADERS)


@router.get("/regie/{room_name}", include_in_schema=False)
def regie_page(room_name: str) -> FileResponse:
    _room_or_404(room_name)
    return FileResponse(STATIC_DIR / "regie.html", headers=PAGE_HEADERS)


@router.get("/live/{room_name}/qr.svg", include_in_schema=False)
def qr_code(room_name: str) -> Response:
    import qrcode
    from qrcode.image.svg import SvgPathImage

    _room_or_404(room_name)
    url = f"{settings.public_base_url.rstrip('/')}/live/{room_name}"
    image = qrcode.make(url, image_factory=SvgPathImage, border=2)
    return Response(image.to_string(encoding="unicode"), media_type="image/svg+xml")


@router.get("/live/{room_name}/status")
def room_status(room_name: str) -> dict[str, object]:
    return {**_room_or_404(room_name).stats(), "url": f"/live/{room_name}"}
