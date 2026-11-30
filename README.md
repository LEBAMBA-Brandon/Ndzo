# Ndzo

Traduction simultanée : app Flutter (`mobile/`) + API Python FastAPI (`backend/`).

- Backend : `cd backend && pip install -e ".[dev]" && uvicorn app.main:app --reload --host 0.0.0.0`
- Mobile : `cd mobile && flutter run --dart-define=API_URL=http://IP_DU_PC:8000`