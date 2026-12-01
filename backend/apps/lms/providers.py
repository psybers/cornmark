"""Provider registry: per-provider connection rules and adapter factories.

``LmsConnection.provider`` selects a ``ProviderSpec`` here; connection
lifecycle code (``services.py``, ``registry.py``, ``oauth.py``) never
branches on provider keys. Adding an LMS provider means registering a
spec (plus a ``LmsConnection.Provider`` choice and an ``LMSAdapter``
implementation) — no shared-code edits.

Credential kinds: ``token`` providers store an encrypted bearer token in
``credentials_encrypted`` and are verified synchronously at connect
time; ``none`` providers (the offline fake) take no per-user credential;
``oauth2`` providers (D2L Brightspace) complete an authorization-code
flow — ``credentials_encrypted`` then holds an encrypted JSON token
bundle (access/refresh/expiry) managed by ``apps.lms.oauth``. LTI-style
platform credentials are a separate concern tracked by the multi-LMS
ADR — the encrypted credential blob is opaque to this layer either way.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from apps.lms.adapter import LMSAdapter

if TYPE_CHECKING:
    from apps.lms.models import LmsConnection

# How a provider authenticates at connect time. ``token`` stores an
# encrypted bearer token in ``credentials_encrypted``; ``none`` takes no
# per-user credential; ``oauth2`` runs an authorization-code redirect
# flow and stores an encrypted token bundle. Future kinds (e.g. LTI key
# material) extend this.
CredentialKind = Literal["token", "none", "oauth2"]


@dataclass(frozen=True)
class OAuthConfig:
    """OAuth 2.0 authorization-code settings for a provider.

    ``client_id_setting``/``client_secret_setting`` name the Django
    settings attributes holding the deployment's registered OAuth app
    credentials (one OAuth app per LMS instance, registered by an
    admin). ``scopes`` is the space-delimited scope string requested at
    authorize time — it must be a subset of the scopes declared on the
    registered app.

    Endpoints come in two shapes: ``authorize_url``/``token_url`` are
    absolute (D2L Brightspace hosts them on auth.brightspace.com), while
    ``authorize_path``/``token_path`` are resolved against the
    connection's ``base_url`` for providers whose OAuth endpoints live
    on each instance (Blackboard Learn's ``/learn/api/public`` tree).
    Exactly one of each pair must be set. ``token_auth`` selects how
    client credentials are presented at the token endpoint: ``"post"``
    (credentials in the form body, D2L) or ``"basic"`` (HTTP Basic,
    Blackboard).
    """

    scopes: str
    client_id_setting: str
    client_secret_setting: str
    authorize_url: str | None = None
    token_url: str | None = None
    authorize_path: str | None = None
    token_path: str | None = None
    token_auth: Literal["post", "basic"] = "post"

    def __post_init__(self) -> None:
        for absolute, relative in (
            (self.authorize_url, self.authorize_path),
            (self.token_url, self.token_path),
        ):
            if bool(absolute) == bool(relative):
                raise ValueError(
                    "OAuthConfig requires exactly one of each endpoint pair "
                    "(absolute URL or instance-relative path)."
                )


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
    # token (or OAuth token-bundle JSON) for credentialed providers and
    # ``None`` otherwise. ``connection`` is the persisted row when the
    # adapter may need to rewrite stored credentials (token refresh);
    # it is ``None`` for pre-persistence verification.
    build_adapter: Callable[..., LMSAdapter]
    # OAuth settings for ``oauth2`` providers; ``None`` otherwise.
    oauth: OAuthConfig | None = None
    # Whether instructors may create/manage connections for this provider
    # through the connections API. ``False`` for platform-level providers
    # like LTI whose "connection" is a staff-managed deployment, not a
    # user credential (ADR 0096).
    user_connectable: bool = True


def _build_canvas(
    *,
    connection_id: str,
    base_url: str,
    credential: str | None,
    connection: "LmsConnection | None" = None,
) -> LMSAdapter:
    from apps.lms.canvas import CanvasAdapter

    assert credential is not None  # token providers always pass one
    return CanvasAdapter(connection_id=connection_id, base_url=base_url, token=credential)


def _build_fake(
    *,
    connection_id: str,
    base_url: str,
    credential: str | None,
    connection: "LmsConnection | None" = None,
) -> LMSAdapter:
    from apps.lms.fake import FakeLMSAdapter

    return FakeLMSAdapter(connection_id=connection_id)


def _build_d2l(
    *,
    connection_id: str,
    base_url: str,
    credential: str | None,
    connection: "LmsConnection | None" = None,
) -> LMSAdapter:
    from apps.lms.d2l import D2LAdapter

    assert credential is not None  # oauth2 providers always pass the token bundle
    return D2LAdapter(
        connection_id=connection_id,
        base_url=base_url,
        credentials_json=credential,
        connection=connection,
    )


def _build_moodle(
    *,
    connection_id: str,
    base_url: str,
    credential: str | None,
    connection: "LmsConnection | None" = None,
) -> LMSAdapter:
    from apps.lms.moodle import MoodleAdapter

    assert credential is not None  # token providers always pass one
    return MoodleAdapter(connection_id=connection_id, base_url=base_url, token=credential)


def _build_blackboard(
    *,
    connection_id: str,
    base_url: str,
    credential: str | None,
    connection: "LmsConnection | None" = None,
) -> LMSAdapter:
    from apps.lms.blackboard import BlackboardAdapter

    assert credential is not None  # oauth2 providers always pass the token bundle
    return BlackboardAdapter(
        connection_id=connection_id,
        base_url=base_url,
        credentials_json=credential,
        connection=connection,
    )


def _build_lti(
    *,
    connection_id: str,
    base_url: str,
    credential: str | None,
    connection: "LmsConnection | None" = None,
) -> LMSAdapter:
    from apps.lms.lti import LtiAdapter

    return LtiAdapter(
        connection_id=connection_id,
        base_url=base_url,
        credential=credential,
        connection=connection,
    )


def _validate_canvas_base_url(base_url: str) -> str:
    from apps.lms.canvas import validate_base_url

    return validate_base_url(base_url)


def _validate_lms_base_url(base_url: str) -> str:
    # Same egress policy as Canvas: https + approved host + public IPs.
    from apps.lms.canvas import validate_base_url

    return validate_base_url(base_url)


def _validate_moodle_base_url(base_url: str) -> str:
    # Same policy, Moodle-worded errors.
    from apps.lms.moodle import validate_base_url

    return validate_base_url(base_url)


def _validate_blackboard_base_url(base_url: str) -> str:
    # Same policy, Blackboard-worded errors.
    from apps.lms.blackboard import validate_base_url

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
    "d2l": ProviderSpec(
        key="d2l",
        name="D2L Brightspace",
        credential="oauth2",
        demo_allowed=False,
        validate_base_url=_validate_lms_base_url,
        default_base_url=None,
        oauth=OAuthConfig(
            authorize_url="https://auth.brightspace.com/oauth2/auth",
            token_url="https://auth.brightspace.com/core/connect/token",
            scopes=(
                "core:*:* "
                "users:userdata:read "
                "enrollment:own_enrollment:read "
                "enrollment:orgunit:read "
                "organizations:organization:read "
                "orgunits:course:read "
                "role:detail:read "
                "dropbox:folders:read "
                "grades:gradeobjects:read "
                "grades:gradevalues:read "
                "grades:gradevalues:write"
            ),
            client_id_setting="D2L_CLIENT_ID",
            client_secret_setting="D2L_CLIENT_SECRET",
        ),
        build_adapter=_build_d2l,
    ),
    "moodle": ProviderSpec(
        key="moodle",
        name="Moodle",
        credential="token",
        demo_allowed=False,
        validate_base_url=_validate_moodle_base_url,
        default_base_url=None,
        build_adapter=_build_moodle,
    ),
    "blackboard": ProviderSpec(
        key="blackboard",
        name="Blackboard Learn",
        credential="oauth2",
        demo_allowed=False,
        validate_base_url=_validate_blackboard_base_url,
        default_base_url=None,
        oauth=OAuthConfig(
            # Endpoints live on each Learn instance under /learn/api/public.
            authorize_path="/learn/api/public/v1/oauth2/authorizationcode",
            token_path="/learn/api/public/v1/oauth2/token",
            # "offline" is required for a refresh_token to be issued.
            scopes="read write offline",
            # Blackboard uses HTTP Basic (app key:secret) at the token
            # endpoint; client_id is the registered app's Key.
            token_auth="basic",
            client_id_setting="BLACKBOARD_CLIENT_ID",
            client_secret_setting="BLACKBOARD_CLIENT_SECRET",
        ),
        build_adapter=_build_blackboard,
    ),
    "lti": ProviderSpec(
        key="lti",
        name="LTI 1.3",
        credential="none",
        demo_allowed=False,
        validate_base_url=None,
        default_base_url=None,
        build_adapter=_build_lti,
        # Platform-level deployments are staff-managed; instructors
        # cannot create LTI "connections" (ADR 0096).
        user_connectable=False,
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
        if spec.user_connectable
    ]
