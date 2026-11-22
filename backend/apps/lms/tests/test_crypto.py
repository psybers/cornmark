"""Token encryption at rest (apps/lms/crypto.py)."""

import pytest
from cryptography.fernet import Fernet
from django.test import override_settings

from apps.lms import crypto
from apps.lms.crypto import LMSCredentialError


@pytest.fixture
def fernet_key() -> str:
    return Fernet.generate_key().decode()


def test_encrypt_decrypt_roundtrip(fernet_key: str) -> None:
    with override_settings(LMS_TOKEN_KEY=fernet_key):
        ciphertext = crypto.encrypt_token("canvas-token-123")
        assert ciphertext != "canvas-token-123"
        assert crypto.decrypt_token(ciphertext) == "canvas-token-123"


def test_missing_key_refuses() -> None:
    with override_settings(LMS_TOKEN_KEY=""):
        with pytest.raises(LMSCredentialError):
            crypto.encrypt_token("x")
        with pytest.raises(LMSCredentialError):
            crypto.decrypt_token("x")


def test_invalid_key_refuses() -> None:
    with override_settings(LMS_TOKEN_KEY="not-a-fernet-key"), pytest.raises(LMSCredentialError):
        crypto.encrypt_token("x")


def test_wrong_key_cannot_decrypt(fernet_key: str) -> None:
    other = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=fernet_key):
        ciphertext = crypto.encrypt_token("secret")
    with override_settings(LMS_TOKEN_KEY=other), pytest.raises(LMSCredentialError):
        crypto.decrypt_token(ciphertext)


def test_comma_separated_keys_decrypt_but_first_encrypts() -> None:
    """Rotation support: new key first encrypts; old keys still decrypt."""
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=old_key):
        old_ciphertext = crypto.encrypt_token("legacy-token")
    with override_settings(LMS_TOKEN_KEY=f"{new_key}, {old_key}"):
        # Old ciphertext still decrypts via the second key.
        assert crypto.decrypt_token(old_ciphertext) == "legacy-token"
        # New ciphertexts are produced under the first (newest) key.
        new_ciphertext = crypto.encrypt_token("new-token")
    with override_settings(LMS_TOKEN_KEY=new_key):
        assert crypto.decrypt_token(new_ciphertext) == "new-token"
        with pytest.raises(LMSCredentialError):
            crypto.decrypt_token(old_ciphertext)
