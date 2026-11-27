"""Anonymous-grading course setting tests (ADR 0065).

Covers: per-course random identifier generation, ``Enrollment.display_name``
toggle semantics, the settings API write path, staff roster anonymization,
and learner views keeping real names.
"""

import json
import re
from typing import Any, cast

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Enrollment, LmsConnection, Student

ANON_RE = re.compile(r"^[A-Z0-9]{4} [A-Z0-9]{4}$")


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://anon.fake.invalid",
    )


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def enrollment(db: None, course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-1", name="Real Name"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get("/api/v1/auth/csrf/")
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": _csrf_token(client)}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str) -> None:
    response = _send(client, "POST", "/api/v1/auth/login/", {"email": email, "password": "pw"})
    assert response.status_code == 200


def _settings_url(course: Course) -> str:
    return f"/api/v1/courses/{course.pk}/settings/"


def _roster_url(course: Course) -> str:
    return f"/api/v1/courses/{course.pk}/roster/"


def test_anon_id_generated_on_save(enrollment: Enrollment) -> None:
    enrollment.refresh_from_db()
    assert ANON_RE.match(enrollment.anon_id)


def test_anon_ids_unique_within_course(course: Course, connection: LmsConnection) -> None:
    ids = set()
    for i in range(25):
        student = Student.objects.create(
            connection=connection, provider_user_id=f"stu-{i}", name=f"Student {i}"
        )
        enrollment = Enrollment.objects.create(course=course, student=student)
        assert ANON_RE.match(enrollment.anon_id)
        assert enrollment.anon_id not in ids
        ids.add(enrollment.anon_id)


def test_display_name_follows_course_toggle(course: Course, enrollment: Enrollment) -> None:
    assert enrollment.display_name == "Real Name"
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    enrollment.refresh_from_db()
    assert enrollment.display_name == enrollment.anon_id
    assert enrollment.display_name != "Real Name"
    course.anonymous_grading = False
    course.save(update_fields=["anonymous_grading"])
    enrollment.refresh_from_db()
    assert enrollment.display_name == "Real Name"


def test_settings_patch_toggles_anonymous_grading(
    csrf_client: Client, instructor: User, course: Course
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(csrf_client, "PATCH", _settings_url(course), {"anonymous_grading": True})
    assert response.status_code == 200
    assert _json(response)["anonymous_grading"] is True
    course.refresh_from_db()
    assert course.anonymous_grading is True


def test_settings_patch_anonymous_grading_outsider_rejected(
    csrf_client: Client, outsider: User, course: Course
) -> None:
    _login(csrf_client, "outsider@example.com")
    response = _send(csrf_client, "PATCH", _settings_url(course), {"anonymous_grading": True})
    assert response.status_code == 404


def test_roster_anonymizes_names_when_enabled(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    _login(csrf_client, "instructor@example.com")
    before = _json(csrf_client.get(_roster_url(course)))
    assert before["results"][0]["student_name"] == "Real Name"

    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    after = _json(csrf_client.get(_roster_url(course)))
    row = after["results"][0]
    assert row["student_name"] == enrollment.anon_id
    assert "Real Name" not in json.dumps(after)


def test_roster_search_matches_anon_id_when_enabled(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    _login(csrf_client, "instructor@example.com")
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    enrollment.refresh_from_db()
    fragment = enrollment.anon_id.split(" ")[0]
    response = _json(csrf_client.get(_roster_url(course), {"q": fragment}))
    assert response["count"] == 1


def test_roster_search_by_real_name_returns_nothing_when_enabled(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    """Searching a real name must not deanonymize: only the displayed
    anon id is searchable while the toggle is on."""
    _login(csrf_client, "instructor@example.com")
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    response = _json(csrf_client.get(_roster_url(course), {"q": "Real Name"}))
    assert response["count"] == 0


def test_settings_patch_anonymous_grading_ta_rejected(csrf_client: Client, course: Course) -> None:
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")
    response = _send(csrf_client, "PATCH", _settings_url(course), {"anonymous_grading": True})
    assert response.status_code == 403
