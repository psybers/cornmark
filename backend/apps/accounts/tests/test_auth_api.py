"""Authentication API tests: CSRF bootstrap, login/logout/me, sessions."""

import json
from datetime import datetime, timedelta
from typing import Any, cast

import pytest
from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.utils import timezone

from apps.accounts.models import (
    CourseJoinRequest,
    PasswordResetRequest,
    StudentRegistration,
    StudentRegistrationEvent,
    User,
)
from apps.courses.models import Course, CourseMember
from apps.lms.models import Enrollment, LmsConnection, Student

LOGIN_URL = "/api/v1/auth/login/"
LOGOUT_URL = "/api/v1/auth/logout/"
ME_URL = "/api/v1/auth/me/"
PASSWORD_URL = "/api/v1/auth/me/password/"
CSRF_URL = "/api/v1/auth/csrf/"


@pytest.fixture
def user(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="correct-horse")


@pytest.fixture
def csrf_client() -> Client:
    """Client that enforces CSRF like a real browser."""
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    assert "csrftoken" in response.cookies
    return str(_json(response)["csrf_token"])


def _post_json(
    client: Client, url: str, payload: dict[str, str], csrf_token: str | None = None
) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": csrf_token} if csrf_token else {}
    return client.post(
        url,
        data=json.dumps(payload),
        content_type="application/json",
        **cast(Any, kwargs),
    )


def _login(
    client: Client, email: str = "instructor@example.com", password: str = "correct-horse"
) -> Any:
    return _post_json(
        client,
        LOGIN_URL,
        {"email": email, "password": password},
        csrf_token=_csrf_token(client),
    )


def test_csrf_bootstrap_sets_cookie_and_returns_token(csrf_client: Client) -> None:
    response = csrf_client.get(CSRF_URL)
    assert response.status_code == 200
    assert _json(response)["csrf_token"]
    assert "csrftoken" in response.cookies


@pytest.mark.django_db
def test_login_success_sets_session_and_returns_user(csrf_client: Client, user: User) -> None:
    response = _login(csrf_client)
    assert response.status_code == 200
    body = _json(response)
    assert body["email"] == "instructor@example.com"
    assert body["id"] == str(user.pk)
    assert "sessionid" in response.cookies
    # Session identifiers must never appear in response bodies.
    assert response.cookies["sessionid"].value not in str(body)

    me = csrf_client.get(ME_URL)
    assert me.status_code == 200
    assert _json(me)["email"] == "instructor@example.com"


@pytest.mark.django_db
def test_login_normalizes_email_case(csrf_client: Client, user: User) -> None:
    response = _login(csrf_client, email="  INSTRUCTOR@Example.COM ")
    assert response.status_code == 200


@pytest.mark.django_db
def test_login_wrong_password_is_401_envelope(csrf_client: Client, user: User) -> None:
    response = _login(csrf_client, password="wrong")
    assert response.status_code == 401
    assert _json(response)["code"] == "authentication_failed"


@pytest.mark.django_db
def test_login_without_csrf_token_is_rejected(csrf_client: Client, user: User) -> None:
    csrf_client.get(CSRF_URL)  # cookie present, but no token header sent
    response = _post_json(
        csrf_client, LOGIN_URL, {"email": "instructor@example.com", "password": "correct-horse"}
    )
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_login_with_invalid_csrf_token_is_rejected(csrf_client: Client, user: User) -> None:
    csrf_client.get(CSRF_URL)
    response = _post_json(
        csrf_client,
        LOGIN_URL,
        {"email": "instructor@example.com", "password": "correct-horse"},
        csrf_token="bogus-token",
    )
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_me_reports_is_learner(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    assert _json(csrf_client.get(ME_URL))["is_learner"] is False

    StudentRegistration.objects.create(
        email="pending@example.com",
        name="Pending",
        password_hash=make_password("pw"),
        status=StudentRegistration.Status.PENDING,
    )
    assert _json(csrf_client.get(ME_URL))["is_learner"] is False

    registration = StudentRegistration.objects.create(
        email=user.email,
        name="Learner",
        password_hash=make_password("pw"),
        status=StudentRegistration.Status.APPROVED,
        user=user,
    )
    course = Course.objects.create(name="Bio")
    lms_connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-owner@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://course.fake.invalid",
    )
    course.lms_connection = lms_connection
    course.save()
    student = Student.objects.create(connection=lms_connection, provider_user_id="s1")
    enrollment = Enrollment.objects.create(course=course, student=student)
    CourseJoinRequest.objects.create(
        registration=registration,
        course=course,
        enrollment=enrollment,
        status=CourseJoinRequest.Status.APPROVED,
    )
    assert _json(csrf_client.get(ME_URL))["is_learner"] is True

    # A course membership (instructor/TA) is never a learner account.
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.TA)
    assert _json(csrf_client.get(ME_URL))["is_learner"] is False


@pytest.mark.django_db
def test_me_requires_authentication() -> None:
    response = Client().get(ME_URL)
    assert response.status_code == 401
    assert _json(response)["code"] == "unauthenticated"


def _patch_json(
    client: Client, url: str, payload: dict[str, Any], csrf_token: str | None = None
) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": csrf_token} if csrf_token else {}
    return client.patch(
        url,
        data=json.dumps(payload),
        content_type="application/json",
        **cast(Any, kwargs),
    )


@pytest.mark.django_db
def test_patch_me_updates_display_name(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"first_name": "  Ada ", "last_name": "Lovelace"},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["first_name"] == "Ada"
    assert body["last_name"] == "Lovelace"
    user.refresh_from_db()
    assert user.first_name == "Ada"
    assert user.last_name == "Lovelace"


@pytest.mark.django_db
def test_patch_me_partial_update_keeps_other_name(csrf_client: Client, user: User) -> None:
    user.first_name = "Ada"
    user.last_name = "Lovelace"
    user.save(update_fields=["first_name", "last_name"])
    csrf_client.force_login(user)
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"first_name": "Augusta"},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["first_name"] == "Augusta"
    assert body["last_name"] == "Lovelace"


@pytest.mark.django_db
def test_me_response_includes_keyboard_shortcut_preference(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = csrf_client.get(ME_URL)
    assert response.status_code == 200
    assert _json(response)["keyboard_shortcuts_enabled"] is True


@pytest.mark.django_db
def test_patch_me_updates_keyboard_shortcut_preference(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"keyboard_shortcuts_enabled": False},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 200
    assert _json(response)["keyboard_shortcuts_enabled"] is False
    user.refresh_from_db()
    assert user.keyboard_shortcuts_enabled is False

    # A name-only patch must not reset the preference.
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"first_name": "Ada"},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.keyboard_shortcuts_enabled is False


@pytest.mark.django_db
def test_patch_me_rejects_non_boolean_keyboard_shortcut_preference(
    csrf_client: Client, user: User
) -> None:
    csrf_client.force_login(user)
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"keyboard_shortcuts_enabled": "sometimes"},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_patch_me_rejects_overlong_name(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"first_name": "x" * 151},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 400
    assert _json(response)["code"] == "validation_error"


@pytest.mark.django_db
def test_patch_me_cannot_change_email_or_privileges(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _patch_json(
        csrf_client,
        ME_URL,
        {"email": "other@example.com", "is_superuser": True, "first_name": "Ada"},
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.email == "instructor@example.com"
    assert user.is_superuser is False


@pytest.mark.django_db
def test_patch_me_requires_authentication_and_csrf() -> None:
    client = Client()
    assert client.patch(ME_URL, data="{}", content_type="application/json").status_code == 401
    csrf_client = Client(enforce_csrf_checks=True)
    user = User.objects.create_user(email="nocsrf@example.com", password="pw")
    csrf_client.force_login(user)
    response = _patch_json(csrf_client, ME_URL, {"first_name": "Ada"})
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_logout_revokes_session(csrf_client: Client, user: User) -> None:
    assert _login(csrf_client).status_code == 200
    token = _csrf_token(csrf_client)
    response = csrf_client.post(LOGOUT_URL, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 204
    assert csrf_client.get(ME_URL).status_code == 401


@pytest.mark.django_db
def test_expired_session_fails(csrf_client: Client, user: User) -> None:
    assert _login(csrf_client).status_code == 200
    session_key = csrf_client.cookies["sessionid"].value
    session = Session.objects.get(session_key=session_key)
    session.expire_date = timezone.now() - timedelta(seconds=1)
    session.save()
    assert csrf_client.get(ME_URL).status_code == 401


@pytest.mark.django_db
def test_login_is_throttled(db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from django.core.cache import cache

    from apps.accounts.api import LoginRateThrottle

    User.objects.create_user(email="t@example.com", password="pw")
    client = Client(enforce_csrf_checks=False)
    cache.clear()  # earlier tests' login attempts share the throttle history
    # THROTTLE_RATES is bound at class definition, so patch it directly.
    monkeypatch.setattr(LoginRateThrottle, "THROTTLE_RATES", {"login": "2/min"})
    try:
        for _ in range(2):
            response = client.post(LOGIN_URL, {"email": "t@example.com", "password": "bad"})
            assert response.status_code == 401
        response = client.post(LOGIN_URL, {"email": "t@example.com", "password": "bad"})
        assert response.status_code == 429
        assert _json(response)["code"] == "throttled"
    finally:
        cache.clear()


@pytest.mark.django_db
def test_passwords_use_argon2id(user: User) -> None:
    assert user.password is not None
    algorithm = identify_hasher(user.password).algorithm
    assert algorithm is not None and algorithm.startswith("argon2")


@pytest.mark.django_db
def test_inactive_user_cannot_login(csrf_client: Client) -> None:
    User.objects.create_user(email="off@example.com", password="pw", is_active=False)
    response = _login(csrf_client, email="off@example.com", password="pw")
    assert response.status_code == 401


def _change_password(
    client: Client,
    current: str,
    new: str,
    confirm: str | None = None,
    csrf_token: str | None = None,
) -> Any:
    return _post_json(
        client,
        PASSWORD_URL,
        {
            "current_password": current,
            "new_password": new,
            "new_password_confirm": confirm if confirm is not None else new,
        },
        csrf_token=csrf_token,
    )


@pytest.mark.django_db
def test_change_password_success(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "correct-horse",
        "a-brand-new-passphrase",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 204
    user.refresh_from_db()
    assert user.check_password("a-brand-new-passphrase")
    assert not user.check_password("correct-horse")
    # The session survives the credential change.
    assert csrf_client.get(ME_URL).status_code == 200


@pytest.mark.django_db
def test_change_password_invalidates_other_sessions(csrf_client: Client, user: User) -> None:
    """Session auth stores the password hash, so a change must log out
    every session except the one that made it."""
    other = Client(enforce_csrf_checks=True)
    other.force_login(user)
    assert other.get(ME_URL).status_code == 200

    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "correct-horse",
        "a-brand-new-passphrase",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 204
    assert other.get(ME_URL).status_code == 401


@pytest.mark.django_db
def test_change_password_is_throttled_per_account(
    csrf_client: Client, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.core.cache import cache

    from apps.accounts.api import PasswordChangeThrottle

    csrf_client.force_login(user)
    cache.clear()
    monkeypatch.setattr(PasswordChangeThrottle, "THROTTLE_RATES", {"password_change": "2/min"})
    try:
        for _ in range(2):
            response = _change_password(
                csrf_client,
                "wrong-password",
                "a-brand-new-passphrase",
                csrf_token=_csrf_token(csrf_client),
            )
            assert response.status_code == 400
        response = _change_password(
            csrf_client,
            "wrong-password",
            "a-brand-new-passphrase",
            csrf_token=_csrf_token(csrf_client),
        )
        assert response.status_code == 429
        assert _json(response)["code"] == "throttled"
    finally:
        cache.clear()


@pytest.mark.django_db
def test_change_password_wrong_current_is_400(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "not-the-password",
        "a-brand-new-passphrase",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 400
    body = _json(response)
    assert body["code"] == "validation_error"
    assert "current_password" in body["field_errors"]
    user.refresh_from_db()
    assert user.check_password("correct-horse")


@pytest.mark.django_db
def test_change_password_mismatched_confirmation_is_400(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "correct-horse",
        "a-brand-new-passphrase",
        confirm="different-passphrase",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 400
    body = _json(response)
    assert "new_password_confirm" in body["field_errors"]
    user.refresh_from_db()
    assert user.check_password("correct-horse")


@pytest.mark.django_db
def test_change_password_weak_password_is_400(csrf_client: Client, user: User) -> None:
    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "correct-horse",
        "12345678",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 400
    body = _json(response)
    assert "new_password" in body["field_errors"]
    user.refresh_from_db()
    assert user.check_password("correct-horse")


@pytest.mark.django_db
def test_change_password_requires_authentication_and_csrf(user: User) -> None:
    client = Client()
    assert client.post(PASSWORD_URL, data="{}", content_type="application/json").status_code == 401
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(user)
    response = _change_password(csrf_client, "correct-horse", "a-brand-new-passphrase")
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_change_password_syncs_open_registration_hash(csrf_client: Client, user: User) -> None:
    """An approved learner claim's stored hash must track the account
    password, or anonymous join reuse would fail its password proof."""
    registration = StudentRegistration.objects.create(
        email=user.email,
        name="Learner",
        password_hash=make_password("old-registration-pass"),
        status=StudentRegistration.Status.APPROVED,
        user=user,
    )
    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "correct-horse",
        "a-brand-new-passphrase",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 204
    registration.refresh_from_db()
    assert check_password("a-brand-new-passphrase", registration.password_hash)
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.EDITED, detail="password changed"
    ).exists()


@pytest.mark.django_db
def test_change_password_leaves_closed_registration_hash_alone(
    csrf_client: Client, user: User
) -> None:
    registration = StudentRegistration.objects.create(
        email=user.email,
        name="Learner",
        password_hash=make_password("submitted-pass"),
        status=StudentRegistration.Status.REVOKED,
        user=user,
    )
    original_hash = registration.password_hash
    csrf_client.force_login(user)
    response = _change_password(
        csrf_client,
        "correct-horse",
        "a-brand-new-passphrase",
        csrf_token=_csrf_token(csrf_client),
    )
    assert response.status_code == 204
    registration.refresh_from_db()
    assert registration.password_hash == original_hash


@pytest.mark.django_db
def test_authenticated_login_attempts_are_throttled(
    csrf_client: Client, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing session must not bypass the per-IP login throttle."""
    from django.core.cache import cache

    from apps.accounts.api import LoginRateThrottle

    cache.clear()
    monkeypatch.setattr(LoginRateThrottle, "THROTTLE_RATES", {"login": "2/min"})
    try:
        assert _login(csrf_client).status_code == 200  # session now authenticated
        # Second attempt while authenticated is still allowed (2/min)...
        assert _login(csrf_client).status_code == 200
        # ...but the third exceeds the limit.
        response = _login(csrf_client)
        assert response.status_code == 429
        assert _json(response)["code"] == "throttled"
    finally:
        cache.clear()


PASSWORD_RESET_URL = "/api/v1/auth/password-reset/"
PASSWORD_RESET_CONFIRM_URL = "/api/v1/auth/password-reset/confirm/"


def _request_reset(client: Client, email: str) -> Any:
    # Tests run inside an outer transaction, so execute the post-commit
    # publication callback the way autocommit production requests do. Under
    # eager Celery the delivery task then runs synchronously; production
    # publishes it to RabbitMQ for asynchronous worker delivery.
    with TestCase.captureOnCommitCallbacks(execute=True):
        return _post_json(
            client,
            PASSWORD_RESET_URL,
            {"email": email},
            csrf_token=_csrf_token(client),
        )


@pytest.mark.django_db
def test_password_reset_request_is_uniform_for_unknown_and_known_email(
    csrf_client: Client, user: User
) -> None:
    from django.core import mail

    unknown = _request_reset(csrf_client, "missing@example.com")
    assert unknown.status_code == 200
    assert len(mail.outbox) == 0
    unknown_request = PasswordResetRequest.objects.get(user__isnull=True)
    assert unknown_request.processed_at is not None
    assert unknown_request.dispatch_pending is False

    known = _request_reset(csrf_client, "  INSTRUCTOR@Example.COM ")
    assert known.status_code == 200
    assert _json(known) == _json(unknown)
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [user.email]
    assert "/reset-password/" in mail.outbox[0].body
    assert "http://testserver/reset-password/" in mail.outbox[0].body
    known_request = PasswordResetRequest.objects.get(user=user)
    assert known_request.processed_at is not None
    assert known_request.dispatch_pending is False


@pytest.mark.django_db
def test_password_reset_email_uses_configured_app_origin(
    csrf_client: Client, user: User, settings: Any
) -> None:
    from django.core import mail

    settings.APP_ORIGIN = "https://cornmark.example.test"
    response = _request_reset(csrf_client, user.email)
    assert response.status_code == 200
    assert len(mail.outbox) == 1
    assert "https://cornmark.example.test/reset-password/" in mail.outbox[0].body


@pytest.mark.django_db
def test_password_reset_request_does_not_email_inactive_or_missing_accounts(
    csrf_client: Client, user: User
) -> None:
    from django.core import mail

    user.is_active = False
    user.save(update_fields=["is_active"])
    response = _request_reset(csrf_client, user.email)
    assert response.status_code == 200
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_password_reset_worker_rechecks_inactive_user(user: User) -> None:
    from django.core import mail

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    user.is_active = False
    user.save(update_fields=["is_active"])

    assert account_services.process_password_reset_request(reset_request.pk) is True
    assert len(mail.outbox) == 0
    reset_request.refresh_from_db()
    assert reset_request.processed_at is not None


@pytest.mark.django_db
def test_password_reset_worker_ignores_deleted_user_intent(user: User) -> None:
    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    reset_request_id = reset_request.pk
    user.delete()

    assert account_services.process_password_reset_request(reset_request_id) is False
    assert not PasswordResetRequest.objects.filter(pk=reset_request_id).exists()


@pytest.mark.django_db
def test_password_reset_request_requires_csrf(csrf_client: Client, user: User) -> None:
    csrf_client.get(CSRF_URL)
    response = _post_json(csrf_client, PASSWORD_RESET_URL, {"email": user.email})
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_password_reset_request_survives_mail_failure_without_disclosure(
    csrf_client: Client, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    monkeypatch.setattr(
        "apps.accounts.services.send_mail", Mock(side_effect=RuntimeError("smtp unavailable"))
    )
    response = _request_reset(csrf_client, user.email)
    assert response.status_code == 200
    assert "If an account exists" in _json(response)["detail"]
    reset_request = PasswordResetRequest.objects.get(user=user)
    assert reset_request.processed_at is None
    assert reset_request.failed_at is None
    assert reset_request.send_attempts == 1
    assert reset_request.next_retry_at is not None
    assert reset_request.dispatch_pending is True


@pytest.mark.django_db
def test_password_reset_smtp_retry_success_records_send(user: User) -> None:
    from django.core import mail

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        send_attempts=1,
        next_retry_at=timezone.now() - timedelta(seconds=1),
    )
    assert account_services.process_password_reset_request(reset_request.pk) is True
    assert len(mail.outbox) == 1
    reset_request.refresh_from_db()
    assert reset_request.processed_at is not None
    assert reset_request.email_sent_at is not None
    assert reset_request.failed_at is None


@pytest.mark.django_db
def test_password_reset_smtp_failure_is_bounded(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    monkeypatch.setattr(
        account_services,
        "send_mail",
        Mock(side_effect=RuntimeError("smtp unavailable")),
    )
    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        send_attempts=account_services.PASSWORD_RESET_MAX_SEND_ATTEMPTS - 1,
    )
    assert account_services.process_password_reset_request(reset_request.pk) is False
    reset_request.refresh_from_db()
    assert reset_request.failed_at is not None
    assert reset_request.processed_at is None
    assert reset_request.dispatch_pending is False
    assert reset_request.send_attempts == account_services.PASSWORD_RESET_MAX_SEND_ATTEMPTS


@pytest.mark.django_db
def test_password_reset_resend_cooldown_suppresses_duplicate_email(user: User) -> None:
    from django.core import mail

    from apps.accounts import services as account_services

    now = timezone.now()
    PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        dispatch_pending=False,
        email_sent_at=now,
        processed_at=now,
    )
    reset_request = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    assert account_services.process_password_reset_request(reset_request.pk) is True
    assert len(mail.outbox) == 0
    reset_request.refresh_from_db()
    assert reset_request.processed_at is not None
    assert reset_request.email_sent_at is None


@pytest.mark.django_db
def test_password_reset_oldest_open_intent_wins_coalescing(user: User) -> None:
    from django.core import mail

    from apps.accounts import services as account_services

    older = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    newer = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")

    assert account_services.process_password_reset_request(newer.pk) is False
    assert len(mail.outbox) == 0
    newer.refresh_from_db()
    assert newer.processed_at is None
    assert newer.next_retry_at is not None

    assert account_services.process_password_reset_request(older.pk) is True
    assert len(mail.outbox) == 1
    PasswordResetRequest.objects.filter(pk=newer.pk).update(
        next_retry_at=timezone.now() - timedelta(seconds=1)
    )
    assert account_services.process_password_reset_request(newer.pk) is True
    assert len(mail.outbox) == 1
    newer.refresh_from_db()
    assert newer.processed_at is not None
    assert newer.email_sent_at is None


@pytest.mark.django_db
def test_password_reset_coalescing_waits_for_failed_older_send(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A newer request must not be discarded when the older coalescing winner
    terminally fails; it remains retryable and can deliver after failure."""
    from django.core import mail
    from django.core.mail import send_mail as django_send_mail

    from apps.accounts import services as account_services

    real_send_mail = django_send_mail
    attempts = 0

    def flaky_send_mail(*args: Any, **kwargs: Any) -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("smtp unavailable")
        return real_send_mail(*args, **kwargs)

    monkeypatch.setattr("apps.accounts.services.send_mail", flaky_send_mail)
    older = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        send_attempts=account_services.PASSWORD_RESET_MAX_SEND_ATTEMPTS - 1,
    )
    newer = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")

    assert account_services.process_password_reset_request(newer.pk) is False
    newer.refresh_from_db()
    assert newer.processed_at is None
    assert len(mail.outbox) == 0

    assert account_services.process_password_reset_request(older.pk) is False
    older.refresh_from_db()
    assert older.failed_at is not None

    PasswordResetRequest.objects.filter(pk=newer.pk).update(
        next_retry_at=timezone.now() - timedelta(seconds=1)
    )
    assert account_services.process_password_reset_request(newer.pk) is True
    assert len(mail.outbox) == 1
    newer.refresh_from_db()
    assert newer.processed_at is not None
    assert newer.email_sent_at is not None


@pytest.mark.django_db
def test_password_reset_publication_is_fenced_for_concurrent_sweepers(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second sweeper-facing dispatch sees the first attempt timestamp and
    does not enqueue another broker message inside the publication backoff."""
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    delay = Mock()
    monkeypatch.setattr("apps.accounts.tasks.send_password_reset.delay", delay)
    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        last_dispatch_at=timezone.now(),
    )
    account_services.dispatch_password_reset(reset_request.pk)
    delay.assert_not_called()
    reset_request.refresh_from_db()
    assert reset_request.last_dispatch_at is not None


@pytest.mark.django_db
def test_password_reset_sweeper_republishes_stale_publication(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    delay = Mock()
    monkeypatch.setattr("apps.accounts.tasks.send_password_reset.delay", delay)
    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        last_dispatch_at=timezone.now()
        - account_services.PASSWORD_RESET_DISPATCH_BACKOFF
        - timedelta(seconds=1),
    )
    account_services.dispatch_password_reset(reset_request.pk)
    delay.assert_called_once_with(reset_request.pk)


@pytest.mark.django_db
def test_password_reset_same_delivery_reclaims_abandoned_fresh_lease(user: User) -> None:
    """RabbitMQ redelivers an unacked message with its original Celery task
    ID; that delivery must not be ACKed as a no-op merely because the dead
    worker's lease is still fresh."""
    from django.core import mail

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        processing_started_at=timezone.now(),
        processing_task_id="celery-task-1",
    )
    assert (
        account_services.process_password_reset_request(
            reset_request.pk, processing_task_id="celery-task-1"
        )
        is True
    )
    assert len(mail.outbox) == 1


@pytest.mark.django_db(transaction=True)
def test_password_reset_independent_connection_race_has_one_claim_winner() -> None:
    """Two separate broker messages racing on independent PostgreSQL
    connections cannot both claim/send the same reset row."""
    import threading

    from django.core import mail

    from apps.accounts import services as account_services

    user = User.objects.create_user(email="race-reset@example.com", password="old-pass")
    reset_request = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    barrier = threading.Barrier(2)
    outcomes: list[bool] = []

    def worker(task_id: str) -> None:
        from django.db import connections

        try:
            barrier.wait()
            outcomes.append(
                account_services.process_password_reset_request(
                    reset_request.pk, processing_task_id=task_id
                )
            )
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(f"task-{idx}",)) for idx in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert sorted(outcomes) == [False, True]
    assert len(mail.outbox) == 1


@pytest.mark.django_db
def test_password_reset_due_retry_publication_is_not_repeated_each_sweep(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    delay = Mock()
    monkeypatch.setattr("apps.accounts.tasks.send_password_reset.delay", delay)
    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        last_dispatch_at=timezone.now(),
        next_retry_at=timezone.now() - timedelta(seconds=1),
    )
    account_services.dispatch_password_reset(reset_request.pk)
    assert delay.call_count == 1
    reset_request.refresh_from_db()
    assert reset_request.next_retry_at is None

    account_services.dispatch_password_reset(reset_request.pk)
    assert delay.call_count == 1


@pytest.mark.django_db
def test_password_reset_active_processing_claim_blocks_duplicate(user: User) -> None:
    from django.core import mail

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        dispatch_pending=False,
        processing_started_at=timezone.now(),
    )
    assert account_services.process_password_reset_request(reset_request.pk) is False
    assert len(mail.outbox) == 0


def _reset_token(user: User) -> tuple[str, str]:
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return uid, default_token_generator.make_token(user)


def _confirm_reset(
    client: Client,
    uid: str,
    token: str,
    password: str = "a-reset-passphrase",
    confirm: str | None = None,
) -> Any:
    return _post_json(
        client,
        PASSWORD_RESET_CONFIRM_URL,
        {
            "uid": uid,
            "token": token,
            "new_password": password,
            "new_password_confirm": password if confirm is None else confirm,
        },
        csrf_token=_csrf_token(client),
    )


@pytest.mark.django_db
def test_password_reset_token_expires_at_configured_timeout(
    csrf_client: Client, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.contrib.auth.tokens import default_token_generator

    uid, token = _reset_token(user)
    monkeypatch.setattr(
        default_token_generator,
        "_now",
        lambda: datetime.now() + timedelta(hours=1, seconds=1),
    )
    response = _confirm_reset(csrf_client, uid, token)
    assert response.status_code == 400
    assert _json(response)["code"] == "validation_error"


@pytest.mark.django_db
def test_password_reset_confirm_changes_password_and_allows_login(
    csrf_client: Client, user: User
) -> None:
    uid, token = _reset_token(user)
    response = _confirm_reset(csrf_client, uid, token)
    assert response.status_code == 204
    user.refresh_from_db()
    assert user.check_password("a-reset-passphrase")
    assert _login(csrf_client, password="correct-horse").status_code == 401
    assert _login(csrf_client, password="a-reset-passphrase").status_code == 200


@pytest.mark.django_db
def test_password_reset_invalidates_existing_sessions(csrf_client: Client, user: User) -> None:
    other = Client(enforce_csrf_checks=True)
    other.force_login(user)
    assert other.get(ME_URL).status_code == 200

    uid, token = _reset_token(user)
    assert _confirm_reset(csrf_client, uid, token).status_code == 204
    assert other.get(ME_URL).status_code == 401


@pytest.mark.django_db
def test_password_reset_token_is_single_use(csrf_client: Client, user: User) -> None:
    uid, token = _reset_token(user)
    assert _confirm_reset(csrf_client, uid, token).status_code == 204
    response = _confirm_reset(csrf_client, uid, token, password="another-reset-passphrase")
    assert response.status_code == 400
    user.refresh_from_db()
    assert user.check_password("a-reset-passphrase")


@pytest.mark.django_db
def test_password_reset_confirm_rejects_decodable_nonnumeric_and_oversized_uids(
    csrf_client: Client, user: User
) -> None:
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    malformed_uid = urlsafe_base64_encode(force_bytes("abc"))
    oversized_uid = urlsafe_base64_encode(force_bytes(str(9223372036854775808)))
    _, token = _reset_token(user)
    for uid in (malformed_uid, oversized_uid):
        response = _confirm_reset(csrf_client, uid, token)
        assert response.status_code == 400
        assert "invalid or expired" in _json(response)["detail"]


@pytest.mark.django_db
def test_password_reset_confirm_applies_user_attribute_password_validation(
    csrf_client: Client, user: User
) -> None:
    """Validators that depend on the resolved account (notably email/name
    similarity) must not be bypassed by serializer-only validation."""
    uid, token = _reset_token(user)
    response = _confirm_reset(csrf_client, uid, token, password="instructor1")
    assert response.status_code == 400
    assert "new_password" in _json(response)["field_errors"]
    user.refresh_from_db()
    assert user.check_password("correct-horse")


@pytest.mark.django_db
def test_password_reset_confirm_rejects_invalid_uid_and_token_uniformly(
    csrf_client: Client, user: User
) -> None:
    uid, token = _reset_token(user)
    invalid_uid = _confirm_reset(csrf_client, "not-a-uid", token)
    invalid_token = _confirm_reset(csrf_client, uid, "not-a-token")
    assert invalid_uid.status_code == 400
    assert invalid_token.status_code == 400
    assert _json(invalid_uid)["detail"] == _json(invalid_token)["detail"]
    assert "invalid or expired" in _json(invalid_token)["detail"]


@pytest.mark.django_db
def test_password_reset_confirm_validates_password_and_confirmation(
    csrf_client: Client, user: User
) -> None:
    uid, token = _reset_token(user)
    mismatch = _confirm_reset(csrf_client, uid, token, confirm="different-passphrase")
    assert mismatch.status_code == 400
    assert "new_password_confirm" in _json(mismatch)["field_errors"]

    weak = _confirm_reset(csrf_client, uid, token, password="12345678")
    assert weak.status_code == 400
    assert "new_password" in _json(weak)["field_errors"]
    user.refresh_from_db()
    assert user.check_password("correct-horse")


@pytest.mark.django_db
def test_password_reset_confirm_syncs_open_registration_hash(
    csrf_client: Client, user: User
) -> None:
    registration = StudentRegistration.objects.create(
        email=user.email,
        name="Learner",
        password_hash=make_password("correct-horse"),
        status=StudentRegistration.Status.APPROVED,
        user=user,
    )
    uid, token = _reset_token(user)
    assert _confirm_reset(csrf_client, uid, token).status_code == 204
    registration.refresh_from_db()
    assert check_password("a-reset-passphrase", registration.password_hash)


@pytest.mark.django_db
def test_password_reset_confirm_requires_csrf(csrf_client: Client, user: User) -> None:
    uid, token = _reset_token(user)
    csrf_client.get(CSRF_URL)
    response = _post_json(
        csrf_client,
        PASSWORD_RESET_CONFIRM_URL,
        {
            "uid": uid,
            "token": token,
            "new_password": "a-reset-passphrase",
            "new_password_confirm": "a-reset-passphrase",
        },
    )
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_password_reset_requests_are_throttled_per_ip(
    csrf_client: Client, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.core.cache import cache

    from apps.accounts.api import PasswordResetRateThrottle

    cache.clear()
    monkeypatch.setattr(PasswordResetRateThrottle, "THROTTLE_RATES", {"password_reset": "2/min"})
    try:
        assert _request_reset(csrf_client, user.email).status_code == 200
        assert _request_reset(csrf_client, "missing@example.com").status_code == 200
        response = _request_reset(csrf_client, user.email)
        assert response.status_code == 429
        assert _json(response)["code"] == "throttled"
    finally:
        cache.clear()


@pytest.mark.django_db
def test_password_reset_publication_failure_leaves_recoverable_intent(
    csrf_client: Client, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from django.core import mail

    monkeypatch.setattr(
        "apps.accounts.tasks.send_password_reset.delay",
        Mock(side_effect=RuntimeError("broker unavailable")),
    )
    response = _request_reset(csrf_client, user.email)
    assert response.status_code == 200
    reset_request = PasswordResetRequest.objects.get(user=user)
    assert reset_request.dispatch_pending is True
    assert reset_request.processed_at is None
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_password_reset_sweep_republishes_stale_intents(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        created_at=timezone.now() - timedelta(minutes=2)
    )
    dispatch = Mock()
    monkeypatch.setattr(account_services, "dispatch_password_reset", dispatch)

    assert account_services.sweep_password_reset_dispatches() == 1
    dispatch.assert_called_once_with(reset_request.pk)


@pytest.mark.django_db
def test_password_reset_sweep_backs_off_recent_dispatch_attempts(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(user=user, app_origin="http://testserver")
    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        created_at=timezone.now() - timedelta(minutes=2),
        last_dispatch_at=timezone.now(),
    )
    dispatch = Mock()
    monkeypatch.setattr(account_services, "dispatch_password_reset", dispatch)
    assert account_services.sweep_password_reset_dispatches() == 0
    dispatch.assert_not_called()

    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        last_dispatch_at=timezone.now()
        - account_services.PASSWORD_RESET_DISPATCH_BACKOFF
        - timedelta(seconds=1)
    )
    assert account_services.sweep_password_reset_dispatches() == 1
    dispatch.assert_called_once_with(reset_request.pk)


@pytest.mark.django_db
def test_password_reset_sweep_recovers_stale_processing_claim(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        dispatch_pending=False,
    )
    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        created_at=timezone.now() - timedelta(minutes=30),
        processing_started_at=timezone.now()
        - account_services.PASSWORD_RESET_PROCESSING_LEASE
        - timedelta(seconds=1),
    )
    dispatch = Mock()
    monkeypatch.setattr(account_services, "dispatch_password_reset", dispatch)
    assert account_services.sweep_password_reset_dispatches() == 1
    dispatch.assert_called_once_with(reset_request.pk)


@pytest.mark.django_db
def test_password_reset_sweep_republishes_due_smtp_retry(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        send_attempts=1,
        next_retry_at=timezone.now() - timedelta(seconds=1),
    )
    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        created_at=timezone.now() - timedelta(minutes=2),
        last_dispatch_at=timezone.now(),
    )
    dispatch = Mock()
    monkeypatch.setattr(account_services, "dispatch_password_reset", dispatch)
    assert account_services.sweep_password_reset_dispatches() == 1
    dispatch.assert_called_once_with(reset_request.pk)


@pytest.mark.django_db
def test_password_reset_sweep_purges_old_terminal_rows(user: User) -> None:
    from apps.accounts import services as account_services

    reset_request = PasswordResetRequest.objects.create(
        user=user,
        app_origin="http://testserver",
        dispatch_pending=False,
    )
    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        processed_at=timezone.now()
        - account_services.PASSWORD_RESET_TERMINAL_RETENTION
        - timedelta(seconds=1)
    )
    assert account_services.sweep_password_reset_dispatches() == 0
    assert not PasswordResetRequest.objects.filter(pk=reset_request.pk).exists()


@pytest.mark.django_db
def test_password_reset_duplicate_delivery_is_idempotent_after_processing(
    csrf_client: Client, user: User
) -> None:
    from django.core import mail

    from apps.accounts import services as account_services

    assert _request_reset(csrf_client, user.email).status_code == 200
    reset_request = PasswordResetRequest.objects.get(user=user)
    assert len(mail.outbox) == 1
    assert account_services.process_password_reset_request(reset_request.pk) is False
    assert len(mail.outbox) == 1
