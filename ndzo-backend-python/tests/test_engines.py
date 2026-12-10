"""Moteurs testés sans modèle ni réseau : httpx.MockTransport remplace les
API, de faux objets remplacent CTranslate2 (équivalent de mocktail)."""

import asyncio
import json
import wave
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.pipeline.asr import ApiTranscriber, pcm_to_wav
from app.pipeline.base import PipelineError
from app.pipeline.fakes import FakeTranscriber, FakeTranslator, NoSynthesizer
from app.pipeline.orchestrator import Pipeline, build_pipeline
from app.pipeline.translate import DeepLTranslator, LocalOpusTranslator
from tests.audio import tone


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


def test_pcm_to_wav_header() -> None:
    with wave.open(BytesIO(pcm_to_wav(tone(0.5))), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getnframes()) == (16000, 1, 8000)


def test_api_transcriber_sends_wav_and_reads_text() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = request.content.decode("latin-1")
        return httpx.Response(200, json={"text": " Hello everyone. "})

    asr = ApiTranscriber(
        "https://asr.test/v1", "k", "whisper-1", _client(httpx.MockTransport(handler))
    )
    assert asyncio.run(asr.transcribe(tone(0.5), "en")) == "Hello everyone."
    assert seen["auth"] == "Bearer k"
    assert 'name="language"' in seen["body"] and "RIFF" in seen["body"]


def test_api_transcriber_maps_http_error() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(503))
    asr = ApiTranscriber("https://asr.test/v1", "k", "m", _client(transport))
    with pytest.raises(PipelineError) as err:
        asyncio.run(asr.transcribe(tone(0.5), "en"))
    assert err.value.code == "asr_failed"


def test_deepl_translator() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body == {"text": ["Good morning"], "source_lang": "EN", "target_lang": "FR"}
        assert request.headers["Authorization"] == "DeepL-Auth-Key k"
        return httpx.Response(200, json={"translations": [{"text": "Bonjour"}]})

    mt = DeepLTranslator("https://deepl.test", "k", _client(httpx.MockTransport(handler)))
    assert asyncio.run(mt.translate("Good morning", "en", "fr")) == "Bonjour"


def test_deepl_bad_payload_is_pipeline_error() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"oops": 1}))
    mt = DeepLTranslator("https://deepl.test", "k", _client(transport))
    with pytest.raises(PipelineError):
        asyncio.run(mt.translate("Hi", "en", "fr"))


class _FakeSpm:
    def encode(self, text: str, out_type: type) -> list[str]:
        return text.split()

    def decode(self, pieces: list[str]) -> str:
        return " ".join(pieces)


class _FakeCt2:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def translate_batch(self, batch: list[list[str]], beam_size: int) -> list[SimpleNamespace]:
        self.calls.append(batch[0])
        return [SimpleNamespace(hypotheses=[["Bonjour", "à", "tous", "</s>"]])]


def test_local_opus_translator_with_fakes() -> None:
    mt = LocalOpusTranslator("/inexistant", "en", "fr", beam_size=2, cpu_threads=1)
    ct2 = _FakeCt2()
    mt._translator, mt._sp_src, mt._sp_tgt = ct2, _FakeSpm(), _FakeSpm()
    assert asyncio.run(mt.translate("Hello everyone", "en", "fr")) == "Bonjour à tous"
    assert ct2.calls == [["Hello", "everyone", "</s>"]]  # fin de phrase Marian ajoutée


def test_local_opus_translator_rejects_other_pair_and_missing_model(tmp_path: Path) -> None:
    mt = LocalOpusTranslator(str(tmp_path), "en", "fr", beam_size=2, cpu_threads=1)
    assert not mt.supports("fr", "en")
    with pytest.raises(PipelineError) as err:
        asyncio.run(mt.translate("Hi", "en", "fr"))
    assert err.value.code == "mt_unavailable"


class _BrokenTranslator(FakeTranslator):
    async def translate(self, text: str, src: str, dst: str) -> str:
        raise PipelineError("mt_failed")


def test_pipeline_turns_engine_failure_into_error_message() -> None:
    pipe = Pipeline(FakeTranscriber(), _BrokenTranslator(), NoSynthesizer(), Settings())

    async def collect() -> list[object]:
        return [out async for out in pipe.process(tone(0.5), "en", "fr")]

    out = asyncio.run(collect())
    assert [m["type"] for m in out if isinstance(m, dict)] == ["transcript", "error"]
    assert out[-1] == {"v": 1, "type": "error", "code": "mt_failed"}


def test_build_pipeline_requires_api_keys() -> None:
    with pytest.raises(RuntimeError, match="DEEPL_API_KEY"):
        build_pipeline(Settings(mt_engine="deepl"))
    pipe = build_pipeline(Settings(mt_engine="deepl", deepl_api_key=SecretStr("k")))
    assert isinstance(pipe.translator, DeepLTranslator)
