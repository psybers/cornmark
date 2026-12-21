"""Course staff-action policy enforcement tests (ADR 0135)."""

import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments.models import PdfAssignmentExtension
from apps.projects import services as project_services
from apps.projects.models import ProjectExtension
from apps.quizzes import services as quiz_services
from apps.quizzes.models import QuizExtension


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="policy-instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="policy-ta@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User, ta: User) -> Course:
    course = Course.objects.create(name="Policy Course")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    return course


@pytest.fixture
def enrollment(db: None, course: Course, instructor: User) -> Enrollment:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://policy.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection,
        provider_user_id="policy-student",
        name="Alex Doe",
    )
    return Enrollment.objects.create(course=course, student=student, needs_review=True)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _post(client: Client, url: str, payload: dict[str, Any] | None = None) -> Any:
    return client.post(
        url,
        data=json.dumps(payload or {}),
        content_type="application/json",
    )


def _patch(client: Client, url: str, payload: dict[str, Any]) -> Any:
    return client.patch(
        url,
        data=json.dumps(payload),
        content_type="application/json",
    )


def _assignment(course: Course, key: str) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id=f"policy-{key}",
        name=f"Policy {key}",
        points_possible=Decimal("10.00"),
    )


def _set_policy(course: Course, field: str, value: str) -> None:
    setattr(course, field, value)
    course.save(update_fields=[field])


# --- course capability serialization -----------------------------------------


@pytest.mark.django_db
def test_course_detail_exposes_effective_staff_action_capabilities(
    course: Course, instructor: User, ta: User
) -> None:
    _set_policy(course, "grade_release_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    _set_policy(course, "grade_export_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    _set_policy(course, "extension_management_policy", Course.StaffActionPolicy.ALL_STAFF)
    _set_policy(course, "roster_update_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    url = f"/api/v1/courses/{course.pk}/"

    instructor_body = _client(instructor).get(url).json()
    assert instructor_body["can_release_grades"] is True
    assert instructor_body["can_export_grades"] is True
    assert instructor_body["can_manage_extensions"] is True
    assert instructor_body["can_update_roster"] is True

    ta_body = _client(ta).get(url).json()
    assert ta_body["can_release_grades"] is False
    assert ta_body["can_export_grades"] is False
    assert ta_body["can_manage_extensions"] is True
    assert ta_body["can_update_roster"] is False


# --- learner-visible grade release --------------------------------------------


@pytest.mark.django_db
def test_exam_grade_release_follows_course_policy(
    course: Course, instructor: User, ta: User
) -> None:
    assignment = _assignment(course, "exam-release")
    outline_services.create_question(assignment=assignment, title="Q1", points=Decimal("10.00"))
    url = f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/grading/release/"

    assert _post(_client(ta), url).status_code == 200

    assignment2 = _assignment(course, "exam-release-2")
    outline_services.create_question(assignment=assignment2, title="Q1", points=Decimal("10.00"))
    url2 = f"/api/v1/courses/{course.pk}/assignments/{assignment2.pk}/grading/release/"
    _set_policy(course, "grade_release_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _post(_client(ta), url2).status_code == 403
    assert _post(_client(instructor), url2).status_code == 200


@pytest.mark.django_db
def test_project_grade_release_follows_course_policy(
    course: Course, instructor: User, ta: User
) -> None:
    project = project_services.create_project(
        course=course, assignment=_assignment(course, "project-release")
    )
    url = f"/api/v1/courses/{course.pk}/code-projects/{project.pk}/release/"
    assert _post(_client(ta), url).status_code == 200

    project2 = project_services.create_project(
        course=course, assignment=_assignment(course, "project-release-2")
    )
    url2 = f"/api/v1/courses/{course.pk}/code-projects/{project2.pk}/release/"
    _set_policy(course, "grade_release_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _post(_client(ta), url2).status_code == 403
    assert _post(_client(instructor), url2).status_code == 200


@pytest.mark.django_db
def test_quiz_grade_release_follows_course_policy(
    course: Course, instructor: User, ta: User
) -> None:
    quiz = quiz_services.create_quiz(course=course, assignment=_assignment(course, "quiz-release"))
    url = f"/api/v1/courses/{course.pk}/quizzes/{quiz.pk}/release/"
    assert _post(_client(ta), url).status_code == 200

    quiz2 = quiz_services.create_quiz(
        course=course, assignment=_assignment(course, "quiz-release-2")
    )
    url2 = f"/api/v1/courses/{course.pk}/quizzes/{quiz2.pk}/release/"
    _set_policy(course, "grade_release_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _post(_client(ta), url2).status_code == 403
    assert _post(_client(instructor), url2).status_code == 200


# --- LMS grade export ----------------------------------------------------------


def _export_payload(batch_id: int = 1) -> dict[str, Any]:
    return {
        "id": batch_id,
        "status": "pending",
        "grading_revision": 1,
        "results_revision": 1,
        "version": 1,
        "destination": {},
        "requested_by_email": None,
        "created_at": timezone.now(),
        "outcome_counts": {},
        "snapshot_counts": {},
        "needs_reexport_count": 0,
        "reexport": False,
    }


@pytest.mark.django_db
def test_exam_export_start_follows_course_policy(
    course: Course, ta: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    assignment = _assignment(course, "exam-export")
    url = f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/grading/export/"
    monkeypatch.setattr(
        "apps.grading.api.services.start_export",
        lambda *, assignment, actor: SimpleNamespace(pk=1),
    )
    monkeypatch.setattr(
        "apps.grading.api.services.export_batches",
        lambda *, assignment: [_export_payload(1)],
    )

    assert _post(_client(ta), url).status_code == 202
    _set_policy(course, "grade_export_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _post(_client(ta), url).status_code == 403


@pytest.mark.django_db
def test_project_export_start_follows_course_policy(
    course: Course, ta: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = project_services.create_project(
        course=course, assignment=_assignment(course, "project-export")
    )
    url = f"/api/v1/courses/{course.pk}/code-projects/{project.pk}/exports/"
    monkeypatch.setattr(
        "apps.projects.review_api.export.start_export",
        lambda *, project, actor: SimpleNamespace(pk=1),
    )
    monkeypatch.setattr(
        "apps.projects.review_api.export.export_batches",
        lambda *, project: [_export_payload(1)],
    )

    assert _post(_client(ta), url).status_code == 202
    _set_policy(course, "grade_export_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _post(_client(ta), url).status_code == 403


@pytest.mark.django_db
def test_quiz_export_start_follows_course_policy(
    course: Course, ta: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiz = quiz_services.create_quiz(course=course, assignment=_assignment(course, "quiz-export"))
    url = f"/api/v1/courses/{course.pk}/quizzes/{quiz.pk}/exports/"
    monkeypatch.setattr(
        "apps.quizzes.export_api.export.start_export",
        lambda *, quiz, actor: SimpleNamespace(pk=1),
    )
    monkeypatch.setattr(
        "apps.quizzes.export_api.export.export_batches",
        lambda *, quiz: [_export_payload(1)],
    )

    assert _post(_client(ta), url).status_code == 202
    _set_policy(course, "grade_export_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _post(_client(ta), url).status_code == 403


# --- extension management -------------------------------------------------------


@pytest.mark.django_db
def test_project_extension_update_follows_course_policy(
    course: Course, instructor: User, ta: User, enrollment: Enrollment
) -> None:
    project = project_services.create_project(
        course=course, assignment=_assignment(course, "project-extension")
    )
    extension = ProjectExtension.objects.create(
        project=project,
        enrollment=enrollment,
        extra_attempts=1,
        created_by=instructor,
    )
    url = f"/api/v1/courses/{course.pk}/code-project-extensions/{extension.pk}/"

    assert _patch(_client(ta), url, {"extra_attempts": 2}).status_code == 403
    _set_policy(course, "extension_management_policy", Course.StaffActionPolicy.ALL_STAFF)
    response = _patch(_client(ta), url, {"extra_attempts": 2})
    assert response.status_code == 200, response.content
    extension.refresh_from_db()
    assert extension.extra_attempts == 2


@pytest.mark.django_db
def test_pdf_extension_update_follows_course_policy(
    course: Course, instructor: User, ta: User, enrollment: Enrollment
) -> None:
    assignment = _assignment(course, "pdf-extension")
    assignment.due_at = timezone.now() + timedelta(days=1)
    assignment.save(update_fields=["due_at"])
    pdf = pdf_services.create_pdf_assignment(course=course, assignment=assignment)
    extension = PdfAssignmentExtension.objects.create(
        pdf_assignment=pdf,
        enrollment=enrollment,
        extended_due_at=timezone.now() + timedelta(days=2),
        created_by=instructor,
    )
    url = f"/api/v1/courses/{course.pk}/pdf-assignment-extensions/{extension.pk}/"
    later = (timezone.now() + timedelta(days=3)).isoformat()

    assert _patch(_client(ta), url, {"extended_due_at": later}).status_code == 403
    _set_policy(course, "extension_management_policy", Course.StaffActionPolicy.ALL_STAFF)
    response = _patch(_client(ta), url, {"extended_due_at": later})
    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_quiz_extension_update_follows_course_policy(
    course: Course, instructor: User, ta: User, enrollment: Enrollment
) -> None:
    assignment = _assignment(course, "quiz-extension")
    assignment.due_at = timezone.now() + timedelta(days=1)
    assignment.save(update_fields=["due_at"])
    quiz = quiz_services.create_quiz(course=course, assignment=assignment)
    extension = QuizExtension.objects.create(
        quiz=quiz,
        enrollment=enrollment,
        extended_due_at=timezone.now() + timedelta(days=2),
        created_by=instructor,
    )
    url = f"/api/v1/courses/{course.pk}/quiz-extensions/{extension.pk}/"
    later = (timezone.now() + timedelta(days=3)).isoformat()

    assert _patch(_client(ta), url, {"extended_due_at": later}).status_code == 403
    _set_policy(course, "extension_management_policy", Course.StaffActionPolicy.ALL_STAFF)
    response = _patch(_client(ta), url, {"extended_due_at": later})
    assert response.status_code == 200, response.content


# --- learner-roster updates ------------------------------------------------------


@pytest.mark.django_db
def test_manual_student_add_follows_roster_policy_but_staff_add_stays_instructor_only(
    course: Course, ta: User
) -> None:
    url = f"/api/v1/courses/{course.pk}/roster/manual/"
    student_payload = {"name": "Alex Doe", "role": "student", "email": "alex@example.com"}
    staff_payload = {"name": "Sam Doe", "role": "ta", "email": "sam@example.com"}
    client = _client(ta)

    assert _post(client, url, student_payload).status_code == 201
    assert _post(client, url, staff_payload).status_code == 403

    _set_policy(course, "roster_update_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    student_payload["email"] = "alex2@example.com"
    assert _post(client, url, student_payload).status_code == 403


@pytest.mark.django_db
def test_roster_enrollment_update_and_review_follow_course_policy(
    course: Course, ta: User, enrollment: Enrollment
) -> None:
    enrollment.student.manually_added = True
    enrollment.student.connection = None
    enrollment.student.save(update_fields=["manually_added", "connection"])
    client = _client(ta)
    detail_url = f"/api/v1/courses/{course.pk}/roster/enrollments/{enrollment.pk}/"
    review_url = f"/api/v1/courses/{course.pk}/roster/review/"

    response = _patch(client, detail_url, {"name": "Updated Name"})
    assert response.status_code == 200, response.content
    assert _post(client, review_url, {"enrollment_ids": [enrollment.pk]}).status_code == 200
    enrollment.refresh_from_db()
    assert enrollment.needs_review is False

    enrollment.needs_review = True
    enrollment.save(update_fields=["needs_review"])
    _set_policy(course, "roster_update_policy", Course.StaffActionPolicy.INSTRUCTORS_ONLY)
    assert _patch(client, detail_url, {"name": "Nope"}).status_code == 403
    assert _post(client, review_url, {"enrollment_ids": [enrollment.pk]}).status_code == 403
