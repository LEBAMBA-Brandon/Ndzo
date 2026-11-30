from collections.abc import AsyncIterator
from typing import Protocol


class Transcriber(Protocol):
    async def transcribe(self, pcm: bytes, lang: str) -> str: ...


class Translator(Protocol):
    async def translate(self, text: str, src: str, dst: str) -> str: ...


class Synthesizer(Protocol):
    def synthesize(self, text: str, lang: str) -> AsyncIterator[bytes]: ...
