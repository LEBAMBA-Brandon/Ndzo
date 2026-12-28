from app.pipeline.vad import Segmenter
from tests.audio import chunks, mix, noise, silence, tone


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


def test_pauses_are_heard_in_a_noisy_room() -> None:
    # Bruit de fond à 600, deux fois au-dessus du seuil minimal de 300.
    speech = tone(2.0) + silence(1.0)
    pcm = noise(4.0, 600) + mix(speech * 3, noise(9.0, 600, seed=2))
    segments = _feed_all(_segmenter(), pcm)
    # Un segment de bruit pendant les 3 s de démarrage, puis une phrase par prise.
    assert len(segments) == 4
    assert all(len(s) / 32000 < 4 for s in segments[-3:])


def test_forced_cut_falls_between_words_and_loses_nothing() -> None:
    # 3 s de voix, un creux de 90 ms (trop court pour une pause), puis 3 s.
    words = tone(3.0) + silence(0.09) + tone(3.0)
    seg = _segmenter(max_seconds=4.0)
    segments = _feed_all(seg, words)
    last = seg.flush()
    assert len(segments) == 1 and last is not None
    assert 3.0 <= len(segments[0]) / 32000 <= 3.12
    assert segments[0] + last == words


def test_soft_start_of_the_sentence_is_kept() -> None:
    # 1 s de silence, une attaque douce (sous le seuil), puis la voix.
    soft = tone(0.15, amplitude=200)
    segments = _feed_all(_segmenter(), silence(1.0) + soft + tone(1.0) + silence(1.0))
    assert len(segments) == 1
    assert soft in segments[0]
    assert len(segments[0]) / 32000 < 2.0  # pas toute la seconde de silence
