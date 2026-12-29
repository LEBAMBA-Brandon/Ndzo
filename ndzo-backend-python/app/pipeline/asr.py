"""Transcription de la parole : faster-whisper en local ou API externe."""

import asyncio
import io
import logging
import os
import wave
from pathlib import Path
from typing import Any

import httpx

from app.pipeline.base import PipelineError
from app.pipeline.vad import BYTES_PER_SAMPLE, SAMPLE_RATE

log = logging.getLogger(__name__)


def pcm_to_wav(pcm: bytes) -> bytes:
    """Emballe du PCM 16 kHz 16 bits mono dans un fichier WAV en mémoire."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(BYTES_PER_SAMPLE)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return buffer.getvalue()


# Aperçu en direct : plus exigeant, un texte faux y serait vite remplacé.
PARTIAL_MARGIN = 0.2
# Texte qui se répète en boucle (« We are going to… We are going to… »).
MAX_COMPRESSION = 2.4


class LocalWhisperTranscriber:
    """faster-whisper sur CPU.

    Le modèle est chargé une seule fois et partagé par toutes les sessions.
    Les calculs passent un par un (verrou) : chacun occupe déjà tous les
    cœurs, en lancer deux à la fois ralentirait les deux.
    """

    def __init__(
        self,
        model: str,
        models_dir: str,
        compute_type: str,
        cpu_threads: int,
        beam_size: int,
        min_confidence: float,
        preview_model: str = "",
    ) -> None:
        self.model_name = model
        self.models_dir = models_dir
        self.compute_type = compute_type
        self.cpu_threads = cpu_threads or os.cpu_count() or 4
        self.beam_size = beam_size
        self.min_confidence = min_confidence
        # Modèle plus léger pour l'aperçu en direct, remplacé en fin de phrase.
        self.preview_model = preview_model or model
        self._models: dict[str, Any] = {}
        self._lock = asyncio.Lock()

    def _load(self, name: str) -> Any:
        if name not in self._models:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise PipelineError(
                    "asr_unavailable", "faster-whisper absent : pip install '.[local]'"
                ) from exc
            log.info("Chargement de Whisper %s (%s threads)", name, self.cpu_threads)
            # Modèle inclus dans l'image Docker s'il y est, sinon téléchargé.
            bundled = Path(self.models_dir) / f"whisper-{name}"
            self._models[name] = WhisperModel(
                str(bundled) if bundled.is_dir() else name,
                device="cpu",
                compute_type=self.compute_type,
                cpu_threads=self.cpu_threads,
                download_root=self.models_dir,
            )
        return self._models[name]

    def _load_all(self) -> None:
        self._load(self.model_name)
        self._load(self.preview_model)

    def _run(self, pcm: bytes, lang: str, partial: bool) -> str:
        import numpy as np

        model = self._load(self.preview_model if partial else self.model_name)
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        found, _ = model.transcribe(
            audio,
            language=lang,
            beam_size=self.beam_size,
            vad_filter=False,  # le découpage est déjà fait par le Segmenter
            condition_on_previous_text=False,  # évite les boucles de répétition
            # Inutiles ici, et ils font parfois dérailler Whisper sur un morceau
            # coupé en pleine phrase : 6 s de discours devenaient « and ».
            without_timestamps=True,
            # Un seul essai : par défaut, Whisper recommence jusqu'à 6 fois
            # quand il doute, soit 10 à 20 s de retard en direct.
            temperature=0.0,
            max_new_tokens=20 + 8 * audio.size // SAMPLE_RATE,
        )
        segments = list(found)
        limit = self.min_confidence + (PARTIAL_MARGIN if partial else 0)
        for s in segments:
            if s.avg_logprob < limit or s.compression_ratio > MAX_COMPRESSION:
                # Autre langue, bruit ou voix de fond : mieux vaut ne rien
                # afficher que des mots inventés.
                raise PipelineError("not_understood", f"{s.avg_logprob:.2f} {s.text!r}")
        return " ".join(s.text.strip() for s in segments).strip()

    async def transcribe(self, pcm: bytes, lang: str, partial: bool = False) -> str:
        async with self._lock:
            try:
                return await asyncio.to_thread(self._run, pcm, lang, partial)
            except PipelineError:
                raise
            except Exception as exc:
                log.exception("Échec de la transcription locale")
                raise PipelineError("asr_failed", str(exc)) from exc

    async def warmup(self) -> None:
        await asyncio.to_thread(self._load_all)


class ApiTranscriber:
    """API de transcription compatible OpenAI (/v1/audio/transcriptions).

    Fonctionne avec OpenAI (whisper-1), Groq (whisper-large-v3), etc. :
    seuls l'URL, la clé et le nom du modèle changent.
    """

    def __init__(
        self, url: str, api_key: str, model: str, client: httpx.AsyncClient | None = None
    ) -> None:
        self.url = url
        self.api_key = api_key
        self.model = model
        self._client = client or httpx.AsyncClient()

    async def transcribe(self, pcm: bytes, lang: str, partial: bool = False) -> str:
        try:
            response = await self._client.post(
                self.url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                data={"model": self.model, "language": lang, "response_format": "json"},
                files={"file": ("segment.wav", pcm_to_wav(pcm), "audio/wav")},
            )
            response.raise_for_status()
            text = response.json().get("text", "")
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Échec de l'API de transcription : %s", exc)
            raise PipelineError("asr_failed", str(exc)) from exc
        return str(text).strip()

    async def warmup(self) -> None:
        return None
