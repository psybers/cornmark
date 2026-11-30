"""OAuth 2.0 authorization-code flow for ``oauth2`` LMS providers.

Flow: ``create_connection`` leaves the row ``PENDING``; the owner is
directed to the provider's authorize URL (state is a signed token
binding the connection id); the provider redirects back to
``/api/v1/lms/oauth/callback/`` with ``code``+``state``; we exchange
the code for tokens, store them Fernet-encrypted as a JSON bundle in
``credentials_encrypted``, verify via ``get_self``, and mark the
connection ``active``/``revoked``/``error``.

The same module owns token refresh for adapters: D2L rotates refresh
tokens, so every refresh response's new ``refresh_token`` must be
persisted — ``refresh_token_bundle`` does that under a row lock.

Client credentials come from deployment settings named by the
provider's ``OAuthConfig`` (one registered OAuth app per LMS instance).
"""

import json
import secrets
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.urls import reverse
from rest_framework import exceptions

from apps.lms import crypto
from apps.lms.adapter import LMSAuthError, LMSProviderError
from apps.lms.canvas import _approved_hosts, _assert_public_destination
from apps.lms.crypto import LMSCredentialError
from apps.lms.models import LmsConnection
from apps.lms.providers import OAuthConfig, get_provider

_STATE_SALT = "cornmark-lms-oauth-state"
_STATE_MAX_AGE = 600  # seconds; the round-trip should be quick
_TIMEOUT = httpx.Timeout(15.0)


def _client_credentials(config: OAuthConfig) -> tuple[str, str]:
    client_id = str(getattr(settings, config.client_id_setting, "") or "")
    client_secret = str(getattr(settings, config.client_secret_setting, "") or "")
    if not client_id or not client_secret:
        raise exceptions.ValidationError(
            {"provider": "OAuth client credentials are not configured on the server."}
        )
    return client_id, client_secret


def redirect_uri(request: Any) -> str:
    """The OAuth redirect_uri registered with the provider.

    ``CORNMARK_LMS_OAUTH_REDIRECT_URI`` overrides for deployments where
    the public API URL differs from what Django sees (reverse proxies);
    otherwise derived from the incoming request.
    """
    configured = str(getattr(settings, "LMS_OAUTH_REDIRECT_URI", "") or "")
    if configured:
        return configured
    return str(request.build_absolute_uri(reverse("lms-oauth-callback")))


def _state(connection: LmsConnection) -> str:
    return signing.dumps(
        {"c": str(connection.pk), "p": connection.provider, "n": secrets.token_hex(8)},
        salt=_STATE_SALT,
    )


def _load_state(state: str) -> dict[str, Any]:
    try:
        payload = signing.loads(state, salt=_STATE_SALT, max_age=_STATE_MAX_AGE)
    except signing.BadSignature as exc:
        raise exceptions.ValidationError({"state": "Invalid or expired OAuth state."}) from exc
    if not isinstance(payload, dict):
        raise exceptions.ValidationError({"state": "Malformed OAuth state."})
    connection_id = payload.get("c")
    provider = payload.get("p")
    if not isinstance(connection_id, (int, str)) or not isinstance(provider, str) or not provider:
        raise exceptions.ValidationError({"state": "Malformed OAuth state."})
    return {"c": connection_id, "p": provider}


def _endpoint(config: OAuthConfig, connection: LmsConnection, *, path: str, url: str) -> str:
    """Resolve an OAuth endpoint: instance-relative path or absolute URL."""
    relative = getattr(config, path)
    if relative:
        return f"{connection.base_url.rstrip('/')}{relative}"
    absolute = getattr(config, url)
    if not absolute:
        raise exceptions.ValidationError(
            {"provider": "OAuth endpoint is not configured for this provider."}
        )
    return str(absolute)


def authorization_url(connection: LmsConnection, request: Any) -> str:
    """Build the provider authorize URL for ``connection`` (owner flow)."""
    spec = get_provider(connection.provider)
    if spec.oauth is None:
        raise exceptions.ValidationError({"provider": "Provider does not use OAuth."})
    client_id, _ = _client_credentials(spec.oauth)
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(request),
        "response_type": "code",
        "scope": spec.oauth.scopes,
        "state": _state(connection),
    }
    url = _endpoint(spec.oauth, connection, path="authorize_path", url="authorize_url")
    return f"{url}?{urlencode(params)}"


def _token_request(
    config: OAuthConfig, data: dict[str, str], *, connection: LmsConnection
) -> dict[str, Any]:
    client_id, client_secret = _client_credentials(config)
    url = _endpoint(config, connection, path="token_path", url="token_url")
    if config.token_path:
        # Instance-relative endpoints resolve to the tenant host, which is
        # user-supplied: apply the same approved-host/public-IP policy as
        # adapter calls at request time (absolute token URLs like D2L's
        # fixed auth host are deployment config, not tenant input).
        host = (urlparse(url).hostname or "").lower()
        if not host or host not in _approved_hosts():
            raise LMSProviderError("OAuth token endpoint host is not approved.")
        _assert_public_destination(host)
    kwargs: dict[str, Any] = {"timeout": _TIMEOUT}
    if config.token_auth == "basic":
        # Credentials ride in the Authorization header (Blackboard).
        kwargs["auth"] = (client_id, client_secret)
        body = data
    else:
        body = {**data, "client_id": client_id, "client_secret": client_secret}
    try:
        response = httpx.post(url, data=body, **kwargs)
    except httpx.HTTPError as exc:
        raise LMSProviderError(f"OAuth token request failed: {exc}") from exc
    if response.status_code != 200:
        # Token endpoint errors carry no sensitive detail worth echoing.
        if response.status_code in (400, 401):
            raise LMSAuthError("OAuth token request was rejected.")
        raise LMSProviderError(f"OAuth token endpoint error {response.status_code}.")
    body = response.json()
    if not isinstance(body, dict) or "access_token" not in body:
        raise LMSProviderError("OAuth token endpoint returned an unexpected payload.")
    return body


def _store_bundle(
    connection: LmsConnection, bundle: dict[str, Any], *, update_fields_status: bool = False
) -> None:
    try:
        ciphertext = crypto.encrypt_token(json.dumps(bundle))
    except LMSCredentialError as exc:
        raise exceptions.ValidationError(
            {"token": "Credential encryption is not configured on the server."}
        ) from exc
    connection.credentials_encrypted = ciphertext
    fields = ["credentials_encrypted"]
    if update_fields_status:
        connection.status = LmsConnection.Status.ACTIVE
        fields.append("status")
    connection.save(update_fields=fields)


def _verify_connection(connection: LmsConnection) -> str:
    """Probe the provider with freshly stored tokens; map to status."""
    from apps.lms.registry import adapter_for_connection
    from apps.lms.services import _verify

    return _verify(adapter_for_connection(connection))


def complete_oauth_connection(
    *, code: str, state: str, request_user: Any, request: Any
) -> LmsConnection:
    """Finish the authorization-code flow for the connection in ``state``.

    Returns the connection (status set from the provider probe). Raises
    ``ValidationError`` for bad state/ownership/provider mismatches and
    provider errors for token-exchange failures.
    """
    payload = _load_state(state)
    connection_id = payload["c"]
    provider = payload["p"]
    try:
        connection = LmsConnection.objects.select_related("owner").get(
            pk=int(connection_id), provider=provider
        )
    except (LmsConnection.DoesNotExist, ValueError, TypeError) as exc:
        raise exceptions.ValidationError({"state": "Unknown OAuth connection."}) from exc
    if connection.owner_id != request_user.pk:
        # State is unguessable, but bind completion to the initiating
        # session anyway — a forwarded callback must not activate
        # someone else's connection.
        raise exceptions.PermissionDenied("OAuth callback does not match this session.")
    spec = get_provider(connection.provider)
    if spec.oauth is None:
        raise exceptions.ValidationError({"provider": "Provider does not use OAuth."})

    token_body = _token_request(
        spec.oauth,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(request),
        },
        connection=connection,
    )
    expires_in = int(token_body.get("expires_in") or 0)
    bundle = {
        "access_token": token_body["access_token"],
        "refresh_token": token_body.get("refresh_token") or "",
        "expires_at": _now_epoch() + expires_in if expires_in else 0,
    }
    _store_bundle(connection, bundle)
    connection.status = _verify_connection(connection)
    connection.save(update_fields=["status"])
    return connection


def _now_epoch() -> int:
    from django.utils import timezone

    return int(timezone.now().timestamp())


def load_token_bundle(connection: LmsConnection) -> dict[str, Any]:
    """Decrypt and parse the stored OAuth token bundle."""
    if not connection.credentials_encrypted:
        raise LMSProviderError(f"{connection.provider} connection has no stored credential.")
    try:
        raw = crypto.decrypt_token(connection.credentials_encrypted)
        bundle = json.loads(raw)
    except (LMSCredentialError, json.JSONDecodeError) as exc:
        raise LMSCredentialError("Stored LMS credential could not be decrypted.") from exc
    if not isinstance(bundle, dict) or "access_token" not in bundle:
        raise LMSCredentialError("Stored LMS credential is malformed.")
    return bundle


def _stored_bundle(connection: LmsConnection) -> dict[str, Any]:
    """Decrypt the stored bundle, returning ``{}`` when absent/unreadable."""
    if not connection.credentials_encrypted:
        return {}
    try:
        bundle = json.loads(crypto.decrypt_token(connection.credentials_encrypted))
    except (LMSCredentialError, json.JSONDecodeError):
        return {}
    return bundle if isinstance(bundle, dict) else {}


def refresh_token_bundle(connection: LmsConnection) -> dict[str, Any]:
    """Refresh the access token; persist the rotated bundle; return it.

    D2L refresh tokens are one-time-use, so concurrent refreshes race:
    the provider call happens outside any DB transaction, then the
    stored bundle is re-read under a row lock. If another worker already
    rotated the token, its newer bundle is adopted instead of ours —
    and if our refresh is rejected because the stored token already
    rotated, the stored bundle is returned rather than failing.

    Raises ``LMSAuthError`` when the provider rejects the refresh and no
    concurrent rotation saved us, and ``LMSProviderError`` for transient
    failures.
    """
    spec = get_provider(connection.provider)
    if spec.oauth is None:
        raise LMSProviderError(f"{spec.name} does not use OAuth.")
    bundle = load_token_bundle(connection)
    refresh_token = str(bundle.get("refresh_token") or "")
    if not refresh_token:
        raise LMSAuthError("OAuth connection has no refresh token; re-authorization required.")

    try:
        token_body = _token_request(
            spec.oauth,
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            connection=connection,
        )
    except LMSAuthError:
        # Re-read the row: ``connection`` may hold a stale bundle if
        # another worker already persisted a rotation.
        try:
            fresh = LmsConnection.objects.only("credentials_encrypted").get(pk=connection.pk)
        except LmsConnection.DoesNotExist:
            raise
        stored = _stored_bundle(fresh)
        if stored.get("refresh_token") not in (None, "", refresh_token):
            # A concurrent refresh already rotated the token; adopt it.
            connection.credentials_encrypted = fresh.credentials_encrypted
            return stored
        raise
    expires_in = int(token_body.get("expires_in") or 0)
    new_bundle = {
        "access_token": token_body["access_token"],
        # D2L rotates refresh tokens — always persist the new one.
        "refresh_token": token_body.get("refresh_token") or refresh_token,
        "expires_at": _now_epoch() + expires_in if expires_in else 0,
    }
    with transaction.atomic():
        locked = LmsConnection.objects.select_for_update().get(pk=connection.pk)
        stored = _stored_bundle(locked)
        if stored.get("refresh_token") not in (None, "", refresh_token):
            # Another worker rotated while our token request was in
            # flight; keep the newer stored bundle.
            connection.credentials_encrypted = locked.credentials_encrypted
            return stored
        _store_bundle(locked, new_bundle)
    connection.credentials_encrypted = locked.credentials_encrypted
    return new_bundle
