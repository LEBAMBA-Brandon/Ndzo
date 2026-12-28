import numpy as np

from ndzo_capture.audio import (
    CHUNK_BYTES,
    Chunker,
    convert,
    level_advice,
    level_dbfs,
    meter,
    peak_dbfs,
    pick_channel,
    resample,
)


def _stereo(left: int, right: int, frames: int = 4800) -> np.ndarray:
    block = np.zeros((frames, 2), dtype=np.int16)
    block[:, 0], block[:, 1] = left, right
    return block


def test_pick_channel() -> None:
    block = _stereo(1000, -3000)
    assert pick_channel(block, "left")[0] == 1000
    assert pick_channel(block, "right")[0] == -3000
    assert pick_channel(block, "mix")[0] == -1000


def test_resample_48k_to_16k_and_44k() -> None:
    assert resample(np.ones(4800, dtype=np.float32), 48000).size == 1600
    assert resample(np.ones(4410, dtype=np.float32), 44100).size == 1600
    assert resample(np.ones(1600, dtype=np.float32), 16000).size == 1600


def test_convert_gives_100ms_of_pcm16_from_48k_stereo() -> None:
    pcm = convert(_stereo(20000, 0), 48000, "left", gain=2.0)
    assert len(pcm) == CHUNK_BYTES
    assert np.frombuffer(pcm, dtype="<i2")[0] == 32767  # gain borné, pas de débordement


def test_levels_and_advice() -> None:
    silence = b"\x00\x00" * 1600
    loud = np.full(1600, 32767, dtype="<i2").tobytes()
    assert level_dbfs(silence) == -90.0
    assert peak_dbfs(loud) > -0.1
    assert "SATURATION" in (level_advice(level_dbfs(loud), peak_dbfs(loud)) or "")
    assert "pas de son" in (level_advice(-70, -60) or "")
    assert level_advice(-25, -8) is None
    assert meter(0.0, width=10) == "▮" * 10 and meter(-90, width=10) == "▯" * 10


def test_chunker() -> None:
    chunker = Chunker(4)
    assert chunker.push(b"abc") == []
    assert chunker.push(b"defghi") == [b"abcd", b"efgh"]
