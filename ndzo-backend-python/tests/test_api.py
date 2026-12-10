import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import ws as ws_module
from app.config import settings
from app.core.security import create_token, verify_token
from app.main import app
from tests.audio import chunks, silence, tone

client = TestClient(app)


def _start(token: str) -> dict:
    return {"v": 1, "type": "start", "token": token, "src_lang": "en", "dst_lang": "fr"}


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


def test_ws_roundtrip_one_sentence() -> None:
    # 1 s de « parole » puis 1 s de silence : une phrase complète.
    with client.websocket_connect("/ws/translate") as ws:
        ws.send_json(_start(_token()))
        for chunk in chunks(tone(1.0) + silence(1.0)):
            ws.send_bytes(chunk)
        transcript = ws.receive_json()
        assert transcript["type"] == "transcript"
        translation = ws.receive_json()
        assert translation["type"] == "translation"
        assert translation["text"].startswith("[en->fr]")


def test_ws_stop_flushes_last_sentence() -> None:
    # Pas de silence final : c'est le message stop qui libère la phrase.
    with client.websocket_connect("/ws/translate") as ws:
        ws.send_json(_start(_token()))
        for chunk in chunks(tone(1.0)):
            ws.send_bytes(chunk)
        ws.send_text('{"type": "stop"}')
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["type"] == "translation"


def test_ws_silence_produces_nothing() -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/translate") as ws:
            ws.send_json(_start(_token()))
            for chunk in chunks(silence(2.0)):
                ws.send_bytes(chunk)
            ws.send_text('{"type": "stop"}')
            ws.receive_json()  # rien à recevoir : la session se ferme


def test_ws_rejects_unsupported_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_module.pipeline.translator, "supports", lambda s, d: False)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/translate") as ws:
            ws.send_json(_start(_token()))
            assert ws.receive_json() == {"v": 1, "type": "error", "code": "unsupported_language"}
            ws.receive_json()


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


def test_token_is_signed_with_app_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    token, ttl = create_token()
    assert ttl == settings.token_ttl_seconds
    # Un autre secret doit invalider le jeton : la clé n'est pas codée en dur.
    monkeypatch.setattr(settings, "app_secret", "un-autre-secret")
    assert not verify_token(token)


def test_token_rejects_non_ascii() -> None:
    assert not verify_token("é.é")
