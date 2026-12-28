from collections.abc import AsyncIterator
from typing import Protocol


class PipelineError(Exception):
    """Échec d'un moteur (modèle absent, API injoignable...).

    `code` part tel quel au client dans un message d'erreur : il ne doit
    contenir aucun détail interne (clé, chemin, trace).
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


class Transcriber(Protocol):
    async def transcribe(self, pcm: bytes, lang: str) -> str: ...

    async def warmup(self) -> None: ...


class Translator(Protocol):
    def supports(self, src: str, dst: str) -> bool: ...

    async def translate(self, text: str, src: str, dst: str) -> str: ...

    async def warmup(self) -> None: ...


class Synthesizer(Protocol):
    def synthesize(self, text: str, lang: str) -> AsyncIterator[bytes]: ...
