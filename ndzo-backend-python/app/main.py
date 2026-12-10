import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import broadcast, health, session, ws

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Charger les modèles au démarrage : sinon la première phrase de
    # l'orateur attendrait plusieurs secondes le chargement de Whisper.
    try:
        await ws.pipeline.warmup()
    except Exception:
        # L'API reste joignable (/health) ; chaque phrase renverra une erreur
        # claire tant que le moteur n'est pas réparé.
        log.exception("Préchargement des modèles impossible")
    yield


app = FastAPI(title="Ndzo API", docs_url=None, redoc_url=None, lifespan=lifespan)
app.include_router(health.router)
app.include_router(session.router)
app.include_router(ws.router)
app.include_router(broadcast.router)
app.mount("/static", StaticFiles(directory=broadcast.STATIC_DIR), name="static")
