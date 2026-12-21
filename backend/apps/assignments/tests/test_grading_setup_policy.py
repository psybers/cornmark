"""Grading-setup authoring policy: course default + assignment override (ADR 0133)."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments import services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _questions_url(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/outline/questions/"


def _publish_url(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/outline/publish/"


def _policy_url(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/grading-setup-edit-policy/"


def _create_question(client: Client, course: Course, assignment: Assignment) -> Any:
    return client.post(
        _questions_url(course, assignment),
        {"title": "Q1", "points": "10.00"},
        content_type="application/json",
    )


@pytest.mark.django_db
def test_ta_blocked_by_default_policy(
    course: Course, assignment: Assignment, instructor: User, ta: User, members: None
) -> None:
    assert _create_question(_client(ta), course, assignment).status_code == 403
    assert _create_question(_client(instructor), course, assignment).status_code == 201


@pytest.mark.django_db
def test_ta_allowed_when_course_policy_all_staff(
    course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    course.grading_setup_edit_policy = "all_staff"
    course.save(update_fields=["grading_setup_edit_policy"])
    assert _create_question(_client(ta), course, assignment).status_code == 201


@pytest.mark.django_db
def test_assignment_override_widens_restrictive_course_default(
    course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    assignment.grading_setup_edit_policy = "all_staff"
    assignment.save(update_fields=["grading_setup_edit_policy"])
    assert _create_question(_client(ta), course, assignment).status_code == 201


@pytest.mark.django_db
def test_assignment_override_restricts_permissive_course_default(
    course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    course.grading_setup_edit_policy = "all_staff"
    course.save(update_fields=["grading_setup_edit_policy"])
    assignment.grading_setup_edit_policy = "instructors_only"
    assignment.save(update_fields=["grading_setup_edit_policy"])
    assert _create_question(_client(ta), course, assignment).status_code == 403


@pytest.mark.django_db
def test_null_override_inherits_course_default_live(
    course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    client = _client(ta)
    assert _create_question(client, course, assignment).status_code == 403
    course.grading_setup_edit_policy = "all_staff"
    course.save(update_fields=["grading_setup_edit_policy"])
    assert _create_question(client, course, assignment).status_code == 201


@pytest.mark.django_db
def test_ta_can_publish_under_all_staff_policy(
    course: Course, assignment: Assignment, instructor: User, ta: User, members: None
) -> None:
    course.grading_setup_edit_policy = "all_staff"
    course.save(update_fields=["grading_setup_edit_policy"])
    instructor_client = _client(instructor)
    response = instructor_client.post(
        _questions_url(course, assignment),
        {"title": "Q1", "points": "10.00"},
        content_type="application/json",
    )
    assert response.status_code == 201
    services.create_rubric_entry(
        question=Question.objects.get(assignment=assignment),
        kind="item",
        title="Item",
        points=Decimal("1.00"),
    )
    response = _client(ta).post(
        _publish_url(course, assignment), {}, content_type="application/json"
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_policy_endpoint_get_reports_capability(
    course: Course, assignment: Assignment, instructor: User, ta: User, members: None
) -> None:
    response = _client(ta).get(_policy_url(course, assignment))
    assert response.status_code == 200
    body = response.json()
    assert body["grading_setup_edit_policy"] is None
    assert body["course_grading_setup_edit_policy"] == "instructors_only"
    assert body["effective_grading_setup_edit_policy"] == "instructors_only"
    assert body["can_edit_grading_setup"] is False
    response = _client(instructor).get(_policy_url(course, assignment))
    assert response.json()["can_edit_grading_setup"] is True


@pytest.mark.django_db
def test_policy_endpoint_patch_instructor_only(
    course: Course, assignment: Assignment, instructor: User, ta: User, members: None
) -> None:
    response = _client(ta).patch(
        _policy_url(course, assignment),
        {"grading_setup_edit_policy": "all_staff"},
        content_type="application/json",
    )
    assert response.status_code == 403

    client = _client(instructor)
    response = client.patch(
        _policy_url(course, assignment),
        {"grading_setup_edit_policy": "all_staff"},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["effective_grading_setup_edit_policy"] == "all_staff"
    assignment.refresh_from_db()
    assert assignment.grading_setup_edit_policy == "all_staff"

    # Null clears the override so the course default applies again.
    response = client.patch(
        _policy_url(course, assignment),
        {"grading_setup_edit_policy": None},
        content_type="application/json",
    )
    assert response.status_code == 200
    assignment.refresh_from_db()
    assert assignment.grading_setup_edit_policy is None


@pytest.mark.django_db
def test_course_settings_roundtrip_and_instructor_only(
    course: Course, instructor: User, ta: User, members: None
) -> None:
    url = f"/api/v1/courses/{course.pk}/settings/"
    response = _client(instructor).patch(
        url, {"grading_setup_edit_policy": "all_staff"}, content_type="application/json"
    )
    assert response.status_code == 200
    assert response.json()["grading_setup_edit_policy"] == "all_staff"
    course.refresh_from_db()
    assert course.grading_setup_edit_policy == "all_staff"

    # The settings mutation endpoint stays instructor-only regardless of policy.
    response = _client(ta).patch(
        url, {"grading_setup_edit_policy": "instructors_only"}, content_type="application/json"
    )
    assert response.status_code == 403
    # TAs can still read the setting.
    response = _client(ta).get(url)
    assert response.status_code == 200
    assert response.json()["grading_setup_edit_policy"] == "all_staff"
