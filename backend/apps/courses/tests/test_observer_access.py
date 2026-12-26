"""Observer delegated-access API and authorization tests (ADR 0137)."""

import json
import uuid
from typing import Any, cast

import pytest
from django.test import Client

from apps.accounts.models import PasswordResetRequest, User
from apps.courses import services
from apps.courses.models import (
    Course,
    CourseMember,
    CourseObserverGrant,
    CourseObserverTarget,
)
from apps.lms.models import Enrollment, Student

CSRF_URL = "/api/v1/auth/csrf/"


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


def _json(response: Any) -> Any:
    return json.loads(response.content)


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    kwargs["HTTP_X_CSRFTOKEN"] = _csrf_token(client)
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str, password: str = "pw") -> None:
    response = _send(client, "POST", "/api/v1/auth/login/", {"email": email, "password": password})
    assert response.status_code == 200


def _enrollment(course: Course, name: str, *, active: bool = True) -> Enrollment:
    student = Student.objects.create(
        provider_user_id=f"native-{uuid.uuid4()}",
        name=name,
        manually_added=True,
    )
    return Enrollment.objects.create(
        course=course,
        student=student,
        state=Enrollment.State.ACTIVE if active else Enrollment.State.INACTIVE,
    )


def _observer_user(email: str = "observer@example.com") -> User:
    return User.objects.create_user(email=email, password="pw")


def _manual_grant(course: Course, user: User, enrollment: Enrollment) -> CourseObserverGrant:
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=user,
        source=CourseObserverGrant.Source.MANUAL,
    )
    CourseObserverTarget.objects.create(grant=grant, enrollment=enrollment)
    return grant


def _exams_url(course: Course, enrollment: Enrollment | None = None) -> str:
    base = f"/api/v1/learner/courses/{course.pk}/exams/"
    if enrollment is not None:
        return f"{base}?observed_enrollment={enrollment.pk}"
    return base


@pytest.mark.django_db
def test_manual_observer_add_creates_passwordless_account_grant_and_reset(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    _login(csrf_client, instructor.email)

    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{course.pk}/roster/observers/",
        {
            "name": "Sam Observer",
            "email": "Observer@Example.com",
            "enrollment_ids": [enrollment.pk],
        },
    )

    assert response.status_code == 201
    payload = _json(response)
    assert payload["account_created"] is True
    assert payload["password_reset_queued"] is True
    user = User.objects.get(email="observer@example.com")
    assert user.is_active is True
    assert not user.has_usable_password()
    grant = CourseObserverGrant.objects.get(course=course, user=user)
    assert grant.source == CourseObserverGrant.Source.MANUAL
    assert list(grant.targets.values_list("enrollment_id", flat=True)) == [enrollment.pk]
    assert PasswordResetRequest.objects.filter(user=user).exists()
    assert grant.events.filter(action="created").exists()


@pytest.mark.django_db
def test_observer_management_is_instructor_only(
    csrf_client: Client, course: Course, instructor: User, ta: User
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, ta.email)

    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{course.pk}/roster/observers/",
        {
            "name": "Sam Observer",
            "email": "observer@example.com",
            "enrollment_ids": [enrollment.pk],
        },
    )

    assert response.status_code == 403
    assert not User.objects.filter(email="observer@example.com").exists()


@pytest.mark.django_db
def test_observer_list_selection_and_explicit_target_reads(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    other = _enrollment(course, "Blake Doe")
    observer = _observer_user()
    _manual_grant(course, observer, enrollment)
    _login(csrf_client, observer.email)

    response = csrf_client.get("/api/v1/observer/courses/")
    assert response.status_code == 200
    rows = _json(response)
    assert rows == [
        {
            "id": str(course.pk),
            "name": course.display_name,
            "targets": [{"enrollment_id": enrollment.pk, "student_name": "Alex Doe"}],
        }
    ]

    assert csrf_client.get(_exams_url(course, enrollment)).status_code == 200
    # Without the explicit target the caller's own (nonexistent) learner
    # registration boundary still applies.
    assert csrf_client.get(_exams_url(course)).status_code == 404
    # A valid grant does not cover other students in the course.
    assert csrf_client.get(_exams_url(course, other)).status_code == 404
    malformed = csrf_client.get(
        f"/api/v1/learner/courses/{course.pk}/exams/?observed_enrollment=abc"
    )
    assert malformed.status_code == 400


@pytest.mark.django_db
def test_observer_revocation_inactive_and_cross_course_targets_fail_closed(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    inactive = _enrollment(course, "Blake Doe", active=False)
    other_course = Course.objects.create(name="Chemistry 202")
    foreign = _enrollment(other_course, "Casey Doe")
    observer = _observer_user()
    grant = _manual_grant(course, observer, enrollment)
    CourseObserverTarget.objects.create(grant=grant, enrollment=inactive)
    _login(csrf_client, observer.email)

    assert csrf_client.get(_exams_url(course, inactive)).status_code == 404
    assert csrf_client.get(_exams_url(course, foreign)).status_code == 404

    grant.state = CourseObserverGrant.State.INACTIVE
    grant.save(update_fields=["state"])
    assert csrf_client.get(_exams_url(course, enrollment)).status_code == 404


@pytest.mark.django_db
def test_observer_unsafe_learner_requests_are_rejected_before_mutation(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    observer = _observer_user()
    _manual_grant(course, observer, enrollment)
    _login(csrf_client, observer.email)

    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/learner/courses/{course.pk}/assignments/999/group/members/?observed_enrollment={enrollment.pk}",
        {"enrollment_id": enrollment.pk},
    )

    assert response.status_code == 403
    assert _json(response)["detail"] == "Observed student views are read-only."


@pytest.mark.django_db
def test_provider_observer_has_no_default_targets_and_uses_explicit_targets(
    csrf_client: Client, course: Course
) -> None:
    first = _enrollment(course, "Alex Doe")
    second = _enrollment(course, "Blake Doe")
    observer = _observer_user()
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=observer,
        source=CourseObserverGrant.Source.PROVIDER,
        provider_user_id="provider-observer-1",
    )
    _login(csrf_client, observer.email)

    # LMS provisioning alone deliberately observes nobody.
    assert csrf_client.get(_exams_url(course, first)).status_code == 404
    assert csrf_client.get(_exams_url(course, second)).status_code == 404
    response = csrf_client.get("/api/v1/observer/courses/")
    assert response.status_code == 200
    assert _json(response)[0]["targets"] == []

    CourseObserverTarget.objects.create(grant=grant, enrollment=first)
    assert csrf_client.get(_exams_url(course, first)).status_code == 200
    assert csrf_client.get(_exams_url(course, second)).status_code == 404

    # New active learners are not covered unless staff explicitly target them.
    third = _enrollment(course, "Casey Doe")
    assert services.observer_enrollment_for(observer, course, third.pk) is None

    response = csrf_client.get("/api/v1/observer/courses/")
    assert response.status_code == 200
    assert _json(response)[0]["targets"] == [
        {"enrollment_id": first.pk, "student_name": "Alex Doe"}
    ]


@pytest.mark.django_db
def test_sync_provider_observer_validates_email_and_reuses_accounts(course: Course) -> None:
    from dataclasses import dataclass

    from django.utils import timezone

    from apps.lms.models import LmsConnection

    owner = User.objects.create_user(email="owner@example.com", password="pw")
    connection = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
    )

    @dataclass(frozen=True)
    class ProviderUserLike:
        provider_user_id: str
        name: str
        login_id: str

    invalid = ProviderUserLike("po-invalid", "Sam Observer", "not-an-email")
    assert (
        services.sync_provider_observer(
            course=course, connection=connection, provider_user=invalid, now=timezone.now()
        )
        is False
    )
    assert not User.objects.filter(email="not-an-email").exists()

    valid = ProviderUserLike("po-valid", "Sam Observer", "observer@example.com")
    assert (
        services.sync_provider_observer(
            course=course, connection=connection, provider_user=valid, now=timezone.now()
        )
        is True
    )
    user = User.objects.get(email="observer@example.com")
    assert not user.has_usable_password()
    assert PasswordResetRequest.objects.filter(user=user).exists()
    grant = CourseObserverGrant.objects.get(course=course, user=user)
    assert grant.source == CourseObserverGrant.Source.PROVIDER
    assert grant.targets.count() == 0

    # Re-sync reuses the account/grant and does not queue another first-account reset.
    reset_count = PasswordResetRequest.objects.filter(user=user).count()
    assert (
        services.sync_provider_observer(
            course=course, connection=connection, provider_user=valid, now=timezone.now()
        )
        is True
    )
    assert PasswordResetRequest.objects.filter(user=user).count() == reset_count


@pytest.mark.django_db
def test_observer_representative_project_pdf_and_exam_mutations_are_rejected(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    observer = _observer_user()
    _manual_grant(course, observer, enrollment)
    _login(csrf_client, observer.email)
    q = f"?observed_enrollment={enrollment.pk}"
    base = f"/api/v1/learner/courses/{course.pk}"
    cases = [
        ("POST", f"{base}/code-projects/999/submissions/{q}", {}),
        ("POST", f"{base}/code-projects/999/group/members/{q}", {"enrollment_id": enrollment.pk}),
        ("DELETE", f"{base}/code-projects/999/group/members/{enrollment.pk}/{q}", None),
        (
            "POST",
            f"{base}/code-projects/999/submissions/999/regrade-requests/{q}",
            {"target_kind": "test", "target_ref": "1", "reason": "review"},
        ),
        ("POST", f"{base}/assignments/999/submission/{q}", {}),
        ("PUT", f"{base}/assignments/999/selections/{q}", {"question_id": 1, "pages": [1]}),
        (
            "POST",
            f"{base}/assignments/999/regrade-requests/{q}",
            {"question_id": 1, "reason": "review"},
        ),
        ("POST", f"{base}/exams/999/regrade-requests/{q}", {"question_id": 1, "reason": "review"}),
    ]

    statuses = []
    for method, url, payload in cases:
        response = _send(csrf_client, method, url, payload)
        statuses.append(response.status_code)

    assert statuses == [403] * len(cases)


@pytest.mark.django_db
def test_instructor_can_edit_provider_observer_targets_and_clear_selection(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    first = _enrollment(course, "Alex Doe")
    second = _enrollment(course, "Blake Doe")
    observer = _observer_user()
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=observer,
        source=CourseObserverGrant.Source.PROVIDER,
        provider_user_id="provider-observer-1",
    )
    _login(csrf_client, instructor.email)
    url = f"/api/v1/courses/{course.pk}/roster/observers/{grant.pk}/"

    response = _send(csrf_client, "PATCH", url, {"enrollment_ids": [first.pk, second.pk]})
    assert response.status_code == 200
    assert list(
        grant.targets.order_by("enrollment_id").values_list("enrollment_id", flat=True)
    ) == [
        first.pk,
        second.pk,
    ]
    event = grant.events.filter(action="updated").latest("id")
    assert event.target_enrollment_ids == [first.pk, second.pk]

    # An empty replacement is valid: it returns the observer to the default
    # no-student state without deleting the LMS-backed grant lifecycle row.
    response = _send(csrf_client, "PATCH", url, {"enrollment_ids": []})
    assert response.status_code == 200
    assert grant.targets.count() == 0
    assert _json(response)["targets"] == []


@pytest.mark.django_db
def test_inactive_provider_observer_cannot_be_reactivated_by_target_edit(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    observer = _observer_user()
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=observer,
        source=CourseObserverGrant.Source.PROVIDER,
        state=CourseObserverGrant.State.INACTIVE,
        provider_user_id="provider-observer-1",
    )
    _login(csrf_client, instructor.email)

    response = _send(
        csrf_client,
        "PATCH",
        f"/api/v1/courses/{course.pk}/roster/observers/{grant.pk}/",
        {"enrollment_ids": [enrollment.pk]},
    )

    assert response.status_code == 400
    grant.refresh_from_db()
    assert grant.state == CourseObserverGrant.State.INACTIVE
    assert grant.targets.count() == 0


@pytest.mark.django_db
def test_provider_observer_cannot_be_revoked_through_manual_revoke_endpoint(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    observer = _observer_user()
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=observer,
        source=CourseObserverGrant.Source.PROVIDER,
        provider_user_id="provider-observer-1",
    )
    _login(csrf_client, instructor.email)

    response = _send(
        csrf_client,
        "DELETE",
        f"/api/v1/courses/{course.pk}/roster/observers/{grant.pk}/",
    )

    assert response.status_code == 400
    grant.refresh_from_db()
    assert grant.state == CourseObserverGrant.State.ACTIVE


@pytest.mark.django_db
def test_observer_grant_response_includes_user_name(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """Contract regression: the roster row must carry the display name."""
    enrollment = _enrollment(course, "Alex Doe")
    _login(csrf_client, instructor.email)
    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{course.pk}/roster/observers/",
        {
            "name": "Sam Observer",
            "email": "named-observer@example.com",
            "enrollment_ids": [enrollment.pk],
        },
    )
    assert response.status_code == 201

    response = csrf_client.get(f"/api/v1/courses/{course.pk}/roster/observers/")
    assert response.status_code == 200
    rows = _json(response)
    row = rows["results"][0] if isinstance(rows, dict) and "results" in rows else rows[0]
    assert row["user_name"] == "Sam Observer"
    assert row["user_email"] == "named-observer@example.com"


@pytest.mark.django_db
def test_multiple_observers_can_observe_the_same_student(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    enrollment = _enrollment(course, "Alex Doe")
    _login(csrf_client, instructor.email)
    for email in ("first-observer@example.com", "second-observer@example.com"):
        response = _send(
            csrf_client,
            "POST",
            f"/api/v1/courses/{course.pk}/roster/observers/",
            {"name": "Observer", "email": email, "enrollment_ids": [enrollment.pk]},
        )
        assert response.status_code == 201

    for email in ("first-observer@example.com", "second-observer@example.com"):
        user = User.objects.get(email=email)
        assert services.observer_enrollment_for(user, course, enrollment.pk) is not None
    assert (
        CourseObserverGrant.objects.filter(course=course, targets__enrollment=enrollment).count()
        == 2
    )
