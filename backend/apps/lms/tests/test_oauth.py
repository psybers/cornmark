"""D2L OAuth2 flow tests: authorize URL, callback exchange, token refresh.

The provider token endpoint and adapter verification are mocked; the
state signature, credential encryption, and status transitions run for
real against the test database.
"""

import json
import socket
from collections.abc import Iterator
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from django.test import Client, override_settings
from rest_framework import exceptions

from apps.accounts.models import User
from apps.lms import crypto, oauth
from apps.lms.models import LmsConnection
from apps.lms.providers import get_provider
from apps.lms.services import create_connection, update_connection

CONNECTIONS_URL = "/api/v1/lms/connections/"
CSRF_URL = "/api/v1/auth/csrf/"
FERNET_KEY = Fernet.generate_key().decode()


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


@pytest.fixture
def other_user(db: None) -> User:
    return User.objects.create_user(email="other@example.com", password="pw")


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "apps.lms.canvas.socket.getaddrinfo",
        lambda host, port, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )


@pytest.fixture
def d2l_settings() -> Iterator[None]:
    with override_settings(
        LMS_TOKEN_KEY=FERNET_KEY,
        LMS_ALLOWED_HOSTS=["d2l.test.edu"],
        D2L_CLIENT_ID="d2l-client-id",
        D2L_CLIENT_SECRET="d2l-client-secret",
        LMS_OAUTH_REDIRECT_URI="https://cornmark.test/api/v1/lms/oauth/callback/",
        DEMO_MODE=False,
    ):
        yield


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    return str(_json(client.get(CSRF_URL))["csrf_token"])


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": _csrf_token(client)}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str = "instructor@example.com") -> None:
    response = _send(client, "POST", "/api/v1/auth/login/", {"email": email, "password": "pw"})
    assert response.status_code == 200


def _pending_connection(owner: User) -> LmsConnection:
    return create_connection(owner=owner, provider="d2l", base_url="https://d2l.test.edu")


def _state_for(connection: LmsConnection) -> str:
    """Extract the signed state param from a built authorize URL."""
    url = oauth.authorization_url(connection, request=None)
    return str(parse_qs(urlparse(url).query)["state"][0])


# --- create / pending state -------------------------------------------------


@pytest.mark.django_db
def test_create_d2l_connection_starts_pending(instructor: User, d2l_settings: None) -> None:
    connection = _pending_connection(instructor)
    assert connection.status == LmsConnection.Status.PENDING
    assert connection.credentials_encrypted == ""


@pytest.mark.django_db
def test_create_d2l_requires_base_url(instructor: User, d2l_settings: None) -> None:
    with pytest.raises(exceptions.ValidationError):
        create_connection(owner=instructor, provider="d2l", base_url="")


@pytest.mark.django_db
def test_create_d2l_rejects_inline_token(instructor: User, d2l_settings: None) -> None:
    with pytest.raises(exceptions.ValidationError):
        create_connection(
            owner=instructor,
            provider="d2l",
            base_url="https://d2l.test.edu",
            token="should-not-be-accepted",
        )


@pytest.mark.django_db
def test_update_pending_oauth_connection_skips_verify(
    instructor: User, d2l_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _pending_connection(instructor)

    def _boom(adapter: Any) -> str:
        raise AssertionError("pending OAuth connection must not be verified")

    monkeypatch.setattr("apps.lms.services._verify", _boom)
    updated = update_connection(connection, base_url="https://d2l.test.edu")
    assert updated.status == LmsConnection.Status.PENDING


# --- authorize URL -----------------------------------------------------------


@pytest.mark.django_db
def test_authorization_url_contains_oauth_params(instructor: User, d2l_settings: None) -> None:
    connection = _pending_connection(instructor)
    url = oauth.authorization_url(connection, request=None)
    parsed = urlparse(url)
    assert parsed.netloc == "auth.brightspace.com"
    assert parsed.path == "/oauth2/auth"
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["d2l-client-id"]
    assert params["redirect_uri"] == ["https://cornmark.test/api/v1/lms/oauth/callback/"]
    assert params["response_type"] == ["code"]
    assert "grades:gradevalues:write" in params["scope"][0]
    assert params["state"]


@pytest.mark.django_db
def test_authorization_url_requires_client_config(instructor: User, d2l_settings: None) -> None:
    connection = _pending_connection(instructor)
    with (
        override_settings(D2L_CLIENT_ID="", D2L_CLIENT_SECRET=""),
        pytest.raises(exceptions.ValidationError),
    ):
        oauth.authorization_url(connection, request=None)


# --- callback / code exchange -------------------------------------------------


@pytest.mark.django_db
def test_complete_oauth_stores_bundle_and_activates(
    instructor: User, d2l_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _pending_connection(instructor)
    state = _state_for(connection)

    def fake_token(config: Any, data: dict[str, str], *, connection: Any = None) -> dict[str, Any]:
        assert data["grant_type"] == "authorization_code"
        assert data["code"] == "auth-code-123"
        return {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
        }

    monkeypatch.setattr(oauth, "_token_request", fake_token)
    monkeypatch.setattr("apps.lms.services._verify", lambda adapter: "active")

    done = oauth.complete_oauth_connection(
        code="auth-code-123", state=state, request_user=instructor, request=None
    )
    assert done.status == LmsConnection.Status.ACTIVE
    bundle = json.loads(crypto.decrypt_token(done.credentials_encrypted))
    assert bundle["access_token"] == "new-access"
    assert bundle["refresh_token"] == "new-refresh"
    assert bundle["expires_at"] > 0


@pytest.mark.django_db
def test_complete_oauth_rejects_other_users_state(
    instructor: User, other_user: User, d2l_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _pending_connection(instructor)
    state = _state_for(connection)
    monkeypatch.setattr(
        oauth,
        "_token_request",
        lambda config, data, **kw: {"access_token": "x", "refresh_token": "y"},
    )
    with pytest.raises(exceptions.PermissionDenied):
        oauth.complete_oauth_connection(
            code="c", state=state, request_user=other_user, request=None
        )
    connection.refresh_from_db()
    assert connection.status == LmsConnection.Status.PENDING
    assert connection.credentials_encrypted == ""


@pytest.mark.django_db
def test_complete_oauth_rejects_bad_state(instructor: User, d2l_settings: None) -> None:
    with pytest.raises(exceptions.ValidationError):
        oauth.complete_oauth_connection(
            code="c", state="forged", request_user=instructor, request=None
        )


# --- token refresh -------------------------------------------------------------


@pytest.mark.django_db
def test_refresh_rotates_and_persists_bundle(
    instructor: User, d2l_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _pending_connection(instructor)
    connection.credentials_encrypted = crypto.encrypt_token(
        json.dumps(
            {
                "access_token": "old-access",
                "refresh_token": "old-refresh",
                "expires_at": 0,
            }
        )
    )
    connection.save(update_fields=["credentials_encrypted"])

    def fake_token(config: Any, data: dict[str, str], *, connection: Any = None) -> dict[str, Any]:
        assert data["grant_type"] == "refresh_token"
        assert data["refresh_token"] == "old-refresh"
        return {
            "access_token": "rotated-access",
            "refresh_token": "rotated-refresh",
            "expires_in": 3600,
        }

    monkeypatch.setattr(oauth, "_token_request", fake_token)
    bundle = oauth.refresh_token_bundle(connection)
    assert bundle["access_token"] == "rotated-access"
    assert bundle["refresh_token"] == "rotated-refresh"
    assert bundle["expires_at"] > 0
    connection.refresh_from_db()
    stored = json.loads(crypto.decrypt_token(connection.credentials_encrypted))
    assert stored["refresh_token"] == "rotated-refresh"


@pytest.mark.django_db
def test_refresh_adopts_concurrently_rotated_bundle_on_rejection(
    instructor: User, d2l_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Provider rejects our refresh because another worker rotated first."""
    from apps.lms.adapter import LMSAuthError

    connection = _pending_connection(instructor)
    connection.credentials_encrypted = crypto.encrypt_token(
        json.dumps({"access_token": "old", "refresh_token": "old-refresh", "expires_at": 0})
    )
    connection.save(update_fields=["credentials_encrypted"])

    def fake_token(config: Any, data: dict[str, str], *, connection: Any = None) -> dict[str, Any]:
        # Simulate the concurrent rotation landing in the DB first.
        winner = LmsConnection.objects.get(pk=connection.pk)
        winner.credentials_encrypted = crypto.encrypt_token(
            json.dumps(
                {
                    "access_token": "winner-access",
                    "refresh_token": "winner-refresh",
                    "expires_at": 9999999999,
                }
            )
        )
        winner.save(update_fields=["credentials_encrypted"])
        raise LMSAuthError("OAuth token request was rejected.")

    monkeypatch.setattr(oauth, "_token_request", fake_token)
    bundle = oauth.refresh_token_bundle(connection)
    assert bundle["access_token"] == "winner-access"
    assert bundle["refresh_token"] == "winner-refresh"


@pytest.mark.django_db
def test_refresh_keeps_newer_stored_bundle_after_successful_exchange(
    instructor: User, d2l_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Our refresh succeeds but a concurrent rotation already persisted."""
    connection = _pending_connection(instructor)
    connection.credentials_encrypted = crypto.encrypt_token(
        json.dumps({"access_token": "old", "refresh_token": "old-refresh", "expires_at": 0})
    )
    connection.save(update_fields=["credentials_encrypted"])

    def fake_token(config: Any, data: dict[str, str], *, connection: Any = None) -> dict[str, Any]:
        winner = LmsConnection.objects.get(pk=connection.pk)
        winner.credentials_encrypted = crypto.encrypt_token(
            json.dumps(
                {
                    "access_token": "winner-access",
                    "refresh_token": "winner-refresh",
                    "expires_at": 9999999999,
                }
            )
        )
        winner.save(update_fields=["credentials_encrypted"])
        return {
            "access_token": "ours-access",
            "refresh_token": "ours-refresh",
            "expires_in": 3600,
        }

    monkeypatch.setattr(oauth, "_token_request", fake_token)
    bundle = oauth.refresh_token_bundle(connection)
    # The stored (newer) bundle wins; ours is discarded.
    assert bundle["access_token"] == "winner-access"
    connection.refresh_from_db()
    stored = json.loads(crypto.decrypt_token(connection.credentials_encrypted))
    assert stored["refresh_token"] == "winner-refresh"


@pytest.mark.django_db
def test_refresh_without_refresh_token_is_auth_error(instructor: User, d2l_settings: None) -> None:
    from apps.lms.adapter import LMSAuthError

    connection = _pending_connection(instructor)
    connection.credentials_encrypted = crypto.encrypt_token(
        json.dumps({"access_token": "only-access", "refresh_token": "", "expires_at": 0})
    )
    connection.save(update_fields=["credentials_encrypted"])
    with pytest.raises(LMSAuthError):
        oauth.refresh_token_bundle(connection)


# --- API endpoints -------------------------------------------------------------


@pytest.mark.django_db
def test_authorize_endpoint_returns_url(
    csrf_client: Client, instructor: User, d2l_settings: None
) -> None:
    _login(csrf_client)
    created = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {"provider": "d2l", "base_url": "https://d2l.test.edu"},
    )
    assert created.status_code == 201
    connection_id = _json(created)["id"]
    response = csrf_client.get(f"{CONNECTIONS_URL}{connection_id}/authorize/")
    assert response.status_code == 200
    assert "auth.brightspace.com" in _json(response)["authorization_url"]


@pytest.mark.django_db
def test_callback_bad_state_redirects_with_error(
    csrf_client: Client, instructor: User, d2l_settings: None
) -> None:
    _login(csrf_client)
    response = csrf_client.get("/api/v1/lms/oauth/callback/?code=x&state=forged")
    assert response.status_code == 302
    assert "lms_oauth_error=1" in response["Location"]


@pytest.mark.django_db
def test_callback_success_redirects_and_activates(
    csrf_client: Client,
    instructor: User,
    d2l_settings: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _login(csrf_client)
    created = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {"provider": "d2l", "base_url": "https://d2l.test.edu"},
    )
    connection_id = _json(created)["id"]
    auth = csrf_client.get(f"{CONNECTIONS_URL}{connection_id}/authorize/")
    state = str(parse_qs(urlparse(_json(auth)["authorization_url"]).query)["state"][0])

    monkeypatch.setattr(
        oauth,
        "_token_request",
        lambda config, data, **kw: {
            "access_token": "cb-access",
            "refresh_token": "cb-refresh",
            "expires_in": 3600,
        },
    )
    monkeypatch.setattr("apps.lms.services._verify", lambda adapter: "active")

    response = csrf_client.get(f"/api/v1/lms/oauth/callback/?code=real-code&state={state}")
    assert response.status_code == 302
    assert "lms_oauth_connected=1" in response["Location"]
    connection = LmsConnection.objects.get(pk=connection_id)
    assert connection.status == LmsConnection.Status.ACTIVE


# --- Blackboard Learn (per-instance endpoints, Basic token auth) -------------


@pytest.fixture
def bb_settings() -> Iterator[None]:
    with override_settings(
        LMS_TOKEN_KEY=FERNET_KEY,
        LMS_ALLOWED_HOSTS=["bb.test.edu"],
        BLACKBOARD_CLIENT_ID="bb-app-key",
        BLACKBOARD_CLIENT_SECRET="bb-app-secret",
        LMS_OAUTH_REDIRECT_URI="https://cornmark.test/api/v1/lms/oauth/callback/",
        DEMO_MODE=False,
    ):
        yield


@pytest.mark.django_db
def test_blackboard_authorize_url_resolves_on_instance(instructor: User, bb_settings: None) -> None:
    connection = create_connection(
        owner=instructor, provider="blackboard", base_url="https://bb.test.edu"
    )
    url = oauth.authorization_url(connection, request=None)
    parsed = urlparse(url)
    assert parsed.netloc == "bb.test.edu"
    assert parsed.path == "/learn/api/public/v1/oauth2/authorizationcode"
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["bb-app-key"]
    assert params["scope"] == ["read write offline"]
    assert params["response_type"] == ["code"]
    assert params["state"]


@pytest.mark.django_db
def test_blackboard_token_request_uses_basic_auth(
    instructor: User, bb_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Token exchange POSTs to the instance token URL with Basic auth."""
    connection = create_connection(
        owner=instructor, provider="blackboard", base_url="https://bb.test.edu"
    )
    seen: dict[str, Any] = {}

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        seen["url"] = url
        seen["auth"] = kwargs.get("auth")
        seen["data"] = kwargs.get("data")
        return httpx.Response(
            200,
            json={
                "access_token": "bb-access",
                "refresh_token": "bb-refresh",
                "expires_in": 3600,
            },
            request=httpx.Request("POST", url),
        )

    # Instance-relative token endpoints now re-validate the resolved
    # host's approved/public-IP policy; stub DNS to a public address.
    monkeypatch.setattr(
        "apps.lms.canvas.socket.getaddrinfo",
        lambda host, port, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr("apps.lms.oauth.httpx.post", fake_post)
    oauth_config = get_provider("blackboard").oauth
    assert oauth_config is not None
    body = oauth._token_request(
        oauth_config,
        {"grant_type": "authorization_code", "code": "c", "redirect_uri": "https://x/cb"},
        connection=connection,
    )
    assert body["access_token"] == "bb-access"
    assert seen["url"] == "https://bb.test.edu/learn/api/public/v1/oauth2/token"
    # Basic auth carries base64(key:secret); credentials are NOT in the body.
    assert seen["auth"] == ("bb-app-key", "bb-app-secret")
    assert "client_secret" not in seen["data"]
    assert "client_id" not in seen["data"]
