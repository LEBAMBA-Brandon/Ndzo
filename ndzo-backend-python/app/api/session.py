from fastapi import APIRouter, HTTPException, Request

from app.core.rate_limit import allow_request
from app.core.security import create_token

router = APIRouter()


@router.post("/session")
def create_session(request: Request) -> dict[str, str | int]:
    ip = request.client.host if request.client else "unknown"
    if not allow_request(ip):
        raise HTTPException(status_code=429, detail="Too many requests")
    token, ttl = create_token()
    return {"token": token, "expires_in": ttl}
