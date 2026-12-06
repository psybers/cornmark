"""Exam grade-release endpoint tests (ADR 0070).

``GET/POST .../grading/release/`` is the staff control that opens the
learner exam grade view course-wide. Any course member (instructor or
TA) may release; release is permanent-open and idempotent, and it is
independent of review approval and Canvas export.
"""

from decimal import Decimal

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments.services import create_question
from apps.courses.models import Course, CourseMember
from apps.grading.models import ExamGradeRelease
from apps.lms.models import Assignment

RELEASE_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/release/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="ri@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="rt@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="ro@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-release",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def exam(assignment: Assignment) -> Assignment:
    create_question(assignment=assignment, title="Part A", points=Decimal("10.00"))
    return assignment


def _url(course: Course, assignment: Assignment) -> str:
    return RELEASE_URL.format(course=course.pk, assignment=assignment.pk)


@pytest.mark.django_db
def test_release_state_starts_unreleased(
    client: Client, course: Course, instructor: User, members: None, assignment: Assignment
) -> None:
    client.force_login(instructor)
    doc = client.get(_url(course, assignment)).json()
    assert doc == {
        "released": False,
        "released_at": None,
        "released_by_email": None,
        # No exam or PDF-assignment signals on this fixture → unsupported.
        "supported": False,
        "pdf_id": None,
    }


@pytest.mark.django_db
def test_instructor_and_ta_can_release_idempotently(
    client: Client,
    course: Course,
    instructor: User,
    ta: User,
    members: None,
    exam: Assignment,
) -> None:
    client.force_login(instructor)
    first = client.post(_url(course, exam))
    assert first.status_code == 200
    doc = first.json()
    assert doc["released"] is True
    assert doc["released_by_email"] == "ri@example.com"
    assert doc["released_at"] is not None

    # A second release (even by a different member) returns the same row.
    client.force_login(ta)
    second = client.post(_url(course, exam))
    assert second.status_code == 200
    assert second.json()["released_by_email"] == "ri@example.com"
    assert ExamGradeRelease.objects.filter(assignment=exam).count() == 1

    client.force_login(instructor)
    assert client.get(_url(course, exam)).json()["released"] is True


@pytest.mark.django_db
def test_release_rejected_for_non_exam_assignment(
    client: Client,
    course: Course,
    instructor: User,
    members: None,
    assignment: Assignment,
) -> None:
    """A plain Canvas assignment can never surface learner grades, so
    releasing it is rejected rather than leaving a misleading row."""
    client.force_login(instructor)
    response = client.post(_url(course, assignment))
    assert response.status_code == 400
    assert not ExamGradeRelease.objects.exists()


@pytest.mark.django_db
def test_release_denied_for_non_members(
    client: Client, course: Course, outsider: User, members: None, assignment: Assignment
) -> None:
    client.force_login(outsider)
    assert client.get(_url(course, assignment)).status_code == 404
    assert client.post(_url(course, assignment)).status_code == 404
    assert not ExamGradeRelease.objects.exists()


@pytest.mark.django_db
def test_release_does_not_require_review_or_export(
    client: Client,
    course: Course,
    instructor: User,
    members: None,
    exam: Assignment,
) -> None:
    """Release is a manual staff decision — no approval/export precondition."""
    client.force_login(instructor)
    assert client.post(_url(course, exam)).status_code == 200
