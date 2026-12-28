import asyncio
import json
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import settings
from app.core.rate_limit import acquire_slot, release_slot
from app.core.security import verify_token
from app.pipeline.orchestrator import build_pipeline
from app.schemas.messages import PROTOCOL_VERSION, StartMessage, error_message

router = APIRouter()
pipeline = build_pipeline()


@router.websocket("/ws/translate")
async def translate(ws: WebSocket) -> None:
    ip = ws.client.host if ws.client else "unknown"
    if not acquire_slot(ip):
        await ws.close(code=1008)
        return
    try:
        await ws.accept()
        hello = await _read_start(ws)
        if hello is None:
            return
        await _run_session(ws, hello)
    except WebSocketDisconnect:
        pass
    finally:
        release_slot(ip)


async def _read_start(ws: WebSocket) -> StartMessage | None:
    try:
        raw = await asyncio.wait_for(ws.receive_json(), timeout=5)
        hello = StartMessage.model_validate(raw)
    except (TimeoutError, ValueError, KeyError):
        await ws.close(code=1008)
        return None
    if hello.v != PROTOCOL_VERSION or not verify_token(hello.token):
        await ws.send_json(error_message("invalid_token"))
        await ws.close(code=1008)
        return None
    if not pipeline.supports(hello.src_lang, hello.dst_lang):
        await ws.send_json(error_message("unsupported_language"))
        await ws.close(code=1008)
        return None
    return hello


def _is_stop(text: str) -> bool:
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("type") == "stop"


async def _send_results(ws: WebSocket, segment: bytes, hello: StartMessage) -> None:
    async for out in pipeline.process(segment, hello.src_lang, hello.dst_lang):
        if isinstance(out, bytes):
            await ws.send_bytes(out)
        else:
            await ws.send_json(out)


async def _run_session(ws: WebSocket, hello: StartMessage) -> None:
    started = time.monotonic()
    segmenter = pipeline.new_segmenter()
    while True:
        remaining = settings.max_session_seconds - (time.monotonic() - started)
        if remaining <= 0:
            await ws.close(code=1000)
            return
        try:
            msg = await asyncio.wait_for(
                ws.receive(), timeout=min(settings.idle_timeout_seconds, remaining)
            )
        except TimeoutError:
            await ws.close(code=1001)
            return
        if msg["type"] == "websocket.disconnect":
            return
        data = msg.get("bytes")
        if data is not None:
            if len(data) > settings.max_chunk_bytes:
                await ws.close(code=1009)
                return
            # L'audio arrive par petits morceaux : on ne transcrit que des
            # phrases complètes, rendues par le Segmenter aux pauses.
            for segment in segmenter.feed(data):
                await _send_results(ws, segment, hello)
        elif msg.get("text") and _is_stop(msg["text"]):
            # Dernière phrase en cours : la traiter avant de fermer.
            last = segmenter.flush()
            if last is not None:
                await _send_results(ws, last, hello)
            await ws.close(code=1000)
            return
