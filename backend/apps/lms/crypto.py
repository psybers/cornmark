"""Server-side encryption for LMS provider tokens (PLAN.md §4).

Tokens are encrypted with Fernet (AES-128-CBC + HMAC) before they touch
the database and are never serialized by the API. The key comes from
``settings.LMS_TOKEN_KEY`` (``GRADELY_LMS_TOKEN_KEY``); ``key_version``
on the connection records which key generation produced a ciphertext so
rotation can re-encrypt lazily.
"""

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class LMSCredentialError(Exception):
    """Token encryption/decryption failed (missing key or bad ciphertext)."""


def _fernet() -> Fernet:
    key = settings.LMS_TOKEN_KEY
    if not key:
        raise LMSCredentialError(
            "GRADELY_LMS_TOKEN_KEY is not configured; cannot handle LMS credentials."
        )
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise LMSCredentialError("GRADELY_LMS_TOKEN_KEY is not a valid Fernet key.") from exc


def encrypt_token(plaintext: str, *, key_version: int = 1) -> str:
    """Encrypt a provider token for storage. Returns the ciphertext."""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    """Decrypt a stored provider token. Raises LMSCredentialError on failure."""
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise LMSCredentialError("Stored LMS credential could not be decrypted.") from exc
