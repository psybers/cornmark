"""LMS token key rotation command (apps/lms/management/commands)."""

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.accounts.models import User
from apps.courses.models import Course, CourseInvite
from apps.lms import crypto
from apps.lms.models import LmsConnection


@pytest.fixture
def owner(db: None) -> User:
    return get_user_model().objects.create_user(email="rotation@example.com", password="x" * 12)


def _connection(owner: User, token: str = "canvas-token") -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.CANVAS,
        base_url="https://canvas.example.com",
        credentials_encrypted=crypto.encrypt_token(token),
    )


@pytest.mark.django_db
def test_reencrypt_rotates_ciphertext_to_newest_key(owner: User) -> None:
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=old_key):
        connection = _connection(owner)
        original = connection.credentials_encrypted

    # Deploy with both keys (new first); the command rewrites the row.
    with override_settings(LMS_TOKEN_KEY=f"{new_key},{old_key}"):
        call_command("reencrypt_lms_tokens")
        connection.refresh_from_db()
        assert connection.credentials_encrypted != original
        assert connection.key_version == 2

    # After dropping the old key the token still decrypts.
    with override_settings(LMS_TOKEN_KEY=new_key):
        assert crypto.decrypt_token(connection.credentials_encrypted) == "canvas-token"


@pytest.mark.django_db
def test_reencrypt_preserves_concurrent_credential_update(
    owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A token PATCH landing mid-rotation must not be overwritten."""
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=old_key):
        connection = _connection(owner, "old-token")

    real_decrypt = crypto.decrypt_token

    def racing_decrypt(ciphertext: str) -> str:
        # Simulate the owner update committing after our row read but
        # before our conditional write.
        LmsConnection.objects.filter(pk=connection.pk).update(credentials_encrypted=concurrent_ct)
        return real_decrypt(ciphertext)

    monkeypatch.setattr(
        "apps.lms.management.commands.reencrypt_lms_tokens.crypto.decrypt_token",
        racing_decrypt,
    )
    with override_settings(LMS_TOKEN_KEY=f"{new_key},{old_key}"):
        # The "concurrent" ciphertext an owner PATCH would have written.
        concurrent_ct = crypto.encrypt_token("newer-token")
        call_command("reencrypt_lms_tokens")

    connection.refresh_from_db()
    assert connection.credentials_encrypted == concurrent_ct
    # key_version counts rotation-command rewrites only; the preserved
    # row was not rewritten, so it stays at its initial value even
    # though the concurrent write used the new first key.
    assert connection.key_version == 1
    # The concurrent token survives intact and decrypts under the new
    # key alone; the stale "old-token" was not restored.
    with override_settings(LMS_TOKEN_KEY=new_key):
        assert crypto.decrypt_token(connection.credentials_encrypted) == "newer-token"


@pytest.mark.django_db
def test_reencrypt_leaves_undecryptable_rows_and_fails(owner: User) -> None:
    other_key = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=other_key):
        connection = _connection(owner)
        original = connection.credentials_encrypted

    with override_settings(LMS_TOKEN_KEY=Fernet.generate_key().decode()):
        with pytest.raises(CommandError):
            call_command("reencrypt_lms_tokens")
        connection.refresh_from_db()
        assert connection.credentials_encrypted == original
        assert connection.key_version == 1


@pytest.mark.django_db
def test_reencrypt_requires_configured_key(owner: User) -> None:
    with override_settings(LMS_TOKEN_KEY=""), pytest.raises(CommandError):
        call_command("reencrypt_lms_tokens")


@pytest.mark.django_db
def test_reencrypt_rotates_invite_code_ciphertext() -> None:
    """Course invite codes share the deployment Fernet key (ADR 0059), so
    the rotation command must rewrite ``token_encrypted`` too — without
    touching ``token_hash``, which lookup depends on."""
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=old_key):
        course = Course.objects.create(name="Biology 101")
        invite, token = CourseInvite.create_for_course(course=course, approval_mode="manual")
        original = invite.token_encrypted
        original_hash = invite.token_hash

    with override_settings(LMS_TOKEN_KEY=f"{new_key},{old_key}"):
        call_command("reencrypt_lms_tokens")
        invite.refresh_from_db()
        assert invite.token_encrypted != original
        assert invite.token_hash == original_hash

    with override_settings(LMS_TOKEN_KEY=new_key):
        assert crypto.decrypt_token(invite.token_encrypted or "") == token
        assert CourseInvite.lookup(token) is not None
