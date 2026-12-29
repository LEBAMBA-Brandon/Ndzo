import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import Settings, settings
from app.pipeline.asr import ApiTranscriber, LocalWhisperTranscriber
from app.pipeline.base import PipelineError, Synthesizer, Transcriber, Translator
from app.pipeline.fakes import FakeSynthesizer, FakeTranscriber, FakeTranslator, NoSynthesizer
from app.pipeline.sentences import join_text
from app.pipeline.translate import DeepLTranslator, LocalOpusTranslator
from app.pipeline.vad import Segmenter
from app.schemas.messages import error_message, transcript_message, translation_message

log = logging.getLogger(__name__)

# Phrases que Whisper « invente » sur de la musique, des applaudissements ou
# un bruit de salle (il a appris sur des vidéos qui finissent ainsi).
HALLUCINATIONS = {
    "thank you",
    "thank you very much",
    "thanks for watching",
    "thank you for watching",
    "please subscribe",
    "subscribe to my channel",
    "you",
    "bye",
    "so",
    "okay",
    "music",
    "applause",
    "silence",
}


def is_hallucination(text: str) -> bool:
    """Vrai pour une phrase vide de sens, typique d'un faux déclenchement."""
    normalized = re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()
    normalized = re.sub(r" +", " ", normalized)
    if not normalized:
        return True
    return normalized in HALLUCINATIONS


def stable_text(text: str) -> str:
    """Aperçu sans son dernier mot : coupé en plein milieu, il est souvent faux."""
    words = text.split()
    if len(words) > 2:
        words = words[:-1]
    return " ".join(words).rstrip(" .,;:!?-")


class Pipeline:
    def __init__(
        self, asr: Transcriber, translator: Translator, tts: Synthesizer, config: Settings
    ) -> None:
        self.asr = asr
        self.translator = translator
        self.tts = tts
        self.config = config

    def supports(self, src: str, dst: str) -> bool:
        return self.translator.supports(src, dst)

    def new_segmenter(self) -> Segmenter:
        """Un Segmenter par session : chacun garde sa phrase en cours."""
        c = self.config
        return Segmenter(
            frame_ms=c.vad_frame_ms,
            energy_threshold=c.vad_energy_threshold,
            silence_ms=c.vad_silence_ms,
            min_speech_ms=c.vad_min_speech_ms,
            max_segment_seconds=c.vad_max_segment_seconds,
        )

    async def warmup(self) -> None:
        """Charge les modèles au démarrage plutôt qu'à la première phrase."""
        await self.asr.warmup()
        await self.translator.warmup()

    async def preview(
        self, segment: bytes, src: str, dst: str, start: str = ""
    ) -> tuple[str, str] | None:
        """Texte provisoire d'une phrase en cours et sa traduction. Rend None
        en cas d'échec : la phrase complète sera de toute façon recalculée."""
        try:
            text = stable_text(await self.asr.transcribe(segment, src, partial=True))
            if is_hallucination(text):
                return None
            text = join_text(start, text)
            return text, await self.translator.translate(text, src, dst)
        except PipelineError:
            return None

    async def process(
        self, segment: bytes, src: str, dst: str, start: str = ""
    ) -> AsyncIterator[dict[str, Any] | bytes]:
        """Traite UNE phrase. Une panne de moteur produit un message d'erreur
        au lieu de couper la session : la phrase suivante pourra réussir.

        start : début de la phrase, si l'orateur a marqué une pause au milieu."""
        try:
            text = await self.asr.transcribe(segment, src)
            if is_hallucination(text):
                if text:
                    log.info("Phrase ignorée (probable faux déclenchement) : %r", text)
                return
            text = join_text(start, text)
            yield transcript_message(text, final=True)
            translated = await self.translator.translate(text, src, dst)
            yield translation_message(translated, final=True)
            async for chunk in self.tts.synthesize(translated, dst):
                yield chunk
        except PipelineError as exc:
            log.warning("Phrase non diffusée (%s) : %s", exc.code, exc)
            yield error_message(exc.code)


def _require(value: Any, name: str) -> str:
    secret = value.get_secret_value() if value is not None else ""
    if not secret:
        raise RuntimeError(f"{name} est obligatoire avec ce moteur (voir .env.example)")
    return str(secret)


def build_pipeline(config: Settings = settings) -> Pipeline:
    client = httpx.AsyncClient(timeout=config.http_timeout_seconds)

    asr: Transcriber
    if config.asr_engine == "local":
        asr = LocalWhisperTranscriber(
            model=config.asr_model,
            models_dir=config.models_dir,
            compute_type=config.asr_compute_type,
            cpu_threads=config.asr_cpu_threads,
            beam_size=config.asr_beam_size,
            min_confidence=config.asr_min_confidence,
            preview_model=config.asr_preview_model if config.partial_captions else "",
        )
    elif config.asr_engine == "api":
        asr = ApiTranscriber(
            url=config.asr_api_url,
            api_key=_require(config.asr_api_key, "ASR_API_KEY"),
            model=config.asr_api_model,
            client=client,
        )
    else:
        asr = FakeTranscriber()

    translator: Translator
    if config.mt_engine == "local":
        translator = LocalOpusTranslator(
            model_dir=config.mt_model_dir,
            src=config.mt_src_lang,
            dst=config.mt_dst_lang,
            beam_size=config.mt_beam_size,
            cpu_threads=config.mt_cpu_threads,
        )
    elif config.mt_engine == "deepl":
        translator = DeepLTranslator(
            url=config.deepl_api_url,
            api_key=_require(config.deepl_api_key, "DEEPL_API_KEY"),
            client=client,
        )
    else:
        translator = FakeTranslator()

    tts: Synthesizer = FakeSynthesizer() if config.tts_engine == "fake" else NoSynthesizer()

    log.info(
        "Pipeline : asr=%s, mt=%s, tts=%s", config.asr_engine, config.mt_engine, config.tts_engine
    )
    return Pipeline(asr, translator, tts, config)
