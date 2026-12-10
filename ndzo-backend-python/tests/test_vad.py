from app.pipeline.vad import Segmenter
from tests.audio import chunks, silence, tone


def _segmenter(max_seconds: float = 8.0) -> Segmenter:
    return Segmenter(
        frame_ms=30,
        energy_threshold=300,
        silence_ms=600,
        min_speech_ms=300,
        max_segment_seconds=max_seconds,
    )


def _feed_all(seg: Segmenter, pcm: bytes) -> list[bytes]:
    out: list[bytes] = []
    for chunk in chunks(pcm, 3200):
        out.extend(seg.feed(chunk))
    return out


def test_pause_closes_sentence() -> None:
    segments = _feed_all(_segmenter(), tone(1.0) + silence(1.0))
    assert len(segments) == 1
    # La phrase contient la parole et le silence de fin, pas plus.
    assert 1.0 <= len(segments[0]) / 32000 <= 1.7


def test_two_sentences() -> None:
    pcm = tone(1.0) + silence(1.0) + tone(0.8) + silence(1.0)
    assert len(_feed_all(_segmenter(), pcm)) == 2


def test_leading_silence_and_short_noise_ignored() -> None:
    pcm = silence(2.0) + tone(0.1) + silence(1.0)  # 100 ms : une toux
    assert _feed_all(_segmenter(), pcm) == []


def test_long_speech_is_cut() -> None:
    segments = _feed_all(_segmenter(max_seconds=2.0), tone(5.0))
    assert len(segments) == 2  # 2 s + 2 s, le reste attend la suite


def test_flush_returns_unfinished_sentence() -> None:
    seg = _segmenter()
    assert _feed_all(seg, tone(1.0)) == []
    assert seg.flush() is not None
    assert seg.flush() is None
