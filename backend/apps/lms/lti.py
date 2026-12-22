"""LTI 1.3 tool support (ADR 0096).

CornMark acts as an LTI tool: platforms launch it with signed
``id_token`` JWTs (OIDC third-party-initiated flow), roster arrives via
NRPS, and grade passback goes through AGS lineitems/scores. Course
binding uses LTI Deep Linking — the tool returns a signed
``DeepLinkingResponse`` whose content items carry a ``custom``
``cornmark_course_id`` echoed back on later launches.

This module owns the cryptographic and service-call plumbing; the
HTTP entry points live in ``lti_api.py`` and the provider adapter in
``LtiAdapter`` below so the existing roster-sync and grade-export
pipelines work unchanged.

Tool identity: ``settings.LTI_TOOL_PRIVATE_KEY`` (RSA PEM) signs
Deep Linking responses and OAuth2 ``private_key_jwt`` client
assertions; ``settings.LTI_TOOL_KID`` is published in the JWKS
endpoint. ``settings.LTI_TOOL_ISSUER`` overrides the ``iss`` claim —
otherwise it is derived per-request from the absolute URI.

Platform endpoints (auth/JWKS/token/NRPS/AGS) come from staff-managed
``LtiDeployment`` rows and signed launch claims; every outbound call
re-validates the destination is https + public-IP (same egress policy
as the REST adapters).
"""

import hashlib
import json
import time
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from urllib.parse import urlparse, urlunparse

import httpx
import jwt
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone
from jwt import PyJWK
from jwt.algorithms import RSAAlgorithm

from apps.lms.adapter import (
    LMSAmbiguousError,
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
    PageToken,
    ProviderAssignment,
    ProviderCourse,
    ProviderPage,
    ProviderRole,
    ProviderSelf,
    ProviderSubmission,
    ProviderUser,
)
from apps.lms.canvas import (
    _assert_public_destination,
    _bound_request,
    _retry_after_seconds,
    _validated_addresses,
)

PROVIDER = "lti"
_TIMEOUT = httpx.Timeout(15.0)

LTI_CLAIM = "https://purl.imsglobal.org/spec/lti/claim"
DL_CLAIM = "https://purl.imsglobal.org/spec/lti-dl/claim"
NRPS_CLAIM = "https://purl.imsglobal.org/spec/lti-nrps/claim"
AGS_CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim"

MESSAGE_TYPE = f"{LTI_CLAIM}/message_type"
VERSION = f"{LTI_CLAIM}/version"
LAUNCH_PRESENTATION = f"{LTI_CLAIM}/launch_presentation"
ROLES = f"{LTI_CLAIM}/roles"
CONTEXT = f"{LTI_CLAIM}/context"
CUSTOM = f"{LTI_CLAIM}/custom"
DEPLOYMENT_ID = f"{LTI_CLAIM}/deployment_id"
DL_SETTINGS = f"{DL_CLAIM}/deep_linking_settings"
DL_DATA = f"{DL_CLAIM}/data"
DL_CONTENT_ITEMS = f"{DL_CLAIM}/content_items"
NRPS_MEMBERS = f"{NRPS_CLAIM}/namesroleservice"
AGS_ENDPOINT = f"{AGS_CLAIM}/endpoint"
# Resource-link launches for gradable placements carry the associated
# AGS lineitem here; its ``id`` matches a stored ``LtiLineItem.lineitem_id``.
LINEITEM_CLAIM = f"{AGS_CLAIM}/lineitem"

AGS_SCOPE_LINEITEM = "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem"
AGS_SCOPE_LINEITEM_READONLY = "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem.readonly"
AGS_SCOPE_SCORE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"
AGS_SCOPE_RESULT_READONLY = "https://purl.imsglobal.org/spec/lti-ags/scope/result.readonly"
NRPS_SCOPE = "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly"

# LTI role URIs → normalized provider roles.
_ROLE_MAP: dict[str, ProviderRole] = {
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor": "instructor",
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Administrator": "instructor",
    "http://purl.imsglobal.org/vocab/lis/v2/membership#TeachingAssistant": "ta",
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner": "student",
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Member": "student",
}
_OBSERVER_ROLES = {
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Mentor",
    "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Mentor",
}
# Roles that may bind/manage a course link (instructor-side launches).
_STAFF_ROLES = {"instructor"}

# Custom claim keys carrying CornMark ids through deep linking.
CUSTOM_COURSE_KEY = "cornmark_course_id"
CUSTOM_ASSIGNMENT_KEY = "cornmark_assignment_id"
# Platform-configured custom parameter carrying the launcher's course
# section (ADR 0103); NRPS has no section field, so this launch claim is
# the only LTI section source. Display data only — never authorization.
CUSTOM_SECTION_KEY = "cornmark_section"

# Assignment external-id prefix for AGS lineitems; the real lineitem URL
# lives on LtiLineItem (it can exceed the 255-char column cap).
LINEITEM_KEY_PREFIX = "lti-li-"

# AGS ``resourceId`` prefix CornMark puts on deep-link ``lineItem``
# declarations. ``LtiAdapter.list_assignments`` reads it back to claim
# the CornMark-native (``lms_linked=False``) assignment the platform
# lineitem was declared for instead of upserting a duplicate row.
ASSIGNMENT_RESOURCE_PREFIX = "cornmark-assignment-"

_JWKS_CACHE_SECONDS = 300
_SERVICE_TOKEN_SKEW_SECONDS = 30


def tool_issuer(request: Any = None) -> str:
    """Public issuer identifier for tool-signed JWTs."""
    configured = str(getattr(settings, "LTI_TOOL_ISSUER", "") or "")
    if configured:
        return configured.rstrip("/")
    if request is not None:
        return str(request.build_absolute_uri("/")).rstrip("/")
    return ""


def _private_key() -> Any:
    pem = str(getattr(settings, "LTI_TOOL_PRIVATE_KEY", "") or "")
    if not pem:
        raise LMSProviderError(
            "LTI tool private key is not configured (CORNMARK_LTI_TOOL_PRIVATE_KEY)."
        )
    # Env-file values cannot carry real newlines, so deployments commonly
    # store the PEM with literal "\n" escapes; normalize before parsing.
    pem = pem.replace("\\n", "\n")
    try:
        from cryptography.hazmat.primitives import serialization

        return serialization.load_pem_private_key(pem.encode(), password=None)
    except Exception as exc:
        raise LMSProviderError(f"LTI tool private key is invalid: {exc}") from exc


def tool_jwk() -> dict[str, Any]:
    """Public JWK for the tool signing key (served at the JWKS endpoint)."""
    key = _private_key()
    jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = str(getattr(settings, "LTI_TOOL_KID", "cornmark-lti-1"))
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return jwk


def tool_jwks() -> dict[str, Any]:
    return {"keys": [tool_jwk()]}


def sign_tool_jwt(claims: dict[str, Any], *, issuer: str) -> str:
    """Sign a JWT with the tool private key (RS256)."""
    now = int(time.time())
    payload = {"iss": issuer, "iat": now, "exp": now + 300, **claims}
    return jwt.encode(
        payload,
        _private_key(),
        algorithm="RS256",
        headers={"kid": str(getattr(settings, "LTI_TOOL_KID", "cornmark-lti-1"))},
    )


def _assert_https_public(url: str) -> None:
    """Require https and a currently-public destination for platform calls."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise LMSProviderError(f"LTI endpoint must be an https URL: {url[:120]}")
    _assert_public_destination(host)


def _service_url(deployment: Any, url: str) -> str:
    """Validate + canonicalize a platform service URL (NRPS/AGS).

    Service URLs must stay on the deployment's issuer host — claim-
    supplied endpoints could otherwise exfiltrate the service bearer
    token to an arbitrary public host. Platforms behind TLS-terminating
    proxies sometimes emit ``http://`` service URLs even though the
    public endpoint is TLS; when the host is the https issuer's host,
    upgrade the scheme rather than rejecting the launch data.
    """
    parsed = urlparse(url)
    issuer = urlparse(str(deployment.issuer))
    issuer_host = (issuer.hostname or "").lower()
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme == "http"
        and issuer.scheme == "https"
        and issuer_host
        and (host == issuer_host or host.endswith(f".{issuer_host}"))
    ):
        netloc = parsed.hostname or ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        if port and port != 443:
            netloc = f"{netloc}:{port}"
        url = urlunparse(parsed._replace(scheme="https", netloc=netloc))
    _assert_https_public(url)
    if issuer_host and host != issuer_host and not host.endswith(f".{issuer_host}"):
        raise LMSProviderError("LTI service endpoint is not on the deployment issuer host.")
    return url


def _platform_request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    transport: httpx.BaseTransport | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Bound request to a platform-supplied URL (egress-hardened)."""
    _assert_https_public(url)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    addresses = _validated_addresses(host)
    headers = dict(kwargs.pop("headers", None) or {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    client = httpx.Client(timeout=_TIMEOUT, follow_redirects=False, transport=transport)
    try:
        response = _bound_request(client, method, url, host, addresses, headers=headers, **kwargs)
    finally:
        client.close()
    if response.status_code in (401, 403):
        raise LMSAuthError(f"LTI platform rejected the request ({response.status_code}).")
    if response.status_code == 404:
        raise LMSNotFoundError(f"LTI resource not found: {url}")
    if response.status_code == 429:
        raise LMSRateLimitError(
            "LTI platform rate limit exceeded.", retry_after=_retry_after_seconds(response)
        )
    if response.status_code >= 500:
        raise LMSAmbiguousError(f"LTI platform error {response.status_code}.")
    if response.status_code >= 400:
        raise LMSProviderError(f"LTI platform error {response.status_code}.")
    return response


def _platform_jwks(
    deployment: Any, *, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """Fetch (and briefly cache) the platform's JWKS."""
    if deployment.public_key_pem:
        return {}
    cache_key = f"lti:jwks:{deployment.pk}"
    cached = cache.get(cache_key)
    if isinstance(cached, dict):
        return cached
    if not deployment.jwks_url:
        raise LMSProviderError("LTI deployment has no JWKS URL or static public key.")
    response = _platform_request("GET", deployment.jwks_url, transport=transport)
    try:
        data = response.json()
    except ValueError as exc:
        raise LMSProviderError("LTI platform JWKS response is not JSON.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise LMSProviderError("LTI platform JWKS response is malformed.")
    cache.set(cache_key, data, _JWKS_CACHE_SECONDS)
    return data


def _platform_key(
    deployment: Any, kid: str | None, *, transport: httpx.BaseTransport | None = None
) -> Any:
    """Resolve the platform public key for launch-JWT verification."""
    if deployment.public_key_pem:
        from cryptography.hazmat.primitives import serialization

        try:
            return serialization.load_pem_public_key(deployment.public_key_pem.encode())
        except Exception as exc:
            raise LMSProviderError(f"LTI deployment public key is invalid: {exc}") from exc
    jwks = _platform_jwks(deployment, transport=transport)
    for entry in jwks["keys"]:
        if not isinstance(entry, dict):
            continue
        if kid and entry.get("kid") != kid:
            continue
        try:
            return PyJWK.from_dict(entry).key
        except Exception:
            continue
    raise LMSAuthError("No matching platform signing key found.")


def verify_launch_token(
    id_token: str,
    deployment: Any,
    *,
    nonce: str,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Validate an LTI launch ``id_token`` and return its claims.

    Checks signature (platform JWKS/static key), ``iss``/``aud``/``exp``/
    ``nbf``, and the OIDC ``nonce`` bound at login initiation.
    """
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise LMSAuthError("Malformed LTI launch token.") from exc
    kid = header.get("kid") if isinstance(header, dict) else None
    key = _platform_key(deployment, kid if isinstance(kid, str) else None, transport=transport)
    try:
        claims = jwt.decode(
            id_token,
            key=key,
            algorithms=["RS256"],
            audience=deployment.client_id,
            issuer=deployment.issuer,
            options={"require": ["exp", "iat", "iss", "aud", "nonce"]},
        )
    except jwt.PyJWTError as exc:
        raise LMSAuthError(f"LTI launch token rejected: {exc}") from exc
    if claims.get("nonce") != nonce:
        raise LMSAuthError("LTI launch nonce mismatch.")
    expected_deployment = str(getattr(deployment, "deployment_id", "") or "")
    if expected_deployment and claims.get(DEPLOYMENT_ID) != expected_deployment:
        raise LMSAuthError("LTI launch deployment_id mismatch.")
    return claims


def _client_assertion(deployment: Any) -> str:
    """OAuth2 ``private_key_jwt`` client assertion for service calls."""
    return sign_tool_jwt(
        {
            "iss": deployment.client_id,
            "sub": deployment.client_id,
            "aud": deployment.auth_token_url,
            "jti": uuid.uuid4().hex,
        },
        issuer=tool_issuer(),
    )


def service_access_token(
    deployment: Any,
    scopes: list[str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """OAuth2 client-credentials token for NRPS/AGS service calls.

    LTI services authenticate with ``private_key_jwt``; tokens are
    cached per (deployment, scope-set) until shortly before expiry.
    """
    scope_key = " ".join(sorted(scopes))
    scope_hash = hashlib.sha256(scope_key.encode()).hexdigest()[:16]
    cache_key = f"lti:svc-token:{deployment.pk}:{scope_hash}"
    cached = cache.get(cache_key)
    if isinstance(cached, dict) and cached.get("access_token"):
        return str(cached["access_token"])
    assertion = _client_assertion(deployment)
    response = _platform_request(
        "POST",
        deployment.auth_token_url,
        transport=transport,
        data={
            "grant_type": "client_credentials",
            "client_assertion_type": ("urn:ietf:params:oauth:client-assertion-type:jwt-bearer"),
            "client_assertion": assertion,
            "scope": scope_key,
        },
    )
    try:
        body = response.json()
    except ValueError as exc:
        raise LMSProviderError("LTI token endpoint returned non-JSON.") from exc
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token:
        raise LMSProviderError("LTI token endpoint returned no access_token.")
    expires_in = int(body.get("expires_in") or 0)
    cache.set(
        cache_key,
        {"access_token": token},
        max(60, expires_in - _SERVICE_TOKEN_SKEW_SECONDS),
    )
    return str(token)


def _deployment_for_connection(connection: Any) -> Any:
    from apps.lms.models import LtiDeployment

    try:
        return LtiDeployment.objects.get(connection=connection)
    except LtiDeployment.DoesNotExist as exc:
        raise LMSProviderError("LTI connection has no deployment.") from exc


def _link_for_context(deployment: Any, context_id: str) -> Any:
    from apps.lms.models import LtiCourseLink

    try:
        return LtiCourseLink.objects.select_related("course").get(
            deployment=deployment, context_id=context_id
        )
    except LtiCourseLink.DoesNotExist as exc:
        raise LMSNotFoundError("No CornMark course is linked to this LTI context.") from exc


def nrps_members(link: Any, *, transport: httpx.BaseTransport | None = None) -> list[ProviderUser]:
    """Fetch NRPS context memberships for a course link."""
    if not link.nrps_members_url:
        raise LMSProviderError("LTI course link has no NRPS members endpoint.")
    deployment = link.deployment
    members_url = _service_url(deployment, link.nrps_members_url)
    token = service_access_token(deployment, [NRPS_SCOPE], transport=transport)
    # NRPS endpoints may paginate via a `page` parameter; fetch until a
    # short page, a repeated page (server ignoring `page`), or the cap.
    members: list[Any] = []
    seen_ids: set[str] = set()
    for page_no in range(1, 51):
        response = _platform_request(
            "GET",
            members_url,
            token=token,
            transport=transport,
            params={"limit": 100, "page": page_no},
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise LMSProviderError("NRPS response is not JSON.") from exc
        page_members = body.get("members") if isinstance(body, dict) else None
        if not isinstance(page_members, list):
            raise LMSProviderError("NRPS response is malformed.")
        new_on_page = 0
        for member in page_members:
            if isinstance(member, dict) and member.get("user_id") is not None:
                uid = str(member["user_id"])
                if uid not in seen_ids:
                    seen_ids.add(uid)
                    new_on_page += 1
            members.append(member)
        if len(page_members) < 100 or new_on_page == 0:
            break
    else:
        raise LMSProviderError("NRPS roster exceeds the 50-page safety cap.")
    users: list[ProviderUser] = []
    for member in members:
        if not isinstance(member, dict):
            continue
        status = str(member.get("status") or "Active")
        if status.lower() != "active":
            continue
        user_id = member.get("user_id")
        if user_id is None:
            continue
        name = " ".join(
            part
            for part in (
                str(member.get("given_name") or "").strip(),
                str(member.get("family_name") or "").strip(),
            )
            if part
        ).strip()
        if not name:
            name = str(member.get("name") or member.get("user_id"))
        roles = member.get("roles") or []
        mapped_roles = {
            _ROLE_MAP[str(r)]
            for r in (roles if isinstance(roles, list) else [])
            if str(r) in _ROLE_MAP
        }
        role: ProviderRole = "other"
        for candidate in ("instructor", "ta", "student"):
            if candidate in mapped_roles:
                role = cast(ProviderRole, candidate)
                break
        observer = bool(_OBSERVER_ROLES.intersection(str(r) for r in roles))
        users.append(
            ProviderUser(
                provider_user_id=str(user_id)[:255],
                name=name[:255],
                # NRPS v2 spec key is ``lis_person_sourcedid``; some
                # platforms emit the shorter ``sourced_id`` instead.
                sis_user_id=(member.get("lis_person_sourcedid") or member.get("sourced_id") or "")[
                    :255
                ]
                or None,
                login_id=(member.get("email") or "")[:255] or None,
                role=role,
                is_observer=observer,
            )
        )
    return users


def ags_lineitems(
    link: Any, *, transport: httpx.BaseTransport | None = None
) -> list[dict[str, Any]]:
    """GET the AGS lineitems collection for a course link.

    Platforms expose gradable assignments as lineitems (Canvas returns
    one per assignment); each item's ``id`` is the lineitem URL used
    for score passback.
    """
    if not link.ags_lineitems_url:
        return []
    deployment = link.deployment
    lineitems_url = _service_url(deployment, link.ags_lineitems_url)
    token = service_access_token(
        deployment,
        [AGS_SCOPE_LINEITEM, AGS_SCOPE_LINEITEM_READONLY],
        transport=transport,
    )
    response = _platform_request("GET", lineitems_url, token=token, transport=transport)
    try:
        body = response.json()
    except ValueError as exc:
        raise LMSProviderError("AGS lineitems response is not JSON.") from exc
    items = body.get("lineitems") if isinstance(body, dict) else body
    if not isinstance(items, list):
        raise LMSProviderError("AGS lineitems response is malformed.")
    return [item for item in items if isinstance(item, dict)]


def ags_score(
    link: Any,
    lineitem_id: str,
    user_id: str,
    score: Decimal,
    score_maximum: Decimal,
    *,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """POST an AGS score result to a lineitem's ``/results`` endpoint."""
    if not link.ags_lineitems_url:
        raise LMSProviderError("LTI course link has no AGS lineitems endpoint.")
    deployment = link.deployment
    _service_url(deployment, link.ags_lineitems_url)
    lineitem_id = _service_url(deployment, lineitem_id)
    # The lineitem ``id`` is itself a URL; scores go to <id>/results.
    results_url = f"{lineitem_id.rstrip('/')}/results"
    token = service_access_token(
        deployment,
        [AGS_SCOPE_LINEITEM, AGS_SCOPE_LINEITEM_READONLY, AGS_SCOPE_SCORE],
        transport=transport,
    )
    _platform_request(
        "POST",
        results_url,
        token=token,
        transport=transport,
        json={
            "userId": user_id,
            "scoreGiven": float(score),
            "scoreMaximum": float(score_maximum),
            "activityProgress": "Completed",
            "gradingProgress": "FullyGraded",
            "timestamp": timezone.now().isoformat(),
        },
    )


def create_lineitem(
    link: Any,
    *,
    label: str,
    score_maximum: Decimal,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Create an AGS lineitem for a CornMark assignment; return its body."""
    if not link.ags_lineitems_url:
        raise LMSProviderError("LTI course link has no AGS lineitems endpoint.")
    deployment = link.deployment
    lineitems_url = _service_url(deployment, link.ags_lineitems_url)
    token = service_access_token(deployment, [AGS_SCOPE_LINEITEM], transport=transport)
    response = _platform_request(
        "POST",
        lineitems_url,
        token=token,
        transport=transport,
        json={
            "scoreMaximum": float(score_maximum),
            "label": label,
            "resourceId": f"cornmark-assignment-{uuid.uuid4().hex[:12]}",
        },
    )
    try:
        body = response.json()
    except ValueError as exc:
        raise LMSProviderError("AGS lineitem response is not JSON.") from exc
    if not isinstance(body, dict) or not body.get("id"):
        raise LMSProviderError("AGS lineitem response is malformed.")
    lineitem_url = _service_url(deployment, str(body["id"]))
    return {**body, "id": lineitem_url}


def delete_lineitem(
    link: Any,
    lineitem_id: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Best-effort AGS lineitem DELETE (orphan cleanup after a failed
    CornMark-side write)."""
    deployment = link.deployment
    lineitem_id = _service_url(deployment, lineitem_id)
    token = service_access_token(deployment, [AGS_SCOPE_LINEITEM], transport=transport)
    _platform_request("DELETE", lineitem_id, token=token, transport=transport)


def _assignment_is_unclaimed_placeholder(assignment: Any) -> bool:
    """Whether a synced ``lti-li-`` row carries no CornMark content.

    Used only when a deep-link ``resourceId`` claims the lineitem for a
    CornMark-native assignment: an auto-created placeholder with no
    submissions, outline, feature profile, or export/review state may be
    replaced; anything else is a real conflict and must not be deleted.
    """
    from apps.exams.models import ExamTemplate
    from apps.pdfassignments.models import PdfAssignment
    from apps.projects.models import CodeProject
    from apps.quizzes.models import Quiz

    return (
        assignment.ingestion_mode == "lms_submissions"
        and assignment.grading_started_at is None
        and assignment.grading_revision == 0
        and not assignment.submissions.exists()
        and not assignment.outline_questions.exists()
        and not assignment.exam_packets.exists()
        and not assignment.config_revisions.exists()
        and not assignment.answer_configs.exists()
        and not assignment.answer_group_runs.exists()
        and not assignment.review_approvals.exists()
        and not assignment.export_batches.exists()
        and not hasattr(assignment, "exam_template")
        and not hasattr(assignment, "quiz")
        and not hasattr(assignment, "pdf_assignment")
        and not hasattr(assignment, "code_project")
        and not hasattr(assignment, "grade_release")
        and not hasattr(assignment, "outline_publication")
        and not ExamTemplate.objects.filter(assignment=assignment).exists()
        and not Quiz.objects.filter(assignment=assignment).exists()
        and not PdfAssignment.objects.filter(assignment=assignment).exists()
        and not CodeProject.objects.filter(assignment=assignment).exists()
    )


def bind_assignment_to_lineitem(*, assignment: Any, link: Any, line_item: Any) -> Any:
    """Bind a CornMark assignment to an AGS lineitem (ADR 0101).

    Sets ``Assignment.external_assignment_id`` to the short
    ``lti-li-<pk>`` key, flips ``lms_linked`` on, and anchors the
    ``LtiLineItem`` back to the assignment — atomically, after removing
    an unclaimed synced placeholder for the same lineitem when one
    exists. Raises ``LMSProviderError`` on a real conflict.
    """
    from apps.lms.models import Assignment, LtiLineItem

    key = f"{LINEITEM_KEY_PREFIX}{line_item.pk}"
    try:
        with transaction.atomic():
            # Lock the lineitem row so concurrent binds for the same
            # platform lineitem serialize instead of racing the
            # OneToOne/unique constraints into IntegrityError.
            line_item = LtiLineItem.objects.select_for_update().get(pk=line_item.pk)
            locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
            if locked.course_id != link.course_id:
                raise LMSProviderError("Assignment does not belong to this LTI context.")
            if locked.lms_linked:
                if locked.external_assignment_id == key:
                    return locked
                raise LMSProviderError("Assignment is already linked to another LMS assignment.")
            placeholder = (
                Assignment.objects.select_for_update()
                .filter(course=link.course, external_assignment_id=key)
                .exclude(pk=locked.pk)
                .first()
            )
            if placeholder is not None:
                if not _assignment_is_unclaimed_placeholder(placeholder):
                    raise LMSProviderError(
                        "AGS lineitem is already bound to another CornMark assignment."
                    )
                # LtiLineItem.assignment is a CASCADE OneToOne: deleting a
                # placeholder the lineitem points at would delete the
                # lineitem row itself. Detach first, re-anchor below.
                if line_item.assignment_id == placeholder.pk:
                    line_item.assignment = None
                    line_item.save(update_fields=["assignment"])
                placeholder.delete()
            locked.external_assignment_id = key
            locked.lms_linked = True
            locked.save(update_fields=["external_assignment_id", "lms_linked"])
            if line_item.assignment_id != locked.pk:
                line_item.assignment = locked
                line_item.save(update_fields=["assignment"])
            return locked
    except IntegrityError as exc:
        raise LMSProviderError(
            "AGS lineitem is already bound to another CornMark assignment."
        ) from exc


def _claim_lineitem_assignment(*, link: Any, line_item: Any, resource_pk: int) -> Any | None:
    """Claim the unlinked assignment a deep-link ``resourceId`` names.

    Returns the bound ``Assignment`` (already switched to the
    ``lti-li-<pk>`` key by ``bind_assignment_to_lineitem``), or ``None``
    when the resource id does not resolve to an unlinked assignment in
    this course.
    """
    from apps.lms.models import Assignment

    candidate = Assignment.objects.filter(
        course=link.course, pk=resource_pk, lms_linked=False
    ).first()
    if candidate is None:
        return None
    return bind_assignment_to_lineitem(assignment=candidate, link=link, line_item=line_item)


class LtiAdapter:
    """LTI 1.3 provider adapter bound to one deployment connection.

    Implements the ``LMSAdapter`` surface the sync/export pipelines
    actually use for LTI: roster via NRPS, assignments via stored AGS
    lineitems, grade passback via AGS scores. Submission/file methods
    are unsupported — LTI carries no submission content (ADR 0096).
    """

    provider = PROVIDER
    requires_file_prefetch = False

    def __init__(
        self,
        connection_id: str,
        base_url: str,
        credential: str | None = None,
        connection: Any = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.base_url = base_url
        self._connection = connection
        if connection is None:
            raise LMSProviderError("LTI adapter requires a deployment connection.")
        self._deployment = _deployment_for_connection(connection)
        self._transport = transport

    def close(self) -> None:
        pass

    @property
    def deployment(self) -> Any:
        return self._deployment

    def get_self(self) -> ProviderSelf:
        d = self._deployment
        return ProviderSelf(
            provider=self.provider,
            provider_user_id=d.client_id,
            name=d.name,
        )

    def list_courses(self, page: PageToken = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        # LTI has no "list my courses" API; courses are bound via deep
        # linking. Return the deployment's known links (single page).
        from apps.lms.models import LtiCourseLink

        links = LtiCourseLink.objects.filter(deployment=self._deployment).select_related("course")
        courses = [
            ProviderCourse(
                provider_course_id=link.context_id,
                name=link.course.display_name,
                course_code=link.context_label or None,
            )
            for link in links
        ]
        return ProviderPage(items=courses, next_page=None)

    def list_roster(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]:
        link = _link_for_context(self._deployment, course_id)
        # NRPS paging uses a `page` parameter when the endpoint supports
        # it; v1 fetches the first page (members endpoints typically
        # return the full context membership set).
        users = nrps_members(link, transport=self._transport)
        return ProviderPage(items=users, next_page=None)

    def list_assignments(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        """Platform assignments via the AGS lineitems collection.

        Each lineitem is anchored to an ``LtiLineItem`` row so the
        emitted ``lti-li-<pk>`` key resolves for AGS score passback;
        sync upserts ``Assignment`` rows from these like any other
        provider. AGS lineitems carry no published flag, so ``published``
        is always True.
        """
        from apps.lms.models import Assignment, LtiLineItem

        link = _link_for_context(self._deployment, course_id)
        items: list[ProviderAssignment] = []
        seen_urls: set[str] = set()
        for lineitem in ags_lineitems(link, transport=self._transport):
            lineitem_url = lineitem.get("id")
            if not isinstance(lineitem_url, str) or not lineitem_url:
                continue
            try:
                # Untrusted platform data: a malformed/off-host/overlong
                # id can't be scored to anyway — skip it rather than
                # fail the whole sync for the course.
                lineitem_url = _service_url(self._deployment, lineitem_url)
            except LMSProviderError:
                continue
            if len(lineitem_url) > 2048 or lineitem_url in seen_urls:
                continue
            seen_urls.add(lineitem_url)
            label = str(lineitem.get("label") or "").strip()[:255] or "Untitled"
            raw_points = lineitem.get("scoreMaximum")
            if raw_points is None:
                continue
            try:
                points = Decimal(str(raw_points))
                if not points.is_finite():
                    raise InvalidOperation
                # LtiLineItem.score_maximum is decimal_places=2; the raw
                # value still flows to ProviderAssignment so sync applies
                # the ADR 0015 >2-decimal rejection per record.
                stored_points = points.quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError):
                continue
            line_item, _created = LtiLineItem.objects.get_or_create(
                link=link,
                lineitem_id=lineitem_url,
                defaults={"label": label, "score_maximum": stored_points},
            )
            updates: list[str] = []
            if line_item.label != label:
                line_item.label = label
                updates.append("label")
            if line_item.score_maximum != stored_points:
                line_item.score_maximum = stored_points
                updates.append("score_maximum")
            # Link back to the synced Assignment once it exists so the
            # lineitem row reflects the CornMark assignment it backs. A
            # deep-link ``resourceId`` first claims the CornMark-native
            # (``lms_linked=False``) assignment the lineitem was declared
            # for, so sync never upserts a duplicate row for it.
            key = f"{LINEITEM_KEY_PREFIX}{line_item.pk}"
            assignment = None
            resource_pk = assignment_pk_from_resource_id(lineitem.get("resourceId"))
            if resource_pk is not None:
                try:
                    assignment = _claim_lineitem_assignment(
                        link=link, line_item=line_item, resource_pk=resource_pk
                    )
                except LMSProviderError:
                    # A conflicting claim (lineitem already bound to real
                    # CornMark content) must not fall through to the
                    # upsert path — that would create a second assignment
                    # for the same platform lineitem.
                    continue
            if assignment is None:
                assignment = Assignment.objects.filter(
                    course=link.course, external_assignment_id=key
                ).first()
            if assignment is not None and line_item.assignment_id != assignment.pk:
                line_item.assignment = assignment
                updates.append("assignment")
            if updates:
                line_item.save(update_fields=updates)
            items.append(
                ProviderAssignment(
                    provider_assignment_id=key,
                    course_id=course_id,
                    name=label,
                    points_possible=points,
                    published=True,
                )
            )
        return ProviderPage(items=items, next_page=None)

    def list_submissions(
        self, course_id: str, assignment_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        raise LMSProviderError("LTI does not provide submission content.")

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        raise LMSProviderError("LTI does not provide submission files.")

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        """Write an AGS score for a lineitem-bound assignment.

        ``assignment_id`` is the ``lti-li-<pk>`` key emitted by
        ``list_assignments``; ``user_id`` is the NRPS/AGS platform user
        id (``provider_user_id``). Refused in demo mode like every live
        write.
        """
        from django.conf import settings as dj_settings

        if dj_settings.DEMO_MODE:
            raise LMSProviderError("Live LMS writes are disabled in demo mode.")
        if not assignment_id.startswith(LINEITEM_KEY_PREFIX):
            raise LMSProviderError("Malformed LTI lineitem reference.")
        try:
            pk = int(assignment_id[len(LINEITEM_KEY_PREFIX) :])
        except ValueError as exc:
            raise LMSProviderError("Malformed LTI lineitem reference.") from exc
        from apps.lms.models import LtiLineItem

        try:
            line_item = LtiLineItem.objects.select_related("link__deployment").get(
                pk=pk, link__deployment=self._deployment
            )
        except LtiLineItem.DoesNotExist as exc:
            raise LMSNotFoundError("LTI lineitem not found.") from exc
        link = line_item.link
        context_id = link.context_id
        if course_id != context_id:
            raise LMSProviderError("LTI lineitem does not belong to this context.")
        ags_score(
            link,
            line_item.lineitem_id,
            user_id,
            grade,
            line_item.score_maximum,
            transport=self._transport,
        )


def decode_custom_course(claims: dict[str, Any]) -> str | None:
    """Extract the CornMark course id echoed via deep-link ``custom``."""
    custom = claims.get(CUSTOM)
    if isinstance(custom, dict):
        value = custom.get(CUSTOM_COURSE_KEY)
        if value:
            return str(value)
    return None


def decode_custom_assignment(claims: dict[str, Any]) -> str | None:
    """Extract the CornMark assignment id echoed via deep-link ``custom``."""
    custom = claims.get(CUSTOM)
    if isinstance(custom, dict):
        value = custom.get(CUSTOM_ASSIGNMENT_KEY)
        if value:
            return str(value)
    return None


def decode_custom_section(claims: dict[str, Any]) -> str | None:
    """Extract the platform-asserted course section from ``custom``.

    Platforms configure an LTI custom parameter (e.g. ``cornmark_section``)
    that echoes back under the custom claim; absent for platforms that do
    not send it. Clamped to the ``Enrollment.section`` column width.
    """
    custom = claims.get(CUSTOM)
    if isinstance(custom, dict):
        value = custom.get(CUSTOM_SECTION_KEY)
        if value:
            return str(value)[:255]
    return None


def assignment_resource_id(assignment: Any) -> str:
    """AGS ``resourceId`` tying a platform lineitem to a CornMark assignment."""
    return f"{ASSIGNMENT_RESOURCE_PREFIX}{assignment.pk}"


def assignment_pk_from_resource_id(value: Any) -> int | None:
    """Parse a CornMark ``resourceId`` back to an assignment pk."""
    if not isinstance(value, str) or not value.startswith(ASSIGNMENT_RESOURCE_PREFIX):
        return None
    try:
        return int(value[len(ASSIGNMENT_RESOURCE_PREFIX) :])
    except ValueError:
        return None


def nrps_url_from_claims(claims: dict[str, Any]) -> str:
    """NRPS members endpoint from the launch's namesroleservice claim.

    The IMS spec names the key ``context_membership_url``; Canvas emits
    ``context_memberships_url`` (plural) instead — accept both.
    """
    nrps = claims.get(NRPS_MEMBERS)
    if isinstance(nrps, dict):
        for key in ("context_membership_url", "context_memberships_url"):
            url = nrps.get(key)
            if isinstance(url, str) and url:
                return url
    return ""


def ags_lineitems_url_from_claims(claims: dict[str, Any]) -> str:
    """AGS lineitems collection endpoint from the launch's AGS claim."""
    ags = claims.get(AGS_ENDPOINT)
    if isinstance(ags, dict):
        url = ags.get("lineitems")
        if isinstance(url, str) and url:
            return url
    return ""


def lineitem_id_from_claims(claims: dict[str, Any], deployment: Any) -> str | None:
    """Normalized AGS lineitem URL from a resource-link launch, if present.

    Per the AGS spec the single lineitem URL lives inside the
    ``.../claim/endpoint`` object as ``endpoint.lineitem``. It is the same
    platform lineitem URL stored on ``LtiLineItem.lineitem_id`` and goes
    through ``_service_url`` so an ``http://`` variant matches the
    canonical stored value. A non-standard ``.../claim/lineitem`` object
    is still honored for platforms that emit it.
    """
    endpoint = claims.get(AGS_ENDPOINT)
    if isinstance(endpoint, dict):
        value = endpoint.get("lineitem")
        if isinstance(value, str) and value:
            try:
                return _service_url(deployment, value)
            except LMSProviderError:
                pass
    claim = claims.get(LINEITEM_CLAIM)
    if not isinstance(claim, dict):
        return None
    value = claim.get("id")
    if not isinstance(value, str) or not value:
        return None
    try:
        return _service_url(deployment, value)
    except LMSProviderError:
        return None


def context_from_claims(claims: dict[str, Any]) -> dict[str, str]:
    """Normalize the LTI context claim into id/title/label.

    Values are clamped to 255 chars — they land in ``CharField`` columns
    (``external_course_id``, ``LtiCourseLink`` fields) and an overlong
    platform claim must not 500 the launch.
    """
    context = claims.get(CONTEXT)
    if not isinstance(context, dict):
        return {"id": "", "title": "", "label": ""}
    return {
        "id": str(context.get("id") or "")[:255],
        "title": str(context.get("title") or "")[:255],
        "label": str(context.get("label") or "")[:255],
    }


def roles_from_claims(claims: dict[str, Any]) -> list[ProviderRole]:
    """Map the launch ``roles`` claim to normalized provider roles."""
    raw = claims.get(ROLES)
    roles: list[str] = []
    if isinstance(raw, str):
        roles = [raw]
    elif isinstance(raw, list):
        roles = [str(r) for r in raw]
    mapped = {_ROLE_MAP.get(r, "other") for r in roles}
    # Staff wins when a user holds multiple roles.
    for role in ("instructor", "ta", "student", "other"):
        if role in mapped:
            return [role]
    return ["other"]


def is_staff_launch(claims: dict[str, Any]) -> bool:
    return any(r in _STAFF_ROLES for r in roles_from_claims(claims))


def is_observer_launch(claims: dict[str, Any]) -> bool:
    """Whether the launch roles explicitly assert an LTI Mentor/observer role."""
    raw = claims.get(ROLES)
    roles = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return any(str(role) in _OBSERVER_ROLES for role in roles)
