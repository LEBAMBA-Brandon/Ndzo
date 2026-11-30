from fastapi import FastAPI

from app.api import health, session, ws

app = FastAPI(title="Ndzo API", docs_url=None, redoc_url=None)
app.include_router(health.router)
app.include_router(session.router)
app.include_router(ws.router)
