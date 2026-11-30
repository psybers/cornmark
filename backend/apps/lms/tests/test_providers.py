"""Provider registry tests: spec registry, credential rules, demo policy.

Covers the abstraction seam added for multi-LMS support: registry keys
must match ``LmsConnection.Provider`` choices, ``provider_choices``
exposes only non-sensitive metadata, credential-less providers still
get base-URL normalization, and demo-mode refusal applies uniformly to
create *and* update for live providers.
"""

from collections.abc import Iterator

import pytest
from django.test import override_settings
from rest_framework import exceptions

from apps.accounts.models import User
from apps.lms import services
from apps.lms.fake import FakeLMSAdapter
from apps.lms.models import LmsConnection
from apps.lms.providers import PROVIDERS, ProviderSpec, get_provider, provider_choices


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


def test_registry_keys_match_model_choices() -> None:
    assert set(PROVIDERS) == set(LmsConnection.Provider.values)


def test_get_provider_unknown_raises_keyerror() -> None:
    with pytest.raises(KeyError):
        get_provider("not-a-provider")


def test_provider_choices_are_non_sensitive() -> None:
    choices = provider_choices()
    # Only user-connectable providers are exposed; platform-managed
    # providers like LTI are excluded (ADR 0095).
    expected = {
        key
        for key, spec in PROVIDERS.items()
        if spec.user_connectable
    }
    assert {c["key"] for c in choices} == expected
    assert "lti" not in {c["key"] for c in choices}
    for choice in choices:
        assert set(choice) == {
            "key",
            "name",
            "credential",
            "demo_allowed",
            "default_base_url",
        }


@pytest.mark.django_db
def test_credential_less_provider_base_url_is_normalized(owner: User) -> None:
    """A credential-less provider's validate_base_url applies on create —
    spec policies are not token-provider-only."""
    spec = ProviderSpec(
        key="testprov",
        name="TestProv",
        credential="none",
        demo_allowed=True,
        validate_base_url=lambda url: f"normalized:{url.strip()}",
        default_base_url=None,
        build_adapter=lambda **kwargs: FakeLMSAdapter(connection_id=kwargs["connection_id"]),
    )
    PROVIDERS["testprov"] = spec
    try:
        connection = services.create_connection(
            owner=owner, provider="testprov", base_url="  https://x.example  "
        )
    finally:
        del PROVIDERS["testprov"]
    assert connection.base_url == "normalized:https://x.example"


@pytest.mark.django_db
def test_live_provider_update_refused_in_demo_mode(owner: User) -> None:
    """PATCH re-verifies synchronously; that would contact the live LMS,
    so updates are refused under DEMO_MODE just like creates."""
    connection = LmsConnection.objects.create(
        owner=owner,
        provider="canvas",
        base_url="https://canvas.example.edu",
        status=LmsConnection.Status.ACTIVE,
    )
    with (
        override_settings(DEMO_MODE=True),
        pytest.raises(exceptions.ValidationError, match="demo mode"),
    ):
        services.update_connection(connection, token="new-token")
    connection.refresh_from_db()
    assert connection.status == LmsConnection.Status.ACTIVE


@pytest.mark.django_db
def test_demo_allowed_provider_update_works_in_demo_mode(owner: User) -> None:
    connection = LmsConnection.objects.create(
        owner=owner,
        provider="fake",
        base_url="fake://a",
        status=LmsConnection.Status.ACTIVE,
    )
    with override_settings(DEMO_MODE=True):
        services.update_connection(connection, base_url="fake://b")
    connection.refresh_from_db()
    assert connection.base_url == "fake://b"


@pytest.fixture(autouse=True)
def _clean_providers() -> Iterator[None]:
    """Guard against leaked registry mutations between tests."""
    keys = set(PROVIDERS)
    yield
    for key in set(PROVIDERS) - keys:
        del PROVIDERS[key]
