"""Shared pytest fixtures."""

from collections.abc import Iterator

import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def _clear_caches() -> Iterator[None]:
    """Isolate throttle/session caches between tests.

    The login throttle is keyed by IP in the default cache; without clearing,
    logins across tests accumulate and trips the 10/min limit.
    """
    cache.clear()
    yield
    cache.clear()
