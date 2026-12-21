"""Course settings API tests.

Covers: member-readable effective settings + LMS defaults, instructor-only
writes, override/clear-to-default semantics, validation, and the
effective-name propagation into course serialization.
"""

import json
from typing import Any, cast

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember, parse_term_name

COURSES_URL = "/api/v1/courses/"
CSRF_URL = "/api/v1/auth/csrf/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(
        name="Biology 101",
        lms_description="Cells and genetics (from Canvas).",
        lms_term="fall",
        lms_year=2025,
    )
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _send(
    client: Client,
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": _csrf_token(client)}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str, password: str = "pw") -> None:
    response = _send(
        client,
        "POST",
        "/api/v1/auth/login/",
        {"email": email, "password": password},
    )
    assert response.status_code == 200


def _settings_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/settings/"


# --- reads -----------------------------------------------------------------


@pytest.mark.django_db
def test_settings_read_shows_lms_defaults_for_members(
    csrf_client: Client, course: Course, ta: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")
    response = csrf_client.get(_settings_url(course))
    assert response.status_code == 200
    body = _json(response)
    assert body == {
        "name": "Biology 101",
        "description": "Cells and genetics (from Canvas).",
        "term": "fall",
        "year": 2025,
        "lms_name": "Biology 101",
        "lms_description": "Cells and genetics (from Canvas).",
        "lms_term": "fall",
        "lms_year": 2025,
        "anonymous_grading": False,
        "regrade_request_window_days": 14,
        "regrade_request_window_unlimited": False,
        "rubric_default_scoring_mode": "additive",
        "rubric_default_allow_negative": False,
        "rubric_default_allow_over_max": False,
        "grading_setup_edit_policy": "instructors_only",
        "grade_release_policy": "all_staff",
        "grade_export_policy": "all_staff",
        "extension_management_policy": "instructors_only",
        "roster_update_policy": "all_staff",
    }


@pytest.mark.django_db
def test_settings_read_requires_membership(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_settings_url(course)).status_code == 404


@pytest.mark.django_db
def test_settings_read_unauthenticated(client: Client, course: Course) -> None:
    response = client.get(_settings_url(course))
    assert response.status_code == 401


# --- writes ----------------------------------------------------------------


@pytest.mark.django_db
def test_instructor_overrides_all_fields(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "PATCH",
        _settings_url(course),
        {
            "name": "Bio 101 (renamed)",
            "description": "Our own description.",
            "term": "spring",
            "year": 2026,
        },
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["name"] == "Bio 101 (renamed)"
    assert body["description"] == "Our own description."
    assert body["term"] == "spring"
    assert body["year"] == 2026
    # LMS defaults remain untouched for fallback/display.
    assert body["lms_name"] == "Biology 101"
    assert body["lms_term"] == "fall"

    course.refresh_from_db()
    assert course.name_override == "Bio 101 (renamed)"
    assert course.term_override == "spring"
    assert course.lms_term == "fall"


@pytest.mark.django_db
def test_instructor_updates_rubric_defaults(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "PATCH",
        _settings_url(course),
        {
            "rubric_default_scoring_mode": "deductive",
            "rubric_default_allow_negative": True,
            "rubric_default_allow_over_max": True,
        },
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["rubric_default_scoring_mode"] == "deductive"
    assert body["rubric_default_allow_negative"] is True
    assert body["rubric_default_allow_over_max"] is True

    course.refresh_from_db()
    assert course.rubric_default_scoring_mode == "deductive"
    assert course.rubric_default_allow_negative is True
    assert course.rubric_default_allow_over_max is True


@pytest.mark.django_db
def test_instructor_updates_staff_action_policies(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "PATCH",
        _settings_url(course),
        {
            "grade_release_policy": "instructors_only",
            "grade_export_policy": "instructors_only",
            "extension_management_policy": "all_staff",
            "roster_update_policy": "instructors_only",
        },
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["grade_release_policy"] == "instructors_only"
    assert body["grade_export_policy"] == "instructors_only"
    assert body["extension_management_policy"] == "all_staff"
    assert body["roster_update_policy"] == "instructors_only"

    course.refresh_from_db()
    assert course.grade_release_policy == "instructors_only"
    assert course.grade_export_policy == "instructors_only"
    assert course.extension_management_policy == "all_staff"
    assert course.roster_update_policy == "instructors_only"


@pytest.mark.django_db
def test_staff_action_policy_validation_rejects_bad_values(
    csrf_client: Client, course: Course
) -> None:
    _login(csrf_client, "instructor@example.com")
    for field in (
        "grade_release_policy",
        "grade_export_policy",
        "extension_management_policy",
        "roster_update_policy",
    ):
        response = _send(csrf_client, "PATCH", _settings_url(course), {field: "students"})
        assert response.status_code == 400, field
        assert response.json()["code"] == "validation_error"


@pytest.mark.django_db
def test_instructor_updates_regrade_request_window(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "PATCH",
        _settings_url(course),
        {"regrade_request_window_days": 21},
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["regrade_request_window_days"] == 21
    assert body["regrade_request_window_unlimited"] is False
    course.refresh_from_db()
    assert course.regrade_request_window_days == 21

    response = _send(
        csrf_client,
        "PATCH",
        _settings_url(course),
        {"regrade_request_window_unlimited": True},
    )
    assert response.status_code == 200
    assert _json(response)["regrade_request_window_unlimited"] is True


@pytest.mark.django_db
def test_regrade_request_window_rejects_invalid_days(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    for bad in (-1, 1.5, None):
        response = _send(
            csrf_client,
            "PATCH",
            _settings_url(course),
            {"regrade_request_window_days": bad},
        )
        assert response.status_code == 400, bad


@pytest.mark.django_db
def test_partial_update_leaves_other_overrides(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    _send(csrf_client, "PATCH", _settings_url(course), {"term": "winter", "year": 2027})
    response = _send(csrf_client, "PATCH", _settings_url(course), {"year": 2028})
    assert response.status_code == 200
    body = _json(response)
    assert body["term"] == "winter"
    assert body["year"] == 2028


@pytest.mark.django_db
def test_null_clears_override_back_to_lms_default(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    _send(csrf_client, "PATCH", _settings_url(course), {"term": "winter"})
    response = _send(csrf_client, "PATCH", _settings_url(course), {"term": None})
    assert response.status_code == 200
    body = _json(response)
    assert body["term"] == "fall"  # back to the LMS default
    course.refresh_from_db()
    assert course.term_override is None


@pytest.mark.django_db
def test_value_equal_to_lms_default_is_not_stored_as_override(
    csrf_client: Client, course: Course
) -> None:
    """Submitting the current LMS value keeps the field tracking syncs."""
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "PATCH",
        _settings_url(course),
        {"name": "Biology 101", "description": "Cells and genetics (from Canvas)."},
    )
    assert response.status_code == 200
    course.refresh_from_db()
    assert course.name_override is None
    assert course.description_override is None


@pytest.mark.django_db
def test_blank_description_is_a_valid_explicit_override(
    csrf_client: Client, course: Course
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(csrf_client, "PATCH", _settings_url(course), {"description": ""})
    assert response.status_code == 200
    assert _json(response)["description"] == ""
    course.refresh_from_db()
    assert course.description_override == ""


@pytest.mark.django_db
def test_settings_validation_rejects_bad_values(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    for payload in (
        {"term": "autumn"},  # not a CornMark term choice
        {"year": 1800},
        {"year": "not-a-year"},
        {"name": ""},
        {"rubric_default_scoring_mode": "weighted"},
    ):
        response = _send(csrf_client, "PATCH", _settings_url(course), payload)
        assert response.status_code == 400, payload
        assert _json(response)["code"] == "validation_error"


@pytest.mark.django_db
def test_ta_cannot_write_settings(csrf_client: Client, course: Course, ta: User) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")
    response = _send(csrf_client, "PATCH", _settings_url(course), {"name": "Nope"})
    assert response.status_code == 403
    course.refresh_from_db()
    assert course.name_override is None


@pytest.mark.django_db
def test_outsider_cannot_write_settings(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    _login(csrf_client, "outsider@example.com")
    response = _send(csrf_client, "PATCH", _settings_url(course), {"name": "Nope"})
    assert response.status_code == 404


@pytest.mark.django_db
def test_settings_write_requires_csrf(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    response = csrf_client.patch(
        _settings_url(course),
        data=json.dumps({"name": "No CSRF"}),
        content_type="application/json",
    )
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


# --- effective values in course serialization -------------------------------


@pytest.mark.django_db
def test_course_serialization_uses_effective_settings(csrf_client: Client, course: Course) -> None:
    Course.objects.filter(pk=course.pk).update(
        name_override="Bio 101 (renamed)",
        description_override="Custom description.",
        term_override="spring",
        year_override=2026,
    )
    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/")
    assert response.status_code == 200
    body = _json(response)
    assert body["name"] == "Bio 101 (renamed)"
    assert body["description"] == "Custom description."
    assert body["term"] == "spring"
    assert body["year"] == 2026

    listing = _json(csrf_client.get(COURSES_URL))
    assert listing["results"][0]["name"] == "Bio 101 (renamed)"


# --- provider term parsing --------------------------------------------------


@pytest.mark.parametrize(
    ("term_name", "expected"),
    [
        ("Fall 2025", ("fall", 2025)),
        ("Spring 2026", ("spring", 2026)),
        ("2026 Winter Term", ("winter", 2026)),
        ("Summer", ("summer", None)),
        ("Autumn 2024", ("fall", 2024)),
        ("Grade 10", ("", None)),
        ("2025-2026", ("", 2025)),
        (None, ("", None)),
        ("", ("", None)),
    ],
)
def test_parse_term_name(term_name: str | None, expected: tuple[str, int | None]) -> None:
    assert parse_term_name(term_name) == expected
