"""Ndzo capture : envoie le son de la console au serveur pour les sous-titres.

Installation (une fois, sur le PC de la salle) :
    python -m venv .venv
    .venv\\Scripts\\activate
    pip install .

Utilisation :
    ndzo-capture --list-devices                     # trouver la carte son USB
    set NDZO_SOURCE_KEY=la-cle-du-serveur           # PowerShell : $env:NDZO_SOURCE_KEY="..."
    ndzo-capture --url wss://api.ton-domaine.com/ws/source --device 3 --channel left

Test sans console, avec un fichier WAV (lu au rythme réel) :
    ndzo-capture --url ws://localhost:8000/ws/source --file extrait.wav

La clé est lue dans NDZO_SOURCE_KEY plutôt qu'en argument, pour ne pas
apparaître dans l'historique du terminal.
"""

import argparse
import asyncio
import json
import os
import sys
import time
import wave
from collections.abc import AsyncIterator
from typing import Any

import numpy as np

from ndzo_capture.audio import (
    CHUNK_BYTES,
    Channel,
    Chunker,
    convert,
    level_advice,
    level_dbfs,
    meter,
    peak_dbfs,
)

# Audio gardé pendant une coupure réseau : au-delà, on jette le plus ancien
# (des sous-titres en retard d'une minute ne servent à rien).
MAX_BUFFERED_CHUNKS = 30  # 3 s
FATAL_ERRORS = {
    "invalid_key": "Clé refusée : vérifie NDZO_SOURCE_KEY (SOURCE_KEY du serveur).",
    "unknown_room": "Salle inconnue : vérifie --room (BROADCAST_ROOMS du serveur).",
    "unsupported_language": "Le serveur ne traduit pas cette paire de langues.",
}
WARNINGS = {
    "overloaded": "Serveur en retard : une phrase a été abandonnée.",
    "asr_failed": "Transcription en échec sur une phrase.",
    "mt_failed": "Traduction en échec sur une phrase.",
    "asr_unavailable": "Moteur de transcription indisponible sur le serveur.",
    "mt_unavailable": "Moteur de traduction indisponible sur le serveur.",
}


class FatalError(Exception):
    pass


def log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {message}", flush=True)


# --- Sources audio ---------------------------------------------------------


async def soundcard_chunks(
    device: int | str | None, channel: Channel, gain: float
) -> AsyncIterator[bytes]:
    import sounddevice as sd  # importé ici : les tests n'ont pas besoin de PortAudio

    info: Any = sd.query_devices(device, "input")
    rate = int(info["default_samplerate"])
    channels = 1 if channel == "mix" and info["max_input_channels"] == 1 else 2
    channels = min(channels, int(info["max_input_channels"]))
    log(f"Carte son : {info['name']} ({rate} Hz, {channels} canal(aux), canal {channel})")

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue()
    chunker = Chunker()

    def on_audio(block: Any, frames: int, _time: Any, status: Any) -> None:
        # Appelé par PortAudio dans son propre thread : on convertit puis on
        # passe la main à la boucle asyncio.
        if status:
            loop.call_soon_threadsafe(log, f"Avertissement carte son : {status}")
        pcm = convert(np.asarray(block), rate, channel, gain)
        for chunk in chunker.push(pcm):
            loop.call_soon_threadsafe(queue.put_nowait, chunk)

    with sd.InputStream(
        device=device,
        channels=channels,
        samplerate=rate,
        dtype="int16",
        blocksize=rate // 10,
        callback=on_audio,
    ):
        while True:
            yield await queue.get()


async def file_chunks(path: str, channel: Channel, gain: float) -> AsyncIterator[bytes]:
    """Lit un WAV au rythme réel, comme si quelqu'un parlait.
    Convertir un MP3 : ffmpeg -i extrait.mp3 extrait.wav"""
    with wave.open(path, "rb") as wav:
        if wav.getsampwidth() != 2:
            raise FatalError(
                "Le WAV doit être en 16 bits (ffmpeg -i in.mp3 -sample_fmt s16 out.wav)"
            )
        rate, channels = wav.getframerate(), wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
    seconds = len(frames) / 2 / channels / rate
    log(f"Fichier : {path} ({rate} Hz, {channels} canal(aux), {seconds:.0f} s)")
    block = np.frombuffer(frames, dtype="<i2").reshape(-1, channels)
    pcm = convert(block, rate, channel, gain)
    chunker = Chunker()
    started = time.monotonic()
    for index, chunk in enumerate(chunker.push(pcm)):
        await asyncio.sleep(max(0.0, started + index * 0.1 - time.monotonic()))
        yield chunk
    # Une seconde de silence pour que le serveur termine la dernière phrase.
    for _ in range(10):
        await asyncio.sleep(0.1)
        yield b"\x00" * CHUNK_BYTES


# --- Envoi au serveur ------------------------------------------------------


class Sender:
    def __init__(self, url: str, key: str, room: str) -> None:
        self.url = url
        self.key = key
        self.room = room
        self.buffer: asyncio.Queue[bytes] = asyncio.Queue()
        self.finished = asyncio.Event()

    def push(self, chunk: bytes) -> None:
        while self.buffer.qsize() >= MAX_BUFFERED_CHUNKS:
            self.buffer.get_nowait()
        self.buffer.put_nowait(chunk)

    async def run(self) -> None:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

        retry = 0
        while not (self.finished.is_set() and self.buffer.empty()):
            try:
                async with connect(self.url, open_timeout=10, ping_interval=10) as ws:
                    await ws.send(
                        json.dumps({"v": 1, "type": "start", "key": self.key, "room": self.room})
                    )
                    ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                    if ready.get("type") == "error":
                        code = ready.get("code", "")
                        raise FatalError(FATAL_ERRORS.get(code, f"Refus du serveur : {code}"))
                    pair = f"{ready['src_lang']} -> {ready['dst_lang']}"
                    log(f"Connecté : salle {ready['room']} ({pair})")
                    retry = 0
                    await self._stream(ws)
                    return
            except FatalError:
                raise
            except InvalidURI as exc:
                raise FatalError(f"Adresse invalide : {self.url}") from exc
            except (OSError, ConnectionClosed, InvalidHandshake, TimeoutError) as exc:
                wait = min(10, 2**retry)
                retry += 1
                log(f"Connexion perdue ({type(exc).__name__}). Nouvel essai dans {wait} s…")
                await asyncio.sleep(wait)

    async def _stream(self, ws: Any) -> None:
        receiver = asyncio.create_task(self._receive(ws))
        try:
            while True:
                if self.finished.is_set() and self.buffer.empty():
                    await ws.send(json.dumps({"type": "stop"}))
                    await asyncio.wait_for(receiver, timeout=60)  # dernières phrases
                    return
                try:
                    chunk = await asyncio.wait_for(self.buffer.get(), timeout=0.5)
                except TimeoutError:
                    continue
                await ws.send(chunk)
                if receiver.done():
                    receiver.result()  # relance l'erreur de réception
        finally:
            receiver.cancel()

    async def _receive(self, ws: Any) -> None:
        async for raw in ws:
            if isinstance(raw, bytes):
                continue
            msg = json.loads(raw)
            if msg.get("type") == "caption" and msg.get("final"):
                latency = msg.get("latency_ms")
                delay = f"{latency / 1000:.1f} s" if latency is not None else "?"
                log(f"[{delay}] EN : {msg['src']}")
                log(f"{' ' * len(delay)}   FR : {msg['dst']}")
            elif msg.get("type") == "error":
                code = msg.get("code", "")
                log(f"⚠ {WARNINGS.get(code, code)}")


async def capture(args: argparse.Namespace, key: str) -> None:
    sender = Sender(args.url, key, args.room)
    channel: Channel = args.channel
    source = (
        file_chunks(args.file, channel, args.gain)
        if args.file
        else soundcard_chunks(args.device, channel, args.gain)
    )

    async def read_audio() -> None:
        window = bytearray()
        try:
            async for chunk in source:
                sender.push(chunk)
                window.extend(chunk)
                if len(window) >= 32000:  # une ligne de niveau par seconde
                    db, peak = level_dbfs(bytes(window)), peak_dbfs(bytes(window))
                    advice = level_advice(db, peak)
                    if args.meter or advice:
                        log(
                            f"Niveau {meter(db)} {db:6.1f} dBFS"
                            + (f"  ⚠ {advice}" if advice else "")
                        )
                    window.clear()
        except FatalError as exc:
            audio_errors.append(str(exc))
        except Exception as exc:  # carte son débranchée, fichier illisible…
            audio_errors.append(f"lecture audio impossible ({type(exc).__name__} : {exc})")
        finally:
            sender.finished.set()

    # Une panne de lecture audio ne doit jamais passer inaperçue : on la garde
    # pour arrêter le programme avec un message clair.
    audio_errors: list[str] = []
    reader = asyncio.create_task(read_audio())
    try:
        await sender.run()
    finally:
        reader.cancel()
    if audio_errors:
        raise FatalError(audio_errors[0])


def list_devices() -> None:
    import sounddevice as sd

    print(sd.query_devices())
    print("\nUtilise le numéro de ta carte son USB (colonne de gauche) avec --device.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ndzo-capture", description="Envoie le son de la console au serveur Ndzo."
    )
    parser.add_argument("--url", default=os.environ.get("NDZO_URL"), help="wss://…/ws/source")
    parser.add_argument("--room", default=os.environ.get("NDZO_ROOM", "ndzo"))
    parser.add_argument("--device", help="numéro ou nom de la carte son (voir --list-devices)")
    parser.add_argument("--channel", choices=["left", "right", "mix"], default="mix")
    parser.add_argument("--gain", type=float, default=1.0, help="amplification (1.0 = aucune)")
    parser.add_argument("--file", help="fichier WAV à envoyer à la place de la carte son")
    parser.add_argument("--meter", action="store_true", help="affiche le niveau chaque seconde")
    parser.add_argument("--list-devices", action="store_true")
    args = parser.parse_args(argv)
    if args.device is not None and args.device.isdigit():
        args.device = int(args.device)
    return args


def run() -> None:
    args = parse_args()
    if args.list_devices:
        list_devices()
        return
    key = os.environ.get("NDZO_SOURCE_KEY", "")
    if not args.url or not key:
        sys.exit("Il manque --url (ou NDZO_URL) et la variable NDZO_SOURCE_KEY.")
    if args.file and not os.path.isfile(args.file):
        sys.exit(f"Fichier introuvable : {args.file}")
    try:
        asyncio.run(capture(args, key))
    except FatalError as exc:
        sys.exit(f"Arrêt : {exc}")
    except KeyboardInterrupt:
        log("Arrêt demandé.")


if __name__ == "__main__":
    run()
