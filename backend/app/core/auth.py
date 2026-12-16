import base64
import hashlib
import hmac
import ipaddress
import json
import time
from urllib.parse import urlparse

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.google_drive import ConnectionStatus, GoogleConnection

SESSION_COOKIE_NAME = "facefinder_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days


def _get_signing_key() -> bytes:
    settings = get_settings()
    raw = (settings.token_encryption_key or settings.google_client_secret or "dev-insecure-fallback").encode(
        "utf-8"
    )
    return hashlib.sha256(b"facefinder-session-v1:" + raw).digest()


def create_session_token(connection_id: int, google_sub: str) -> str:
    """Create an HMAC-SHA256 signed session token (contains no OAuth tokens)."""
    payload = {
        "cid": connection_id,
        "sub": google_sub,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode(
        "ascii"
    )
    sig = hmac.new(_get_signing_key(), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def verify_session_token(token: str) -> dict | None:
    """Verify HMAC signature and expiration of a session token."""
    try:
        encoded, sig = token.split(".", 1)
    except ValueError:
        return None
    expected_sig = hmac.new(_get_signing_key(), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def get_optional_connection(
    db: Session = Depends(get_db),
    session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> GoogleConnection | None:
    """Resolve the authenticated user's GoogleConnection from the signed HttpOnly cookie."""
    if not session_token:
        return None
    payload = verify_session_token(session_token)
    if not payload:
        return None
    conn = db.execute(
        select(GoogleConnection).where(
            GoogleConnection.id == payload.get("cid"),
            GoogleConnection.google_sub == payload.get("sub"),
        )
    ).scalar_one_or_none()
    return conn


def get_current_connection(
    conn: GoogleConnection | None = Depends(get_optional_connection),
) -> GoogleConnection:
    """Require an authenticated, non-disconnected GoogleConnection."""
    if conn is None or conn.status == ConnectionStatus.DISCONNECTED.value:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please connect your Google Drive account.",
        )
    return conn


def _is_dev_lan_origin(origin: str) -> bool:
    """Allow local/private Wi-Fi LAN frontend origins on dev ports during local development."""
    settings = get_settings()
    if settings.app_env != "development":
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    if parsed.hostname in {"localhost", "127.0.0.1"}:
        return parsed.port in {3000, 3001, None}
    try:
        ip = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        return False
    return ip.is_private and parsed.port in {3000, 3001}


def verify_csrf_origin(request: Request) -> None:
    """Verify Origin header on state-changing requests matches configured CORS origins."""
    origin = request.headers.get("origin")
    if not origin:
        return
    normalized = origin.rstrip("/")
    allowed = {o.rstrip("/") for o in get_settings().cors_origin_list}
    if normalized not in allowed and not _is_dev_lan_origin(normalized):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-origin request blocked by CSRF policy.",
        )
