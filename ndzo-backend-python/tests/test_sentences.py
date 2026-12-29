import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api import broadcast
from app.broadcast.backlog import Job
from app.broadcast.hub import Room
from app.broadcast.writer import CaptionWriter, Sentence, Start
from app.main import app
from app.pipeline.base import PipelineError
from app.pipeline.sentences import is_unfinished, join_text, split_tail
from tests.audio import chunks, silence, tone
from tests.sockets import open_ws


@pytest.mark.parametrize("text", ["They ended up", "It's an honor to...", "In my life,"])
def test_unfinished(text: str) -> None:
    assert is_unfinished(text)


@pytest.mark.parametrize("text", ["That is all.", "Really?", ""])
def test_finished(text: str) -> None:
    assert not is_unfinished(text)


def test_join_text() -> None:
    assert join_text("They ended up", "being rich.") == "They ended up being rich."
    assert join_text("an honor to...", "to ask you.") == "an honor to ask you."
    assert join_text("", "The end.") == "The end."
    assert join_text("It is about", "What you do.") == "It is about what you do."
    assert join_text("I live in", "Libreville.") == "I live in Libreville."


@pytest.fixture()
def room() -> Room:
    fresh = Room("ndzo", "en", "fr", history_size=30, queue_size=200)
    broadcast.hub.rooms["ndzo"] = fresh
    return fresh


@pytest.fixture()
def client(room: Room) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _run(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str | None],
    pause: float = 1.0,
) -> list[dict]:
    """Fait dire `texts` (None = incompris) et rend les phrases finales reçues."""
    pending = iter(texts)

    async def transcribe(pcm: bytes, lang: str, partial: bool = False) -> str:
        if partial:
            return "some words here"
        text = next(pending)
        if text is None:
            raise PipelineError("not_understood")
        return text

    monkeypatch.setattr(broadcast.pipeline.asr, "transcribe", transcribe)
    received = []
    with open_ws(client, "/ws/listen/ndzo") as phone:
        with client.websocket_connect("/ws/source") as src:
            src.send_json({"v": 1, "type": "start", "key": "test-source-key", "room": "ndzo"})
            for i, _ in enumerate(texts):
                for chunk in chunks(tone(1.0) + silence(pause)):
                    src.send_bytes(chunk)
                # Une phrase à la fois : évite leur regroupement en cas de retard.
                want_error = texts[i] is None
                while True:
                    msg = src.receive_json()
                    if msg["type"] == "error" and want_error:
                        break
                    if msg["type"] == "caption" and msg["final"]:
                        break
            src.send_json({"type": "stop"})
        while True:
            msg = phone.receive_json()
            if msg["type"] == "status" and not msg["live"]:
                return received
            if msg["type"] in ("caption", "delete"):
                received.append(msg)


def test_rest_of_the_sentence_replaces_the_caption(
    client: TestClient, room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(client, monkeypatch, ["They ended up", "being rich.", "Next one."])
    texts = [json.loads(m)["src"] for m in room.history.values()]
    assert texts == ["They ended up being rich.", "Next one."]


def test_start_is_kept_when_the_rest_is_not_understood(
    client: TestClient, room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = _run(client, monkeypatch, ["They ended up", None])
    assert not [m for m in received if m["type"] == "delete"]
    (message,) = room.history.values()
    caption = json.loads(message)
    assert caption["src"] == "They ended up" and caption["final"] is True


LONG = "This is a complete sentence. " * 6


def test_split_tail() -> None:
    assert split_tail("It works. Tell me if you") == ("It works.", "Tell me if you")
    assert split_tail("They ended up") == ("", "They ended up")


def test_unfinished_end_of_a_long_caption_moves_to_the_next(
    client: TestClient, room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(client, monkeypatch, [LONG + "Tell me if you", "want more."])
    captions = [json.loads(m) for m in room.history.values()]
    assert [c["src"] for c in captions] == [LONG.strip(), "Tell me if you want more."]
    assert all(c["final"] and c["dst"] for c in captions)


def test_long_caption_is_restored_when_the_rest_is_not_understood(
    client: TestClient, room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(client, monkeypatch, [LONG + "Tell me if you", None])
    (message,) = room.history.values()
    assert json.loads(message)["src"] == LONG + "Tell me if you"


def test_when_a_sentence_can_be_completed(room: Room) -> None:
    writer = CaptionWriter(room, broadcast.pipeline, send=_ignore)
    second = b"\0" * 32000
    soon, late = Job(second, 102.0, final=True), Job(second, 110.0, final=True)
    writer.last = Sentence(1, "They ended up", "Ils ont fini", ended=100.0)
    assert writer.find_start(soon) == Start("They ended up")
    assert writer.find_start(late) is None  # trop longue pause
    room.delete_caption(1)
    assert writer.find_start(soon) is None  # retirée par la régie
    writer.last = Sentence(2, "word " * 40, "mot", ended=100.0)
    assert writer.find_start(soon) is None  # une seule phrase, trop longue


async def _ignore(message: str) -> None:
    return None
