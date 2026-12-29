import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import broadcast
from app.main import app
from tests.audio import chunks, silence, tone
from tests.sockets import open_ws


@pytest.fixture()
def client() -> Iterator[TestClient]:
    # « with » : une seule boucle asyncio pour toutes les connexions, comme en
    # production (la source et les auditeurs partagent la même salle).
    with TestClient(app) as c:
        yield c
    room = broadcast.hub.get("ndzo")
    assert room is not None
    room.history.clear()
    room.listeners.clear()


def _start(key: str = "test-source-key", room: str = "ndzo") -> dict:
    return {"v": 1, "type": "start", "key": key, "room": room}


def test_source_rejects_wrong_key(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/source") as src:
            src.send_json(_start(key="mauvaise"))
            assert src.receive_json() == {"v": 1, "type": "error", "code": "invalid_key"}
            src.receive_json()


def test_source_rejects_unknown_room(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/source") as src:
            src.send_json(_start(room="inconnue"))
            assert src.receive_json()["code"] == "unknown_room"
            src.receive_json()


def test_listener_rejects_unknown_room(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/listen/inconnue") as ws:
            ws.receive_json()


def test_one_source_many_listeners(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # Sans aperçu en direct (testé dans test_regie.py), l'ordre est fixe.
    monkeypatch.setattr(broadcast.settings, "partial_captions", False)
    with (
        open_ws(client, "/ws/listen/ndzo") as phone_a,
        open_ws(client, "/ws/listen/ndzo") as phone_b,
    ):
        for phone in (phone_a, phone_b):
            hello = phone.receive_json()
            assert hello["type"] == "hello" and hello["dst_lang"] == "fr"

        with client.websocket_connect("/ws/source") as src:
            src.send_json(_start())
            assert src.receive_json()["type"] == "ready"
            for chunk in chunks(tone(1.0) + silence(1.0)):
                src.send_bytes(chunk)

            for phone in (phone_a, phone_b):
                assert phone.receive_json() == {
                    "v": 1,
                    "type": "status",
                    "live": True,
                    "paused": False,
                }
                first = phone.receive_json()
                assert first["type"] == "caption" and first["dst"] is None
                final = phone.receive_json()
                assert final["id"] == first["id"] and final["final"] is True
                assert final["dst"].startswith("[en->fr]")
                assert final["latency_ms"] >= 0

            # La régie reçoit une copie des sous-titres.
            assert src.receive_json()["type"] == "caption"
            assert src.receive_json()["final"] is True
            src.send_text('{"type": "stop"}')

        assert phone_a.receive_json() == {
            "v": 1,
            "type": "status",
            "live": False,
            "paused": False,
        }

        # Un téléphone qui arrive en retard récupère la dernière phrase.
        with open_ws(client, "/ws/listen/ndzo") as late:
            assert late.receive_json()["type"] == "hello"
            assert late.receive_json()["final"] is True

        # Le départ d'un auditeur est traité par le serveur juste après la
        # fermeture : on laisse un court délai avant de compter.
        deadline = time.monotonic() + 2
        while (status := client.get("/live/ndzo/status").json())["listeners"] != 2:
            assert time.monotonic() < deadline, status
            time.sleep(0.02)
        assert status["captions"] >= 1 and status["live"] is False


def test_pages_and_qr(client: TestClient) -> None:
    page = client.get("/live/ndzo")
    assert page.status_code == 200 and "Sous-titres en direct" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/live/ndzo/affiche").status_code == 200
    qr = client.get("/live/ndzo/qr.svg")
    assert qr.headers["content-type"] == "image/svg+xml" and "<svg" in qr.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/live/inconnue").status_code == 404
    home = client.get("/", follow_redirects=False)
    assert home.headers["location"] == "/live/ndzo"
