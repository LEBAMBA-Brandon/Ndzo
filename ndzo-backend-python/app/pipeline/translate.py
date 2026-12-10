"""Traduction : Opus-MT (CTranslate2) en local ou API DeepL."""

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx

from app.pipeline.base import PipelineError

log = logging.getLogger(__name__)


class LocalOpusTranslator:
    """Modèle Opus-MT d'une seule paire de langues, converti pour CTranslate2.

    Le dossier du modèle est produit une fois par scripts/convert_mt_model.py
    et contient model.bin, source.spm et target.spm.
    """

    def __init__(
        self, model_dir: str, src: str, dst: str, beam_size: int, cpu_threads: int
    ) -> None:
        self.model_dir = Path(model_dir)
        self.src = src
        self.dst = dst
        self.beam_size = beam_size
        self.cpu_threads = cpu_threads
        self._translator: Any = None
        self._sp_src: Any = None
        self._sp_tgt: Any = None
        self._lock = asyncio.Lock()

    def supports(self, src: str, dst: str) -> bool:
        return (src, dst) == (self.src, self.dst)

    def _load(self) -> None:
        if self._translator is not None:
            return
        if not (self.model_dir / "model.bin").is_file():
            raise PipelineError("mt_unavailable", f"modèle introuvable dans {self.model_dir}")
        try:
            import ctranslate2
            import sentencepiece
        except ImportError as exc:
            raise PipelineError(
                "mt_unavailable", "ctranslate2 absent : pip install '.[local]'"
            ) from exc
        log.info("Chargement d'Opus-MT %s->%s", self.src, self.dst)
        self._translator = ctranslate2.Translator(
            str(self.model_dir), device="cpu", inter_threads=1, intra_threads=self.cpu_threads
        )
        self._sp_src = sentencepiece.SentencePieceProcessor(
            model_file=str(self.model_dir / "source.spm")
        )
        self._sp_tgt = sentencepiece.SentencePieceProcessor(
            model_file=str(self.model_dir / "target.spm")
        )

    def _run(self, text: str) -> str:
        self._load()
        tokens = self._sp_src.encode(text, out_type=str) + ["</s>"]
        results = self._translator.translate_batch([tokens], beam_size=self.beam_size)
        pieces = [t for t in results[0].hypotheses[0] if t != "</s>"]
        return str(self._sp_tgt.decode(pieces)).strip()

    async def translate(self, text: str, src: str, dst: str) -> str:
        if not self.supports(src, dst):
            raise PipelineError("unsupported_language")
        if not text.strip():
            return ""
        async with self._lock:
            try:
                return await asyncio.to_thread(self._run, text)
            except PipelineError:
                raise
            except Exception as exc:
                log.exception("Échec de la traduction locale")
                raise PipelineError("mt_failed", str(exc)) from exc

    async def warmup(self) -> None:
        await asyncio.to_thread(self._load)


class DeepLTranslator:
    """API DeepL : très bonne qualité anglais -> français, 500 000 caractères
    gratuits par mois (environ 8 h de discours)."""

    def __init__(self, url: str, api_key: str, client: httpx.AsyncClient | None = None) -> None:
        self.url = url
        self.api_key = api_key
        self._client = client or httpx.AsyncClient()

    def supports(self, src: str, dst: str) -> bool:
        return src != dst

    async def translate(self, text: str, src: str, dst: str) -> str:
        if not text.strip():
            return ""
        try:
            response = await self._client.post(
                self.url,
                headers={"Authorization": f"DeepL-Auth-Key {self.api_key}"},
                json={
                    "text": [text],
                    "source_lang": src.upper(),
                    "target_lang": dst.upper(),
                },
            )
            response.raise_for_status()
            translated = response.json()["translations"][0]["text"]
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            log.warning("Échec de l'API DeepL : %s", exc)
            raise PipelineError("mt_failed", str(exc)) from exc
        return str(translated).strip()

    async def warmup(self) -> None:
        return None
