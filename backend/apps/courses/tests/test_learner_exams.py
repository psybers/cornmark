"""Learner exam-list endpoint tests.

Covers the learner-scoped ``/api/v1/learner/courses/{id}/exams/`` read
model: exam-mapped assignment discovery mirrors the staff signals, scope
stays behind the ADR 0038 approved-enrollment link, and ``grade_released``
reflects an accepted export item for the caller's own submission only.
"""

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading.models import ExportBatch, ExportItem
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student, Submission
from apps.projects.models import CodeProject

EXAMS_URL = "/api/v1/learner/courses/{course}/exams/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner-exams.fake.invalid",
    )


@pytest.fixture
def enrollment(db: None, course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-1", name="Roster Student"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def learner(db: None, enrollment: Enrollment) -> tuple[User, Enrollment]:
    user = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Learner")
    return user, enrollment


def _exam_assignment(course: Course, name: str = "Midterm", **kwargs: Any) -> Assignment:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-{name.lower().replace(' ', '-')}",
        name=name,
        points_possible=Decimal("100.00"),
        **kwargs,
    )
    # Any outline node marks the assignment as exam-mapped for learners,
    # matching the staff CourseDetailPage ``isExamMapped`` signal.
    Question.objects.create(assignment=assignment, title="Question 1", points=Decimal("5.00"))
    return assignment


def _submission(enrollment: Enrollment, assignment: Assignment) -> Submission:
    return Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )


def _accepted_export(submission: Submission, assignment: Assignment) -> ExportItem:
    batch = ExportBatch.objects.create(
        assignment=assignment, grading_revision=assignment.grading_revision, destination={}
    )
    return ExportItem.objects.create(
        batch=batch,
        submission=submission,
        position=0,
        student_name=submission.enrollment.student.name,
        provider_user_id=submission.enrollment.student.provider_user_id,
        intended_total=Decimal("95.00"),
        status=ExportItem.Status.ACCEPTED,
    )


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


@pytest.mark.django_db
def test_exam_list_requires_approved_learner_enrollment(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    url = EXAMS_URL.format(course=course.pk)
    client.force_login(instructor)
    assert client.get(url).status_code == 404

    outsider = User.objects.create_user(email="outsider@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(url).status_code == 404

    user, _enrollment = learner
    client.force_login(user)
    assert client.get(url).status_code == 200


@pytest.mark.django_db
def test_exam_list_returns_only_exam_mapped_assignments(
    client: Client, course: Course, learner: Any
) -> None:
    user, _enrollment = learner
    exam = _exam_assignment(
        course,
        name="Midterm",
        due_at=timezone.now() - timedelta(days=1),
    )
    # A plain Canvas assignment with no exam-grading signals stays out.
    Assignment.objects.create(
        course=course,
        external_assignment_id="ext-plain",
        name="Reading quiz",
        points_possible=Decimal("10.00"),
    )

    client.force_login(user)
    response = client.get(EXAMS_URL.format(course=course.pk))
    assert response.status_code == 200
    rows = response.json()
    assert [row["id"] for row in rows] == [exam.pk]
    assert rows[0]["name"] == "Midterm"
    assert rows[0]["points_possible"] == "100.00"
    assert rows[0]["grade_released"] is False
    assert rows[0]["time_zone"] == course.lms_time_zone


@pytest.mark.django_db
def test_exam_list_excludes_code_project_mapped_assignments(
    client: Client, course: Course, learner: Any
) -> None:
    """An assignment carrying both exam signals and a code project must
    appear only on the project side of the coursework list."""
    user, _enrollment = learner
    dual_mapped = _exam_assignment(course, name="Dual mapped")
    CodeProject.objects.create(course=course, assignment=dual_mapped)

    client.force_login(user)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    assert rows == []


@pytest.mark.django_db
def test_grade_released_only_for_callers_accepted_export(
    client: Client, course: Course, connection: LmsConnection, learner: Any
) -> None:
    user, enrollment = learner
    released_exam = _exam_assignment(course, name="Released exam")
    pending_exam = _exam_assignment(course, name="Pending exam")

    # Another student's accepted export must not mark the learner's exam
    # as released.
    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-2", name="Other Student"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    other_submission = _submission(other_enrollment, pending_exam)
    _accepted_export(other_submission, pending_exam)

    client.force_login(user)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    by_name = {row["name"]: row for row in rows}
    assert by_name["Released exam"]["grade_released"] is False
    assert by_name["Pending exam"]["grade_released"] is False

    _accepted_export(_submission(enrollment, released_exam), released_exam)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    by_name = {row["name"]: row for row in rows}
    assert by_name["Released exam"]["grade_released"] is True
    assert by_name["Pending exam"]["grade_released"] is False
