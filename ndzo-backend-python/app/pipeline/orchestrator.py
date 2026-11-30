from collections.abc import AsyncIterator
from typing import Any

from app.pipeline.base import Synthesizer, Transcriber, Translator
from app.pipeline.fakes import FakeSynthesizer, FakeTranscriber, FakeTranslator
from app.schemas.messages import transcript_message, translation_message


class Pipeline:
    def __init__(self, asr: Transcriber, translator: Translator, tts: Synthesizer) -> None:
        self.asr = asr
        self.translator = translator
        self.tts = tts

    async def process(
        self, pcm: bytes, src: str, dst: str
    ) -> AsyncIterator[dict[str, Any] | bytes]:
        text = await self.asr.transcribe(pcm, src)
        yield transcript_message(text, final=True)
        translated = await self.translator.translate(text, src, dst)
        yield translation_message(translated, final=True)
        async for chunk in self.tts.synthesize(translated, dst):
            yield chunk


def build_pipeline() -> Pipeline:
    # Plus tard : remplacer les Fake* par de vrais composants.
    return Pipeline(FakeTranscriber(), FakeTranslator(), FakeSynthesizer())
