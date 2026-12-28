import time
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession


@contextmanager
def open_ws(client: TestClient, path: str) -> Iterator[WebSocketTestSession]:
    """Connexion fermée proprement. Sans ce délai, TestClient annule parfois le
    serveur pendant son nettoyage et le test échoue une fois sur cinq."""
    with client.websocket_connect(path) as ws:
        yield ws
        ws.close()
        time.sleep(0.1)
