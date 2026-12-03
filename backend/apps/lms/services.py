"""LMS connection lifecycle domain rules (P02-01).

Connections belong to one instructor-owner. Credentialed providers
(e.g. Canvas) require an approved https host, a token stored Fernet-encrypted
server-side, and synchronous token verification at create/update so the
``status`` field immediately reflects the reconnect state
(PLAN.md "revoked/expired tokens produce a reconnect state, not data
loss"). Demo mode refuses live providers outright.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms import crypto
from apps.lms.adapter import LMSAdapter, LMSAuthError, LMSError, LMSProviderError
from apps.lms.crypto import LMSCredentialError
from apps.lms.models import Assignment, LmsConnection, LtiDeployment
from apps.lms.providers import ProviderSpec, get_provider
from config.exceptions import ConflictError


def _spec_for(provider: str) -> ProviderSpec:
    try:
        return get_provider(provider)
    except KeyError:
        raise exceptions.ValidationError({"provider": "Unsupported provider."}) from None


def _normalize_base_url(spec: ProviderSpec, base_url: str) -> str:
    if spec.validate_base_url is None:
        return base_url.strip()
    try:
        return spec.validate_base_url(base_url)
    except LMSProviderError as exc:
        raise exceptions.ValidationError({"base_url": str(exc)}) from exc


def _verify(adapter: LMSAdapter) -> str:
    """Probe the provider; map the outcome onto connection status."""
    try:
        adapter.get_self()
    except LMSAuthError:
        return LmsConnection.Status.REVOKED
    except LMSError:
        return LmsConnection.Status.ERROR
    return LmsConnection.Status.ACTIVE


def _encrypt_token(token: str) -> str:
    try:
        return crypto.encrypt_token(token)
    except LMSCredentialError as exc:
        raise exceptions.ValidationError(
            {"token": "Credential encryption is not configured on the server."}
        ) from exc


def _validate_credential(spec: ProviderSpec, token: str | None) -> None:
    """Enforce the spec's credential rule independent of persistence."""
    if spec.credential == "token":
        if not token:
            raise exceptions.ValidationError({"token": f"A {spec.name} token is required."})
    elif token:
        raise exceptions.ValidationError(
            {"token": f"The {spec.name} provider takes no inline credentials."}
        )


def _unsaved_adapter(
    spec: ProviderSpec, connection_id: str, base_url: str, token: str | None
) -> LMSAdapter:
    """Build an adapter for verification of not-yet-persisted values."""
    _validate_credential(spec, token)
    return spec.build_adapter(connection_id=connection_id, base_url=base_url, credential=token)


def create_connection(
    *, owner: User, provider: str, base_url: str, token: str | None = None
) -> LmsConnection:
    """Create a connection owned by ``owner`` and verify it synchronously."""
    spec = _spec_for(provider)
    if not spec.user_connectable:
        raise exceptions.ValidationError(
            {"provider": f"The {spec.name} provider is not user-connectable."}
        )
    if not spec.demo_allowed and settings.DEMO_MODE:
        raise exceptions.ValidationError(
            {"provider": "Live LMS connections are disabled in demo mode."}
        )
    _validate_credential(spec, token)
    normalized = _normalize_base_url(spec, base_url)

    if spec.oauth is not None:
        # OAuth providers complete the authorization-code flow via the
        # callback endpoint; the row starts PENDING with no credentials.
        try:
            with transaction.atomic():
                connection = LmsConnection.objects.create(
                    owner=owner,
                    provider=provider,
                    base_url=normalized,
                    status=LmsConnection.Status.PENDING,
                )
        except IntegrityError as exc:
            raise ConflictError("A connection with these details already exists.") from exc
        return connection

    credentials = _encrypt_token(token) if token else ""

    try:
        # Savepoint: a duplicate-key IntegrityError must not poison an
        # enclosing transaction (e.g. pytest-django's per-test atomic).
        with transaction.atomic():
            connection = LmsConnection.objects.create(
                owner=owner,
                provider=provider,
                base_url=normalized,
                credentials_encrypted=credentials,
            )
    except IntegrityError as exc:
        raise ConflictError("A connection with these details already exists.") from exc

    adapter = _unsaved_adapter(spec, str(connection.pk), normalized, token)
    connection.status = _verify(adapter)
    connection.save(update_fields=["status"])
    return connection


def update_connection(
    connection: LmsConnection,
    *,
    token: str | None = None,
    base_url: str | None = None,
) -> LmsConnection:
    """Reconnect/update credentials or host, then re-verify the token."""
    update_fields = []
    spec = _spec_for(connection.provider)
    if not spec.user_connectable:
        raise exceptions.ValidationError(
            {"provider": f"The {spec.name} provider is not user-manageable."}
        )
    if not spec.demo_allowed and settings.DEMO_MODE:
        # Any update triggers a synchronous provider verification, which
        # would contact the live LMS — refused in demo mode like create.
        raise exceptions.ValidationError(
            {"provider": "Live LMS connections are disabled in demo mode."}
        )
    if base_url is not None:
        connection.base_url = _normalize_base_url(spec, base_url)
        update_fields.append("base_url")
    if token is not None:
        _validate_credential(spec, token)
        connection.credentials_encrypted = _encrypt_token(token)
        update_fields.append("credentials_encrypted")
    if not update_fields:
        raise exceptions.ValidationError("Nothing to update.")
    connection.save(update_fields=update_fields)

    if spec.oauth is not None and not connection.credentials_encrypted:
        # A pending OAuth connection has no tokens to verify with yet.
        return connection

    from apps.lms.registry import adapter_for_connection

    connection.status = _verify(adapter_for_connection(connection))
    connection.save(update_fields=["status"])
    return connection


def delete_connection(connection: LmsConnection) -> None:
    """Delete a connection; refuses while courses are designated to it."""
    if connection.courses.exists():
        raise ConflictError(
            "Courses are still designated to this connection; remove the designation first."
        )
    connection.delete()


def designate_course_connection(
    *,
    course: Course,
    connection: LmsConnection | None,
    actor: User,
    replace: bool = False,
) -> None:
    """Designate (or clear, with ``connection=None``) a course's sync connection.

    Only an instructor of the course may change the designation, and the
    designated connection must belong to an instructor of that course —
    one instructor's token must never silently sync another instructor's
    course. Re-designating to a *different* connection requires explicit
    ``replace=True``; the same connection is always idempotent.
    """
    is_instructor = CourseMember.objects.filter(
        course=course, user=actor, role=CourseMember.Role.INSTRUCTOR
    ).exists()
    if not is_instructor:
        raise exceptions.PermissionDenied("Only course instructors can designate connections.")

    current_id = course.lms_connection_id
    new_id = connection.pk if connection is not None else None
    if current_id == new_id:
        return
    # Clearing the designation is always allowed for an instructor;
    # swapping to a *different* connection requires explicit replace.
    if current_id is not None and new_id is not None and not replace:
        raise ConflictError(
            "This course is already designated to another connection; "
            "pass replace=true to change it explicitly."
        )
    if connection is not None:
        if connection.status != LmsConnection.Status.ACTIVE:
            raise exceptions.ValidationError(
                {"connection": "Only an active connection can be designated."}
            )
        owner_is_instructor = CourseMember.objects.filter(
            course=course, user=connection.owner, role=CourseMember.Role.INSTRUCTOR
        ).exists()
        if not owner_is_instructor:
            raise exceptions.PermissionDenied(
                "The connection owner must be an instructor of this course."
            )
    course.lms_connection = connection
    course.save(update_fields=["lms_connection"])


def create_lti_deployment(
    *,
    owner: User,
    name: str,
    issuer: str,
    client_id: str,
    auth_login_url: str,
    auth_token_url: str,
    deployment_id: str = "",
    jwks_url: str = "",
    public_key_pem: str = "",
    status: str = "active",
) -> LtiDeployment:
    """Register an LTI 1.3 platform deployment (staff-only, ADR 0096).

    Creates the ``LmsConnection(provider="lti")`` anchor and the
    ``LtiDeployment`` row atomically. ``owner`` becomes the connection
    owner — used for audit/ownership display only; LTI connections are
    excluded from the connections API and connection-level sync.
    """
    from urllib.parse import urlparse

    parsed = urlparse(issuer.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise exceptions.ValidationError({"issuer": "Issuer must be an https URL."})
    normalized_issuer = f"https://{parsed.hostname}" + (f":{parsed.port}" if parsed.port else "")
    try:
        with transaction.atomic():
            connection = LmsConnection.objects.create(
                owner=owner,
                provider=LmsConnection.Provider.LTI,
                base_url=normalized_issuer,
                status=LmsConnection.Status.ACTIVE,
            )
            return LtiDeployment.objects.create(
                name=name,
                issuer=issuer.strip(),
                client_id=client_id,
                deployment_id=deployment_id,
                auth_login_url=auth_login_url,
                auth_token_url=auth_token_url,
                jwks_url=jwks_url,
                public_key_pem=public_key_pem,
                status=status,
                connection=connection,
                created_by=owner,
            )
    except IntegrityError as exc:
        raise ConflictError(
            "An LTI deployment or connection with these details already exists."
        ) from exc


# Generated ``external_assignment_id`` prefix for CornMark-native
# assignments that have no LMS counterpart yet (ADR 0101). The uuid keeps
# it collision-free and clearly non-provider.
LOCAL_ASSIGNMENT_PREFIX = "cm-local-"


def create_unlinked_assignment(
    *, course: Course, name: str, points_possible: Decimal
) -> Assignment:
    """Create a CornMark-native assignment with no LMS counterpart.

    Valid for LTI-linked courses and for courses with no LMS connection at
    all (ADR 0109): the row starts ``lms_linked=False`` with a generated
    local external id, so provider sync never touches it and LMS grade
    export/submission import stay disabled until a deep link or AGS sync
    binds it to a real lineitem. Courses designated to a credentialed LMS
    connection must still link a real provider assignment instead.
    """
    if getattr(course, "lti_link", None) is None and course.lms_connection_id is not None:
        raise exceptions.ValidationError(
            {
                "course": "Unlinked assignments require an LTI-linked course "
                "or a course with no LMS connection."
            }
        )
    return Assignment.objects.create(
        course=course,
        external_assignment_id=f"{LOCAL_ASSIGNMENT_PREFIX}{uuid.uuid4().hex}",
        name=name,
        points_possible=points_possible,
        lms_linked=False,
    )
