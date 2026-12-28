import base64
import hashlib
import hmac
import secrets
import time

from app.config import settings


def _get_signing_key() -> bytes:
    # APP_SECRET est obligatoire (Settings refuse de démarrer sans) : aucune
    # clé de secours, sinon n'importe qui pourrait fabriquer des jetons.
    return settings.app_secret.encode("utf-8")


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_token(ttl_seconds: int | None = None) -> tuple[str, int]:
    """
    Génère un jeton signé (payload.signature) et retourne (token, durée de validité en s).
    """
    if ttl_seconds is None:
        ttl_seconds = settings.token_ttl_seconds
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
    return token, ttl_seconds


def verify_token(token: str) -> bool:
    """
    Vérifie la structure, la signature HMAC et l'expiration du jeton.
    """
    if not isinstance(token, str) or "." not in token or not token.isascii():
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
