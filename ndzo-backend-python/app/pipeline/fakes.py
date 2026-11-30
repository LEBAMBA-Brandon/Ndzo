from collections.abc import AsyncIterator


class FakeTranscriber:
    async def transcribe(self, pcm: bytes, lang: str) -> str:
        return f"(test) {len(pcm)} octets reçus"


class FakeTranslator:
    async def translate(self, text: str, src: str, dst: str) -> str:
        return f"[{src}->{dst}] {text}"


class FakeSynthesizer:
    async def synthesize(self, text: str, lang: str) -> AsyncIterator[bytes]:
        yield b"\x00" * 3200  # 100 ms de silence PCM 16 kHz 16 bits
