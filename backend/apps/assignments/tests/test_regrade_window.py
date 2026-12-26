"""Assignment regrade-request window override API tests."""

import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.projects.models import CodeProject
from apps.quizzes.models import Quiz

BASE = "/api/v1/courses/{course}/assignments/{assignment}/regrade-window/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101", regrade_request_window_days=10)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-rw1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


def _url(course: Course, assignment: Assignment) -> str:
    return BASE.format(course=course.pk, assignment=assignment.pk)


def _patch(client: Client, url: str, payload: dict[str, Any]) -> Any:
    return client.patch(url, data=json.dumps(payload), content_type="application/json")


def test_get_returns_override_and_course_default(
    course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client = Client()
    client.force_login(instructor)
    response = client.get(_url(course, assignment))
    assert response.status_code == 200
    body = response.json()
    assert body["regrade_request_window_days"] is None
    assert body["regrade_request_window_unlimited"] is False
    assert body["course_regrade_request_window_days"] == 10
    assert body["course_regrade_request_window_unlimited"] is False
    assert body["effective_kind"] == "limited"
    assert body["effective_days"] == 10


def test_patch_sets_and_clears_override(
    course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client = Client()
    client.force_login(instructor)

    response = _patch(
        client,
        _url(course, assignment),
        {"regrade_request_window_days": 3, "regrade_request_window_unlimited": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["regrade_request_window_days"] == 3
    assert body["regrade_request_window_unlimited"] is True
    assert body["effective_kind"] == "unlimited"

    # The frontend's unlimited payload clears days while keeping the flag.
    response = _patch(
        client,
        _url(course, assignment),
        {"regrade_request_window_days": None, "regrade_request_window_unlimited": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["regrade_request_window_days"] is None
    assert body["regrade_request_window_unlimited"] is True
    assert body["effective_kind"] == "unlimited"

    response = _patch(
        client,
        _url(course, assignment),
        {"regrade_request_window_days": None, "regrade_request_window_unlimited": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["regrade_request_window_days"] is None
    assert body["regrade_request_window_unlimited"] is False
    assert body["effective_kind"] == "limited"
    assert body["effective_days"] == 10


def test_patch_rejects_negative_days(
    course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client = Client()
    client.force_login(instructor)
    response = _patch(client, _url(course, assignment), {"regrade_request_window_days": -1})
    assert response.status_code == 400


def test_ta_can_patch_override(
    course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    client = Client()
    client.force_login(ta)
    response = _patch(client, _url(course, assignment), {"regrade_request_window_days": 3})
    assert response.status_code == 200
    assert response.json()["regrade_request_window_days"] == 3


def test_patch_non_member_gets_404(course: Course, assignment: Assignment) -> None:
    outsider = User.objects.create_user(email="outsider@example.com", password="pw")
    client = Client()
    client.force_login(outsider)
    response = _patch(client, _url(course, assignment), {"regrade_request_window_days": 3})
    assert response.status_code == 404


def test_patch_unlinked_assignment_max_points_with_window(
    course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client = Client()
    client.force_login(instructor)

    response = _patch(
        client,
        _url(course, assignment),
        {"regrade_request_window_days": 3, "points_possible": "12.5"},
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["points_possible"] == "12.50"
    assert body["lms_linked"] is False
    assert body["regrade_request_window_days"] == 3
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("12.50")
    assert assignment.regrade_request_window_days == 3


def test_patch_linked_assignment_max_points_rejected(
    course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client = Client()
    client.force_login(instructor)
    response = _patch(client, _url(course, assignment), {"points_possible": "12.50"})

    assert response.status_code == 400, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")


def test_ta_assignment_max_points_follows_grading_setup_policy(
    course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client = Client()
    client.force_login(ta)

    response = _patch(client, _url(course, assignment), {"points_possible": "11.00"})
    assert response.status_code == 403, response.content

    assignment.grading_setup_edit_policy = "all_staff"
    assignment.save(update_fields=["grading_setup_edit_policy"])
    response = _patch(client, _url(course, assignment), {"points_possible": "11.00"})
    assert response.status_code == 200, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("11.00")


def test_assignment_max_points_rejects_after_grading_started(
    course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    assignment.lms_linked = False
    assignment.grading_started_at = timezone.now()
    assignment.save(update_fields=["lms_linked", "grading_started_at"])
    client = Client()
    client.force_login(instructor)

    response = _patch(client, _url(course, assignment), {"points_possible": "12.50"})

    assert response.status_code == 400, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")


def test_ta_quiz_and_project_max_points_are_staffwide_on_assignment_endpoint(
    course: Course, ta: User, members: None
) -> None:
    client = Client()
    client.force_login(ta)

    for index, profile_model in enumerate((Quiz, CodeProject)):
        assignment = Assignment.objects.create(
            course=course,
            external_assignment_id=f"local-staffwide-{index}",
            name=f"Local {index}",
            points_possible=Decimal("10"),
            lms_linked=False,
        )
        if profile_model is Quiz:
            Quiz.objects.create(course=course, assignment=assignment)
        else:
            CodeProject.objects.create(course=course, assignment=assignment)

        response = _patch(client, _url(course, assignment), {"points_possible": "11.00"})

        assert response.status_code == 200, response.content
        assignment.refresh_from_db()
        assert assignment.points_possible == Decimal("11.00")
