from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import broadcast
from app.broadcast.hub import Room
from app.main import app
from app.pipeline.base import PipelineError
from app.pipeline.orchestrator import is_hallucination, stable_text
from tests.audio import chunks, silence, tone
from tests.sockets import open_ws


@pytest.fixture()
def room() -> Room:
    # Salle neuve à chaque test : pas de pause ni de message hérités.
    fresh = Room("ndzo", "en", "fr", history_size=30, queue_size=200)
    broadcast.hub.rooms["ndzo"] = fresh
    return fresh


@pytest.fixture()
def client(room: Room) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _until(ws, kind: str) -> dict:
    """Prochain message du type voulu (les stats arrivent à tout moment)."""
    for _ in range(50):
        msg = ws.receive_json()
        if msg["type"] == kind:
            return msg
    raise AssertionError(f"aucun message {kind}")


def _speak(src, sentences: int = 1) -> None:
    for chunk in chunks((tone(1.0) + silence(1.0)) * sentences):
        src.send_bytes(chunk)


def test_regie_rejects_wrong_key(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect):
        with open_ws(client, "/ws/regie/ndzo") as ws:
            ws.send_json({"type": "auth", "key": "mauvaise"})
            assert ws.receive_json()["code"] == "invalid_key"
            ws.receive_json()


def test_regie_commands_reach_the_public(client: TestClient, room: Room) -> None:
    room.publish_caption(room.new_caption_id(), "Wrong sentence", "Phrase fausse")
    with (
        open_ws(client, "/ws/listen/ndzo") as phone,
        open_ws(client, "/ws/regie/ndzo") as regie,
    ):
        assert phone.receive_json()["type"] == "hello"
        caption = phone.receive_json()
        regie.send_json({"type": "auth", "key": "test-source-key"})
        stats = _until(regie, "stats")
        assert stats["listeners"] == 1  # la régie ne se compte pas elle-même

        regie.send_json({"type": "banner", "fr": "Pause", "en": "Break"})
        assert phone.receive_json()["banner"] == {"fr": "Pause", "en": "Break"}
        regie.send_json({"type": "delete", "id": caption["id"]})
        assert phone.receive_json() == {"v": 1, "type": "delete", "id": caption["id"]}
        regie.send_json({"type": "pause", "paused": True})
        assert phone.receive_json()["paused"] is True
        regie.send_json({"type": "clear"})
        assert phone.receive_json()["type"] == "clear"

        regie.send_json({"type": "inconnue"})
        assert _until(regie, "error")["code"] == "invalid_command"

    # Un téléphone qui arrive après voit le message, pas la phrase retirée.
    with open_ws(client, "/ws/listen/ndzo") as late:
        hello = late.receive_json()
        assert hello["banner"]["fr"] == "Pause" and hello["paused"] is True
    assert not room.history


def test_paused_room_publishes_nothing(client: TestClient, room: Room) -> None:
    room.set_paused(True)
    with client.websocket_connect("/ws/source") as src:
        src.send_json({"v": 1, "type": "start", "key": "test-source-key", "room": "ndzo"})
        assert src.receive_json()["type"] == "ready"
        _speak(src)
        src.send_text('{"type": "stop"}')
        with pytest.raises(WebSocketDisconnect):
            src.receive_json()
    assert not room.history


def test_failed_translation_keeps_english(
    client: TestClient, room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(text: str, src: str, dst: str) -> str:
        raise PipelineError("mt_failed")

    monkeypatch.setattr(broadcast.pipeline.translator, "translate", broken)
    with open_ws(client, "/ws/listen/ndzo") as phone:
        phone.receive_json()
        with client.websocket_connect("/ws/source") as src:
            src.send_json({"v": 1, "type": "start", "key": "test-source-key", "room": "ndzo"})
            _speak(src)
            assert _until(phone, "caption")["final"] is False
            last = _until(phone, "caption")
            assert last["final"] is True and last["dst"] is None
    assert room.errors == {"mt_failed": 1}


def test_clear_prevents_pending_caption_from_coming_back(room: Room) -> None:
    pending = room.new_caption_id()
    room.publish_caption(pending, "Hello", None)
    room.clear()
    assert room.publish_caption(pending, "Hello", "Bonjour") is None
    assert not room.history


def test_regie_page(client: TestClient) -> None:
    assert "Régie" in client.get("/regie/ndzo").text
    assert client.get("/regie/inconnue").status_code == 404
    # Scripts du micro : sans eux, le bouton « Démarrer le micro » ne fait rien.
    assert client.get("/static/micro.js").status_code == 200
    assert client.get("/static/micro-worklet.js").status_code == 200


@pytest.mark.parametrize("text", ["", "...", "Thanks for watching!", "(applause)", "You"])
def test_hallucinations_are_ignored(text: str) -> None:
    assert is_hallucination(text)


@pytest.mark.parametrize("text", ["Thank you all for coming.", "So we start now.", "2027"])
def test_real_sentences_are_kept(text: str) -> None:
    assert not is_hallucination(text)


def test_text_is_shown_while_the_speaker_talks(client: TestClient) -> None:
    with (
        open_ws(client, "/ws/listen/ndzo") as phone,
        client.websocket_connect("/ws/source") as src,
    ):
        src.send_json({"v": 1, "type": "start", "key": "test-source-key", "room": "ndzo"})
        for chunk in chunks(tone(2.0)):
            src.send_bytes(chunk)
        preview = _until(phone, "caption")  # reçu avant la fin de la phrase
        assert preview["final"] is False and preview["dst"]
        for chunk in chunks(silence(1.0)):
            src.send_bytes(chunk)
        final = _until(phone, "caption")
        while not final["final"]:
            final = _until(phone, "caption")
        assert final["id"] == preview["id"]


def test_preview_is_removed_when_the_sentence_is_not_understood(
    client: TestClient, room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def transcribe(pcm: bytes, lang: str, partial: bool = False) -> str:
        if not partial:
            raise PipelineError("not_understood")
        return "one two three"

    monkeypatch.setattr(broadcast.pipeline.asr, "transcribe", transcribe)
    with (
        open_ws(client, "/ws/listen/ndzo") as phone,
        client.websocket_connect("/ws/source") as src,
    ):
        src.send_json({"v": 1, "type": "start", "key": "test-source-key", "room": "ndzo"})
        _speak(src)
        preview = _until(phone, "caption")
        assert preview["src"] == "one two"
        assert _until(phone, "delete")["id"] == preview["id"]
    assert room.errors == {"not_understood": 1}
    assert not room.history


def test_stable_text_drops_the_unfinished_word() -> None:
    assert stable_text("Good morning, ladies and gent.") == "Good morning, ladies and"
    assert stable_text("Hello.") == "Hello"
