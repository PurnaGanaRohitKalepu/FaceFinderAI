from urllib.parse import urlencode
import httpx

from app.core.config import get_settings
from app.models.google_drive import ConnectionStatus

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class GoogleOAuthError(RuntimeError):
    """Raised when Google OAuth configuration or token exchange fails."""


class GoogleCredentialsError(RuntimeError):
    """Raised when stored credentials are revoked, expired, or invalid."""

    def __init__(self, status: ConnectionStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def ensure_google_oauth_configured() -> None:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise GoogleOAuthError(
            "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be configured."
        )


def build_authorization_url(state: str) -> str:
    """Build Google OAuth 2.0 authorization URL requesting read-only Drive scope."""
    ensure_google_oauth_configured()
    settings = get_settings()
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": " ".join(settings.google_oauth_scopes),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_code_for_tokens(code: str) -> dict:
    """Exchange an authorization code for OAuth tokens server-side."""
    ensure_google_oauth_configured()
    settings = get_settings()
    with httpx.Client(timeout=15.0) as client:
        response = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            },
        )
    if response.status_code != 200:
        raise GoogleOAuthError(
            f"Token exchange failed ({response.status_code}): {response.text}"
        )
    return response.json()


def fetch_userinfo(access_token: str) -> dict:
    """Fetch authenticated Google user's profile (sub and email)."""
    with httpx.Client(timeout=15.0) as client:
        response = client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if response.status_code != 200:
        raise GoogleOAuthError(
            f"Failed to fetch Google userinfo ({response.status_code})."
        )
    return response.json()


def refresh_access_token(refresh_token: str) -> str:
    """Refresh an access token using a decrypted refresh token."""
    ensure_google_oauth_configured()
    settings = get_settings()
    with httpx.Client(timeout=15.0) as client:
        response = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )

    if response.status_code != 200:
        try:
            payload = response.json()
        except Exception:
            payload = {}
        error_code = payload.get("error", "")
        error_desc = payload.get("error_description", response.text)
        if error_code == "invalid_grant":
            raise GoogleCredentialsError(
                ConnectionStatus.REVOKED,
                f"Google credentials revoked or expired: {error_desc}",
            )
        raise GoogleCredentialsError(
            ConnectionStatus.EXPIRED,
            f"Failed to refresh Google access token ({response.status_code}): {error_desc}",
        )

    access_token = response.json().get("access_token")
    if not access_token:
        raise GoogleCredentialsError(
            ConnectionStatus.EXPIRED,
            "Google token endpoint did not return an access_token.",
        )
    return access_token


def revoke_token(token: str) -> None:
    """Best-effort revocation of a Google OAuth token."""
    if not token:
        return
    try:
        with httpx.Client(timeout=10.0) as client:
            client.post(GOOGLE_REVOKE_URL, params={"token": token})
    except Exception:
        pass
