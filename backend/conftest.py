"""Shared pytest fixtures."""

from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.cache import cache


@pytest.fixture(autouse=True, scope="session")
def _secret_encryption_key() -> Iterator[None]:
    """Ensure a Fernet key for tests that encrypt stored secrets.

    ``apps.lms.crypto`` reads ``settings.LMS_TOKEN_KEY`` at call time;
    CI does not set ``CORNMARK_LMS_TOKEN_KEY``, so provide a throwaway
    session key when the environment leaves it blank. Tests needing a
    specific key still use ``override_settings``.
    """
    if not settings.LMS_TOKEN_KEY:
        settings.LMS_TOKEN_KEY = Fernet.generate_key().decode()
    yield


@pytest.fixture(autouse=True)
def _clear_caches() -> Iterator[None]:
    """Isolate throttle/session caches between tests.

    The login throttle is keyed by IP in the default cache; without clearing,
    logins across tests accumulate and trips the 10/min limit.
    """
    cache.clear()
    yield
    cache.clear()
