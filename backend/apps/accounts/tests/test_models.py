"""Custom user model tests: normalized unique email, no global roles."""

import pytest
from django.contrib.auth import authenticate
from django.db import IntegrityError

from apps.accounts.models import User


@pytest.mark.django_db
def test_create_user_normalizes_email() -> None:
    user = User.objects.create_user(email="  Instructor@Example.COM ", password="pw")
    assert user.email == "instructor@example.com"
    assert user.is_active
    assert not user.is_staff
    assert not user.is_superuser


@pytest.mark.django_db
def test_whitespace_only_email_is_rejected() -> None:
    for blank in ("", "   ", " \t\n "):
        with pytest.raises(ValueError, match="email address must be set"):
            User.objects.create_user(email=blank, password="pw")
    assert User.objects.count() == 0


@pytest.mark.django_db
def test_email_is_unique_after_normalization() -> None:
    User.objects.create_user(email="dup@example.com", password="pw")
    with pytest.raises(IntegrityError):
        User.objects.create_user(email="DUP@example.com", password="pw")


@pytest.mark.django_db
def test_superuser_requires_email_and_flags() -> None:
    admin = User.objects.create_superuser(email="root@example.com", password="pw")
    assert admin.is_staff and admin.is_superuser
    with pytest.raises(ValueError):
        User.objects.create_superuser(email="bad@example.com", password="pw", is_staff=False)


@pytest.mark.django_db
def test_email_authentication_and_optional_username() -> None:
    User.objects.create_user(email="ta@example.com", password="secret-pw")
    assert User.objects.get().username == ""
    user = authenticate(username="ta@example.com", password="secret-pw")
    assert user is not None and user.email == "ta@example.com"
    assert authenticate(username="ta@example.com", password="wrong") is None
