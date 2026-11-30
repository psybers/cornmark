"""Provider registry: per-provider connection rules and adapter factories.

``LmsConnection.provider`` selects a ``ProviderSpec`` here; connection
lifecycle code (``services.py``, ``registry.py``) never branches on
provider keys. Adding an LMS provider means registering a spec (plus a
``LmsConnection.Provider`` choice and an ``LMSAdapter`` implementation)
— no shared-code edits.

Credential kinds: ``token`` providers store an encrypted bearer token in
``credentials_encrypted`` and are verified synchronously at connect
time; ``none`` providers (the offline fake today, LTI deployments
later) take no per-user credential. LTI-style platform credentials are
a separate concern tracked by the multi-LMS ADR — the encrypted
credential blob is opaque to this layer either way.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from apps.lms.adapter import LMSAdapter

# How a provider authenticates at connect time. ``token`` stores an
# encrypted bearer token in ``credentials_encrypted``; ``none`` takes no
# per-user credential. Future kinds (e.g. LTI key material) extend this.
CredentialKind = Literal["token", "none"]


@dataclass(frozen=True)
class ProviderSpec:
    """Everything connection management needs to know about a provider."""

    key: str
    # Human-readable provider name used in validation messages.
    name: str
    credential: CredentialKind
    # Whether the provider may be used while ``DEMO_MODE`` is on. Live
    # network providers are refused in demo mode so a demo deployment
    # can never contact a real LMS.
    demo_allowed: bool
    # Optional base-URL policy applied at connect/update; ``None``
    # stores the stripped value as given.
    validate_base_url: Callable[[str], str] | None
    # Suggested base URL for credential-less providers (e.g. the fake's
    # ``fake://offline``); ``None`` means the user must supply one.
    default_base_url: str | None
    # Build an adapter for a connection. ``credential`` is the decrypted
    # token for ``token`` providers and ``None`` otherwise.
    build_adapter: Callable[..., LMSAdapter]


def _build_canvas(*, connection_id: str, base_url: str, credential: str | None) -> LMSAdapter:
    from apps.lms.canvas import CanvasAdapter

    assert credential is not None  # token providers always pass one
    return CanvasAdapter(connection_id=connection_id, base_url=base_url, token=credential)


def _build_fake(*, connection_id: str, base_url: str, credential: str | None) -> LMSAdapter:
    from apps.lms.fake import FakeLMSAdapter

    return FakeLMSAdapter(connection_id=connection_id)


def _validate_canvas_base_url(base_url: str) -> str:
    from apps.lms.canvas import validate_base_url

    return validate_base_url(base_url)


PROVIDERS: dict[str, ProviderSpec] = {
    "canvas": ProviderSpec(
        key="canvas",
        name="Canvas",
        credential="token",
        demo_allowed=False,
        validate_base_url=_validate_canvas_base_url,
        default_base_url=None,
        build_adapter=_build_canvas,
    ),
    "fake": ProviderSpec(
        key="fake",
        name="offline fake",
        credential="none",
        demo_allowed=True,
        validate_base_url=None,
        default_base_url="fake://offline",
        build_adapter=_build_fake,
    ),
}


def get_provider(key: str) -> ProviderSpec:
    """Return the spec for ``key`` or raise ``KeyError``."""
    return PROVIDERS[key]


def provider_choices() -> list[dict[str, object]]:
    """Public, non-sensitive provider metadata for API clients.

    Lets the frontend render the connect form from the registry instead
    of hard-coding provider keys. Credential material is never exposed.
    """
    return [
        {
            "key": spec.key,
            "name": spec.name,
            "credential": spec.credential,
            "demo_allowed": spec.demo_allowed,
            "default_base_url": spec.default_base_url,
        }
        for spec in PROVIDERS.values()
    ]
