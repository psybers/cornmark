"""Server-side encryption for LMS provider tokens (PLAN.md §4).

Tokens are encrypted with Fernet (AES-128-CBC + HMAC) before they touch
the database and are never serialized by the API. The key comes from
``settings.LMS_TOKEN_KEY`` (``GRADELY_LMS_TOKEN_KEY``). ``key_version``
on the connection is incremented by the ``reencrypt_lms_tokens``
rotation command as an operational rewrite counter; decryption always
tries every configured key, so the field is not a decryption input.

``GRADELY_LMS_TOKEN_KEY`` accepts a comma-separated list of Fernet keys:
the first key encrypts new ciphertexts and every listed key can decrypt,
which is what makes rotation possible without downtime. The procedure
(development docs) is: prepend the new key, deploy, run
``manage.py reencrypt_lms_tokens`` to rewrite stored ciphertexts under
the new key, then drop the old key from the list.
"""

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings


class LMSCredentialError(Exception):
    """Token encryption/decryption failed (missing key or bad ciphertext)."""


def _fernet() -> MultiFernet:
    raw = settings.LMS_TOKEN_KEY
    keys = [part.strip() for part in raw.split(",") if part.strip()]
    if not keys:
        raise LMSCredentialError(
            "GRADELY_LMS_TOKEN_KEY is not configured; cannot handle LMS credentials."
        )
    try:
        return MultiFernet([Fernet(key.encode()) for key in keys])
    except (ValueError, TypeError) as exc:
        raise LMSCredentialError("GRADELY_LMS_TOKEN_KEY is not a valid Fernet key.") from exc


def encrypt_token(plaintext: str) -> str:
    """Encrypt a provider token for storage. Returns the ciphertext."""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    """Decrypt a stored provider token. Raises LMSCredentialError on failure."""
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise LMSCredentialError("Stored LMS credential could not be decrypted.") from exc
