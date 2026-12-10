import base64
import hashlib
import hmac
import secrets
import time

from app.config import settings


def _get_signing_key() -> bytes:
    secret = getattr(settings, "secret_key", None) or getattr(settings, "app_secret_key", None)
    if isinstance(secret, bytes) and secret:
        return secret
    if isinstance(secret, str) and secret:
        return secret.encode("utf-8")
    return b"dev-secret-key-change-in-production"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_token(ttl_seconds: int = 3600) -> tuple[str, int]:
    """
    Génère un jeton signé (payload.signature) et retourne (token, expires_at).
    """
    expires_at = int(time.time()) + ttl_seconds
    nonce = secrets.token_hex(8)
    payload_raw = f"{expires_at}:{nonce}".encode("utf-8")
    payload_b64 = _b64url_encode(payload_raw)

    signature = hmac.new(
        _get_signing_key(),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    sig_b64 = _b64url_encode(signature)

    token = f"{payload_b64}.{sig_b64}"
    return token, expires_at


def verify_token(token: str) -> bool:
    """
    Vérifie la structure, la signature HMAC et l'expiration du jeton.
    """
    if not isinstance(token, str) or "." not in token:
        return False

    parts = token.split(".")
    if len(parts) != 2:
        return False

    payload_b64, sig_b64 = parts
    if not payload_b64 or not sig_b64:
        return False

    expected_sig = hmac.new(
        _get_signing_key(),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()

    try:
        provided_sig = _b64url_decode(sig_b64)
        payload_raw = _b64url_decode(payload_b64)
    except Exception:
        return False

    if not hmac.compare_digest(expected_sig, provided_sig):
        return False

    try:
        expires_str, _nonce = payload_raw.decode("utf-8").split(":", 1)
        expires_at = int(expires_str)
    except Exception:
        return False

    return int(time.time()) <= expires_at
