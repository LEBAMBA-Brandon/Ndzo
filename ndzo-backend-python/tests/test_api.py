import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import settings
from app.core.security import create_token, verify_token
from app.main import app

client = TestClient(app)


def _start(token: str) -> dict:
    return {"v": 1, "type": "start", "token": token, "src_lang": "fr", "dst_lang": "en"}


def _token() -> str:
    return client.post("/session").json()["token"]


def test_health() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_token_valid_and_tampered() -> None:
    token, _ = create_token()
    assert verify_token(token)
    assert not verify_token(token + "x")
    assert not verify_token("nimporte.quoi")


def test_ws_roundtrip() -> None:
    with client.websocket_connect("/ws/translate") as ws:
        ws.send_json(_start(_token()))
        ws.send_bytes(b"\x00" * 3200)
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["type"] == "translation"
        assert len(ws.receive_bytes()) == 3200


def test_ws_rejects_bad_token() -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/translate") as ws:
            ws.send_json(_start("mauvais.jeton.x"))
            assert ws.receive_json()["type"] == "error"
            ws.receive_json()


def test_ws_rejects_big_chunk() -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/translate") as ws:
            ws.send_json(_start(_token()))
            ws.send_bytes(b"\x00" * (settings.max_chunk_bytes + 1))
            ws.receive_bytes()
