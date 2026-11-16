"""LMS connection lifecycle API and service tests (P02-01).

Covers: owner-scoped CRUD, encrypted token storage (never serialized),
approved-host validation, synchronous verify -> status mapping
(active/revoked/error), demo-mode refusal of live providers, duplicate
connection conflicts, delete protection for designated courses, and the
designated-connection rules (instructor-only, owner must instruct the
course, no silent replacement).
"""

import json
import socket
from collections.abc import Iterator
from typing import Any, cast

import pytest
from cryptography.fernet import Fernet
from django.test import Client, override_settings
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.adapter import LMSAuthError, ProviderSelf
from apps.lms.models import LmsConnection
from apps.lms.services import designate_course_connection
from config.exceptions import ConflictError

CONNECTIONS_URL = "/api/v1/lms/connections/"
CSRF_URL = "/api/v1/auth/csrf/"
FERNET_KEY = Fernet.generate_key().decode()


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def other_instructor(db: None) -> User:
    return User.objects.create_user(email="other@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    # canvas.test.edu does not resolve; stub DNS to a public address so
    # host validation passes without network access.
    monkeypatch.setattr(
        "apps.lms.canvas.socket.getaddrinfo",
        lambda host, port, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )


@pytest.fixture
def canvas_settings() -> Iterator[None]:
    with override_settings(
        LMS_TOKEN_KEY=FERNET_KEY,
        LMS_ALLOWED_HOSTS=["canvas.test.edu"],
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


def _login(client: Client, email: str) -> None:
    response = _send(client, "POST", "/api/v1/auth/login/", {"email": email, "password": "pw"})
    assert response.status_code == 200


def _detail_url(connection: LmsConnection) -> str:
    return f"{CONNECTIONS_URL}{connection.pk}/"


def _fake_get_self_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "apps.lms.canvas.CanvasAdapter.get_self",
        lambda self: ProviderSelf(provider="canvas", provider_user_id="1", name="T"),
    )


# --- CRUD / ownership ------------------------------------------------------


@pytest.mark.django_db
def test_unauthenticated_denied(client: Client) -> None:
    assert client.get(CONNECTIONS_URL).status_code == 401


@pytest.mark.django_db
def test_create_fake_connection(csrf_client: Client, instructor: User) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {"provider": "fake", "base_url": "fake://local"},
    )
    assert response.status_code == 201
    body = _json(response)
    assert body["provider"] == "fake"
    assert body["status"] == "active"
    assert "token" not in body
    assert "credentials" not in body


@pytest.mark.django_db
def test_list_scoped_to_owner(
    csrf_client: Client, instructor: User, other_instructor: User
) -> None:
    LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://a")
    LmsConnection.objects.create(owner=other_instructor, provider="fake", base_url="fake://b")
    _login(csrf_client, "instructor@example.com")
    results = _json(csrf_client.get(CONNECTIONS_URL))["results"]
    assert len(results) == 1
    assert results[0]["base_url"] == "fake://a"


@pytest.mark.django_db
def test_detail_and_mutation_404_for_non_owner(
    csrf_client: Client, instructor: User, other_instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://a"
    )
    _login(csrf_client, "other@example.com")
    assert csrf_client.get(_detail_url(connection)).status_code == 404
    assert _send(csrf_client, "DELETE", _detail_url(connection)).status_code == 404


@pytest.mark.django_db
def test_duplicate_connection_conflicts(csrf_client: Client, instructor: User) -> None:
    LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://a")
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {"provider": "fake", "base_url": "fake://a"},
    )
    assert response.status_code == 409
    assert _json(response)["code"] == "conflict"


@pytest.mark.django_db
def test_fake_provider_rejects_token(csrf_client: Client, instructor: User) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {"provider": "fake", "base_url": "fake://a", "token": "x"},
    )
    assert response.status_code == 400
    assert "token" in _json(response)["field_errors"]


# --- Canvas: validation, encryption, verify ---------------------------------


@pytest.mark.django_db
def test_canvas_requires_allowed_host(
    csrf_client: Client, instructor: User, canvas_settings: None
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {
            "provider": "canvas",
            "base_url": "https://evil.example.com",
            "token": "tok",
        },
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_canvas_requires_token(
    csrf_client: Client, instructor: User, canvas_settings: None
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {"provider": "canvas", "base_url": "https://canvas.test.edu"},
    )
    assert response.status_code == 400
    assert "token" in _json(response)["field_errors"]


@pytest.mark.django_db
def test_canvas_requires_encryption_key(csrf_client: Client, instructor: User) -> None:
    with override_settings(
        LMS_TOKEN_KEY="", LMS_ALLOWED_HOSTS=["canvas.test.edu"], DEMO_MODE=False
    ):
        _login(csrf_client, "instructor@example.com")
        response = _send(
            csrf_client,
            "POST",
            CONNECTIONS_URL,
            {
                "provider": "canvas",
                "base_url": "https://canvas.test.edu",
                "token": "tok",
            },
        )
        assert response.status_code == 400


@pytest.mark.django_db
def test_canvas_create_encrypts_and_verifies(
    csrf_client: Client,
    instructor: User,
    canvas_settings: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_get_self_ok(monkeypatch)
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {
            "provider": "canvas",
            "base_url": "https://canvas.test.edu",
            "token": "super-secret-token",
        },
    )
    assert response.status_code == 201
    body = _json(response)
    assert body["status"] == "active"
    assert "super-secret-token" not in response.content.decode()

    connection = LmsConnection.objects.get(owner=instructor)
    assert connection.credentials_encrypted != "super-secret-token"
    assert "super-secret-token" not in connection.credentials_encrypted


@pytest.mark.django_db
def test_canvas_revoked_status_on_auth_failure(
    csrf_client: Client,
    instructor: User,
    canvas_settings: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _denied(self: Any) -> ProviderSelf:
        raise LMSAuthError("bad token")

    monkeypatch.setattr("apps.lms.canvas.CanvasAdapter.get_self", _denied)
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        CONNECTIONS_URL,
        {
            "provider": "canvas",
            "base_url": "https://canvas.test.edu",
            "token": "bad",
        },
    )
    assert response.status_code == 201
    assert _json(response)["status"] == "revoked"


@pytest.mark.django_db
def test_canvas_reconnect_via_patch(
    csrf_client: Client,
    instructor: User,
    canvas_settings: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = {"ok": False}

    def _flaky(self: Any) -> ProviderSelf:
        if not state["ok"]:
            raise LMSAuthError("revoked")
        return ProviderSelf(provider="canvas", provider_user_id="1", name="T")

    monkeypatch.setattr("apps.lms.canvas.CanvasAdapter.get_self", _flaky)
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider="canvas",
        base_url="https://canvas.test.edu",
        credentials_encrypted="",
    )
    _login(csrf_client, "instructor@example.com")
    response = _send(csrf_client, "PATCH", _detail_url(connection), {"token": "new-token"})
    assert response.status_code == 200
    assert _json(response)["status"] == "revoked"

    state["ok"] = True
    response = _send(csrf_client, "PATCH", _detail_url(connection), {"token": "good-token"})
    assert _json(response)["status"] == "active"
    connection.refresh_from_db()
    assert connection.credentials_encrypted


@pytest.mark.django_db
def test_canvas_refused_in_demo_mode(csrf_client: Client, instructor: User) -> None:
    with override_settings(
        LMS_TOKEN_KEY=FERNET_KEY,
        LMS_ALLOWED_HOSTS=["canvas.test.edu"],
        DEMO_MODE=True,
    ):
        _login(csrf_client, "instructor@example.com")
        response = _send(
            csrf_client,
            "POST",
            CONNECTIONS_URL,
            {
                "provider": "canvas",
                "base_url": "https://canvas.test.edu",
                "token": "tok",
            },
        )
        assert response.status_code == 400
        assert "demo mode" in response.content.decode()


# --- delete protection ------------------------------------------------------


@pytest.mark.django_db
def test_delete_blocked_while_course_designated(
    csrf_client: Client, instructor: User, course: Course
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://a", status="active"
    )
    designate_course_connection(course=course, connection=connection, actor=instructor)
    _login(csrf_client, "instructor@example.com")
    response = _send(csrf_client, "DELETE", _detail_url(connection))
    assert response.status_code == 409
    assert LmsConnection.objects.filter(pk=connection.pk).exists()


@pytest.mark.django_db
def test_delete_succeeds_without_courses(csrf_client: Client, instructor: User) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://a"
    )
    _login(csrf_client, "instructor@example.com")
    assert _send(csrf_client, "DELETE", _detail_url(connection)).status_code == 204
    assert not LmsConnection.objects.filter(pk=connection.pk).exists()


# --- designation rules -------------------------------------------------------


@pytest.mark.django_db
def test_designate_requires_course_instructor(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    connection = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://a"
    )
    with pytest.raises(exceptions.PermissionDenied):
        designate_course_connection(course=course, connection=connection, actor=ta)


@pytest.mark.django_db
def test_designate_requires_connection_owner_instructor(
    course: Course, instructor: User, other_instructor: User
) -> None:
    # other_instructor owns the connection but is not an instructor here.
    CourseMember.objects.create(course=course, user=other_instructor, role=CourseMember.Role.TA)
    connection = LmsConnection.objects.create(
        owner=other_instructor, provider="fake", base_url="fake://a"
    )
    with pytest.raises(exceptions.PermissionDenied):
        designate_course_connection(course=course, connection=connection, actor=instructor)


@pytest.mark.django_db
def test_no_silent_connection_replacement(course: Course, instructor: User) -> None:
    first = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://a")
    second = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://b")
    designate_course_connection(course=course, connection=first, actor=instructor)

    with pytest.raises(ConflictError):
        designate_course_connection(course=course, connection=second, actor=instructor)
    course.refresh_from_db()
    assert course.lms_connection_id == first.pk

    # Explicit replace is allowed.
    designate_course_connection(course=course, connection=second, actor=instructor, replace=True)
    course.refresh_from_db()
    assert course.lms_connection_id == second.pk


@pytest.mark.django_db
def test_designate_rejects_inactive_connection(course: Course, instructor: User) -> None:
    revoked = LmsConnection.objects.create(
        owner=instructor,
        provider="fake",
        base_url="fake://a",
        status=LmsConnection.Status.REVOKED,
    )
    with pytest.raises(exceptions.ValidationError):
        designate_course_connection(course=course, connection=revoked, actor=instructor)


@pytest.mark.django_db
def test_clear_designation(course: Course, instructor: User) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://a"
    )
    designate_course_connection(course=course, connection=connection, actor=instructor)
    designate_course_connection(course=course, connection=None, actor=instructor)
    course.refresh_from_db()
    assert course.lms_connection_id is None
