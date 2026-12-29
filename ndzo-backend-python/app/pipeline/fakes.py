from collections.abc import AsyncIterator

from app.pipeline.vad import frame_rms


class FakeTranscriber:
    async def transcribe(self, pcm: bytes, lang: str, partial: bool = False) -> str:
        return f"(test) volume {frame_rms(pcm)}"

    async def warmup(self) -> None:
        return None


class FakeTranslator:
    def supports(self, src: str, dst: str) -> bool:
        return True

    async def translate(self, text: str, src: str, dst: str) -> str:
        return f"[{src}->{dst}] {text}"

    async def warmup(self) -> None:
        return None


class FakeSynthesizer:
    async def synthesize(self, text: str, lang: str) -> AsyncIterator[bytes]:
        yield b"\x00" * 3200  # 100 ms de silence PCM 16 kHz 16 bits


class NoSynthesizer:
    """Pas de voix : pour l'événement, seuls les sous-titres sont diffusés."""

    async def synthesize(self, text: str, lang: str) -> AsyncIterator[bytes]:
        return
        yield b""  # fait de la méthode un générateur asynchrone vide
