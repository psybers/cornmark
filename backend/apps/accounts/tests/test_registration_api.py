"""Student self-registration API tests (P14-02, ADR 0038).

Covers the public ``POST /api/v1/registrations/`` endpoint: CSRF,
throttling, schema/password validation, uniform anti-enumeration
responses, duplicate submissions, and the guarantee that a pending
registration cannot authenticate (no ``User`` exists until approval).
"""

import json
from typing import Any, cast

import pytest
from django.contrib.auth.hashers import identify_hasher
from django.test import Client, override_settings

from apps.accounts.models import StudentRegistration, User

REGISTER_URL = "/api/v1/registrations/"
LOGIN_URL = "/api/v1/auth/login/"
CSRF_URL = "/api/v1/auth/csrf/"
PASSWORD = "a-perfectly-good-passphrase"


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _register(
    client: Client,
    email: str = "student@example.com",
    name: str = "Ada Student",
    password: str = PASSWORD,
    csrf: bool = True,
) -> Any:
    kwargs: dict[str, Any] = {}
    if csrf:
        kwargs["HTTP_X_CSRFTOKEN"] = _csrf_token(client)
    return client.post(
        REGISTER_URL,
        data=json.dumps({"email": email, "name": name, "password": password}),
        content_type="application/json",
        **cast(Any, kwargs),
    )


@pytest.mark.django_db
def test_registration_creates_pending_record_with_hashed_password(
    csrf_client: Client,
) -> None:
    response = _register(csrf_client)
    assert response.status_code == 201
    assert _json(response) == {"status": "pending"}

    registration = StudentRegistration.objects.get()
    assert registration.email == "student@example.com"
    assert registration.name == "Ada Student"
    assert registration.status == StudentRegistration.Status.PENDING
    # Password is stored only as a Django hash — never the plaintext.
    assert registration.password_hash != PASSWORD
    assert PASSWORD not in registration.password_hash
    hasher = identify_hasher(registration.password_hash)
    algorithm = hasher.algorithm if hasher is not None else None
    assert algorithm is not None and algorithm.startswith("argon2")
    # No login account exists until instructor approval.
    assert not User.objects.filter(email="student@example.com").exists()
    # Submission is audited.
    assert registration.events.get().action == "submitted"


@pytest.mark.django_db
def test_registration_normalizes_email(csrf_client: Client) -> None:
    response = _register(csrf_client, email="  STUDENT@Example.COM ")
    assert response.status_code == 201
    assert StudentRegistration.objects.get().email == "student@example.com"


@pytest.mark.django_db
def test_registration_requires_csrf(csrf_client: Client) -> None:
    csrf_client.get(CSRF_URL)  # cookie present, no token header sent
    response = _register(csrf_client, csrf=False)
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"
    assert not StudentRegistration.objects.exists()


@pytest.mark.django_db
def test_registration_validates_schema(csrf_client: Client) -> None:
    response = _register(csrf_client, email="not-an-email")
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    assert "email" in response.json()["field_errors"]

    response = _register(csrf_client, name="")
    assert response.status_code == 400
    assert "name" in response.json()["field_errors"]

    # Django password validators reject weak/commonly-used passwords.
    response = _register(csrf_client, password="password")
    assert response.status_code == 400
    assert "password" in response.json()["field_errors"]
    assert not StudentRegistration.objects.exists()


@pytest.mark.django_db
def test_registration_is_throttled(db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from django.core.cache import cache

    from apps.accounts.api import RegistrationRateThrottle

    cache.clear()
    monkeypatch.setattr(RegistrationRateThrottle, "THROTTLE_RATES", {"registration": "2/min"})
    client = Client(enforce_csrf_checks=False)
    try:
        for _ in range(2):
            response = _register(client, email="t@example.com")
            assert response.status_code == 201
        response = _register(client)
        assert response.status_code == 429
        assert _json(response)["code"] == "throttled"
    finally:
        cache.clear()


@pytest.mark.django_db
def test_duplicate_registration_returns_uniform_response(csrf_client: Client) -> None:
    first = _register(csrf_client)
    second = _register(csrf_client, name="Different Name")
    assert first.status_code == 201
    assert second.status_code == 201
    assert _json(first) == _json(second) == {"status": "pending"}
    # The second submission did not create another row or overwrite data.
    assert StudentRegistration.objects.count() == 1
    assert StudentRegistration.objects.get().name == "Ada Student"


@pytest.mark.django_db
def test_registration_response_is_identical_for_known_and_unknown_emails(
    csrf_client: Client,
) -> None:
    """Anti-enumeration: an email with an existing staff account gets the
    same status/body as a never-seen email."""
    User.objects.create_user(email="staff@example.com", password="pw", is_staff=True)

    known = _register(csrf_client, email="staff@example.com")
    unknown = _register(csrf_client, email="fresh@example.com")
    assert known.status_code == unknown.status_code == 201
    assert _json(known) == _json(unknown) == {"status": "pending"}


@pytest.mark.django_db
def test_registration_rejects_email_outside_allowed_domain(csrf_client: Client) -> None:
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["example.edu"]):
        response = _register(csrf_client, email="student@other.edu")
        assert response.status_code == 400
        assert response.json()["code"] == "validation_error"
        assert response.json()["field_errors"]["email"] == [
            "Only email addresses at the allowed domain (@example.edu) may register."
        ]
        assert not StudentRegistration.objects.exists()


@pytest.mark.django_db
def test_registration_reports_email_and_password_errors_together(
    csrf_client: Client,
) -> None:
    """A disallowed domain and a weak password surface in the same 400 so
    the client can show every field error on one submission."""
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["example.edu"]):
        response = _register(csrf_client, email="student@other.edu", password="password")
    assert response.status_code == 400
    field_errors = response.json()["field_errors"]
    assert "email" in field_errors
    assert "password" in field_errors
    assert not StudentRegistration.objects.exists()


@pytest.mark.django_db
def test_registration_allows_allowed_domain_case_insensitive(csrf_client: Client) -> None:
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["Example.EDU"]):
        response = _register(csrf_client, email="  STUDENT@example.edu ")
        assert response.status_code == 201
        assert StudentRegistration.objects.get().email == "student@example.edu"


@pytest.mark.django_db
def test_registration_allows_any_configured_domain(csrf_client: Client) -> None:
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["example.edu", "Example.ORG"]):
        for email in ("a@example.edu", "b@EXAMPLE.org"):
            response = _register(csrf_client, email=email)
            assert response.status_code == 201
        response = _register(csrf_client, email="c@other.net")
        assert response.status_code == 400
        assert response.json()["field_errors"]["email"] == [
            "Only email addresses at the allowed domains (@example.edu, @example.org) may register."
        ]


@pytest.mark.django_db
def test_registration_domain_match_is_exact_not_suffix(csrf_client: Client) -> None:
    """Subdomains and lookalike suffixes do not satisfy the restriction."""
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["example.edu"]):
        for email in (
            "student@sub.example.edu",
            "student@notexample.edu",
            "student@example.edu.evil.com",
        ):
            response = _register(csrf_client, email=email)
            assert response.status_code == 400
            assert "email" in response.json()["field_errors"]
        assert not StudentRegistration.objects.exists()


@pytest.mark.django_db
def test_registration_domain_restriction_covers_existing_open_registration(
    csrf_client: Client,
) -> None:
    """The check runs before the idempotent-duplicate path, so an open
    registration created before the restriction was enabled cannot be
    re-submitted once the domain no longer matches."""
    assert _register(csrf_client, email="student@example.com").status_code == 201
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["other.edu"]):
        response = _register(csrf_client, email="student@example.com")
        assert response.status_code == 400
        assert "email" in response.json()["field_errors"]


@pytest.mark.django_db
def test_pending_registration_cannot_login(csrf_client: Client) -> None:
    assert _register(csrf_client).status_code == 201
    token = _csrf_token(csrf_client)
    response = csrf_client.post(
        LOGIN_URL,
        data=json.dumps({"email": "student@example.com", "password": PASSWORD}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == 401
    assert _json(response)["code"] == "authentication_failed"
