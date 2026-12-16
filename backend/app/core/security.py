from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class TokenEncryptionError(RuntimeError):
    """Raised when token encryption/decryption fails or key is misconfigured."""


def _get_fernet() -> Fernet:
    settings = get_settings()
    key = settings.token_encryption_key.strip()
    if not key:
        raise TokenEncryptionError(
            "TOKEN_ENCRYPTION_KEY is not configured. Generate one with Fernet.generate_key()."
        )
    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise TokenEncryptionError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def encrypt_token(plaintext_token: str) -> str:
    """Encrypt an OAuth token before storing it in PostgreSQL."""
    if not plaintext_token:
        raise TokenEncryptionError("Cannot encrypt an empty token.")
    fernet = _get_fernet()
    return fernet.encrypt(plaintext_token.encode("utf-8")).decode("utf-8")


def decrypt_token(ciphertext_token: str) -> str:
    """Decrypt a stored OAuth token."""
    if not ciphertext_token:
        raise TokenEncryptionError("Cannot decrypt an empty token.")
    fernet = _get_fernet()
    try:
        return fernet.decrypt(ciphertext_token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise TokenEncryptionError("Stored OAuth token could not be decrypted.") from exc
