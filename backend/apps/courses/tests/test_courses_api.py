"""Course membership and authorization API tests (P01-02).

Covers: membership-scoped list/detail, instructor-only membership
mutations, existing-user-only adds, final-instructor protection, and
staff/superuser flags granting no bypass.
"""

import json
import threading
from decimal import Decimal
from typing import Any, cast

import pytest
from django.db import connection as db_connection
from django.test import Client
from django.utils import timezone

from apps.accounts.models import (
    PasswordResetRequest,
    StudentRegistration,
    StudentRegistrationEvent,
    User,
)
from apps.assignments.models import Question
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.exams.models import ExamPacket, ExamTemplate, ScanBatch
from apps.grading.models import GradingResult
from apps.jobs.models import Job
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    StaffEnrollment,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.projects.models import (
    CodeProject,
    ProjectExportBatch,
    ProjectExportItem,
    ProjectSyncPrompt,
)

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
def staff_user(db: None) -> User:
    # Django staff flag must NOT grant course access.
    return User.objects.create_user(email="staff@example.com", password="pw", is_staff=True)


@pytest.fixture
def superuser(db: None) -> User:
    return User.objects.create_superuser(email="root@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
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
    csrf: bool = True,
) -> Any:
    kwargs: dict[str, Any] = {}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    if csrf:
        kwargs["HTTP_X_CSRFTOKEN"] = _csrf_token(client)
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str, password: str = "pw") -> None:
    response = _send(
        client,
        "POST",
        "/api/v1/auth/login/",
        {"email": email, "password": password},
    )
    assert response.status_code == 200


def _member_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/members/"


def _member_detail_url(course: Course, member: CourseMember) -> str:
    return f"{_member_url(course)}{member.pk}/"


def _manual_roster_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/roster/manual/"


def _roster_enrollment_detail_url(course: Course, enrollment: Enrollment) -> str:
    return f"{COURSES_URL}{course.pk}/roster/enrollments/{enrollment.pk}/"


def _staff_enrollment_detail_url(course: Course, staff_enrollment: StaffEnrollment) -> str:
    return f"{COURSES_URL}{course.pk}/roster/staff/{staff_enrollment.pk}/"


# --- list / detail -------------------------------------------------------


@pytest.mark.django_db
def test_course_list_returns_only_member_courses(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    other = Course.objects.create(name="Chemistry 202")

    _login(csrf_client, "ta@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    results = _json(response)["results"]
    assert [c["name"] for c in results] == ["Biology 101"]
    assert results[0]["role"] == CourseMember.Role.TA
    assert str(course.pk) == results[0]["id"]
    assert other.name not in [c["name"] for c in results]

    _login(csrf_client, "outsider@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    assert _json(response)["results"] == []


@pytest.mark.django_db
def test_course_list_reports_pending_sync_prompt_count(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-1",
        name="Project 1",
        points_possible=Decimal("10"),
    )
    project = CodeProject.objects.create(course=course, assignment=assignment)
    ProjectSyncPrompt.objects.create(project=project, field=ProjectSyncPrompt.Field.DUE_AT)
    ProjectSyncPrompt.objects.create(
        project=project,
        field=ProjectSyncPrompt.Field.POINTS_POSSIBLE,
        status=ProjectSyncPrompt.Status.DISMISSED,
    )
    # A second course with its own projects/prompts keeps the per-course
    # counts independent (exercises the multi-row annotation join).
    other_course = Course.objects.create(name="Chemistry 202")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="ext-2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    other_project = CodeProject.objects.create(course=other_course, assignment=other_assignment)
    for field in (
        ProjectSyncPrompt.Field.DUE_AT,
        ProjectSyncPrompt.Field.OPEN_AT,
    ):
        ProjectSyncPrompt.objects.create(project=other_project, field=field)

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    results = _json(response)["results"]
    by_id = {c["id"]: c for c in results}
    assert by_id[str(course.pk)]["pending_sync_prompt_count"] == 1
    assert by_id[str(other_course.pk)]["pending_sync_prompt_count"] == 2

    detail = csrf_client.get(f"{COURSES_URL}{course.pk}/")
    assert detail.status_code == 200
    assert _json(detail)["pending_sync_prompt_count"] == 1


@pytest.mark.django_db
def test_course_list_reports_sync_in_progress(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    Job.objects.create(
        course=course,
        kind="lms.course_metadata",
        dedup_key="sync-in-progress-test",
        status=Job.Status.RUNNING,
    )
    other_course = Course.objects.create(name="Chemistry 202")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    # A finished job and a non-sync kind must not flag the course.
    Job.objects.create(
        course=other_course,
        kind="lms.course_metadata",
        dedup_key="sync-done-test",
        status=Job.Status.SUCCEEDED,
    )
    Job.objects.create(
        course=other_course,
        kind="grading.export",
        dedup_key="other-kind-test",
        status=Job.Status.RUNNING,
    )

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    by_id = {c["id"]: c for c in _json(response)["results"]}
    assert by_id[str(course.pk)]["sync_in_progress"] is True
    assert by_id[str(other_course.pk)]["sync_in_progress"] is False

    detail = csrf_client.get(f"{COURSES_URL}{course.pk}/")
    assert detail.status_code == 200
    assert _json(detail)["sync_in_progress"] is True


@pytest.mark.django_db
def test_course_detail_requires_membership(
    csrf_client: Client,
    course: Course,
    outsider: User,
    staff_user: User,
    superuser: User,
) -> None:
    url = f"{COURSES_URL}{course.pk}/"

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(url)
    assert response.status_code == 200
    assert _json(response)["role"] == CourseMember.Role.INSTRUCTOR

    # Unrelated user and superuser without membership get 404, not data.
    for email in ("outsider@example.com", "root@example.com", "staff@example.com"):
        _login(csrf_client, email)
        response = csrf_client.get(url)
        assert response.status_code == 404
        assert _json(response)["code"] == "not_found"


@pytest.mark.django_db
def test_assignment_list_marks_outline_setup(csrf_client: Client, course: Course) -> None:
    configured = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-outline",
        name="Configured exam",
        points_possible=Decimal("10.00"),
    )
    Assignment.objects.create(
        course=course,
        external_assignment_id="ext-plain",
        name="Plain assignment",
        points_possible=Decimal("10.00"),
    )
    Question.objects.create(
        assignment=configured,
        title="Question 1",
        points=Decimal("10.00"),
        position=0,
    )

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/")

    assert response.status_code == 200
    rows = {row["name"]: row for row in _json(response)["results"]}
    assert rows["Configured exam"]["has_outline"] is True
    assert rows["Plain assignment"]["has_outline"] is False


@pytest.mark.django_db
def test_assignment_detail_is_course_scoped_and_annotated(
    csrf_client: Client, course: Course
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-detail",
        name="Detail exam",
        points_possible=Decimal("10.00"),
    )
    Question.objects.create(
        assignment=assignment,
        title="Question 1",
        points=Decimal("10.00"),
        position=0,
    )

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/{assignment.pk}/")

    assert response.status_code == 200
    body = _json(response)
    assert body["id"] == str(assignment.pk)
    assert body["name"] == "Detail exam"
    assert body["has_outline"] is True
    assert body["has_pdf_assignment"] is False
    assert body["has_quiz"] is False
    assert body["has_code_project"] is False


@pytest.mark.django_db
def test_assignment_detail_hides_unknown_cross_course_and_nonmember_rows(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-detail-hidden",
        name="Hidden exam",
        points_possible=Decimal("10.00"),
    )
    other_course = Course.objects.create(name="Other")
    CourseMember.objects.create(
        course=other_course, user=outsider, role=CourseMember.Role.INSTRUCTOR
    )

    _login(csrf_client, "instructor@example.com")
    assert csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/999999/").status_code == 404

    # The outsider belongs to ``other_course``: this 404 must come from the
    # assignment queryset being scoped to the path course, not merely from
    # failing course-membership resolution.
    _login(csrf_client, "outsider@example.com")
    assert (
        csrf_client.get(f"{COURSES_URL}{other_course.pk}/assignments/{assignment.pk}/").status_code
        == 404
    )

    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/{assignment.pk}/")
    assert response.status_code == 404
    assert _json(response)["code"] == "not_found"


@pytest.mark.django_db
def test_assignment_list_has_grades_ignores_superseded_versions(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """Results kept on superseded versions are audit history (deleted
    batches, identity corrections) and must not mark the assignment as
    having grades."""
    graded = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-graded",
        name="Graded exam",
        points_possible=Decimal("10.00"),
    )
    stale = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-stale",
        name="Stale grades",
        points_possible=Decimal("10.00"),
    )
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    student = Student.objects.create(connection=conn, provider_user_id="u1", name="Sam Student")
    enrollment = Enrollment.objects.create(course=course, student=student)
    for assignment, superseded, provider_id in (
        (graded, False, "sub-live"),
        (stale, True, "sub-stale"),
    ):
        submission = Submission.objects.create(
            assignment=assignment,
            enrollment=enrollment,
            state=Submission.State.SUBMITTED,
        )
        version = SubmissionVersion.objects.create(
            submission=submission,
            attempt=1,
            provider_submission_id=provider_id,
            superseded=superseded,
        )
        question = Question.objects.create(
            assignment=assignment, title="Q1", points=Decimal("10.00"), position=0
        )
        GradingResult.objects.create(version=version, question=question, score=Decimal("1.00"))

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/")

    assert response.status_code == 200
    rows = {row["name"]: row for row in _json(response)["results"]}
    assert rows["Graded exam"]["has_grades"] is True
    assert rows["Stale grades"]["has_grades"] is False


@pytest.mark.django_db
def test_assignment_list_submission_and_grade_flags_across_types(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """has_submissions / has_grades union the per-type work and grade
    signals so workflow gating works for every coursework kind."""
    from apps.projects import services as project_services
    from apps.projects.models import ManualScore, ProjectVersion, TestRun
    from apps.quizzes import services as quiz_services
    from apps.quizzes.models import QuizAnswerGrade, QuizAttempt

    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    student = Student.objects.create(
        connection=conn, provider_user_id="u-flags", name="Sam Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)

    def make_assignment(name: str) -> Assignment:
        return Assignment.objects.create(
            course=course,
            external_assignment_id=f"ext-{name}",
            name=name,
            points_possible=Decimal("10.00"),
        )

    make_assignment("Plain")
    pdfish = make_assignment("Pdfish")
    quizzy = make_assignment("Quizzy")
    projecty = make_assignment("Projecty")

    # Direct (unified) submission only.
    Submission.objects.create(
        assignment=pdfish, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    # Quiz: a submitted attempt is the submission signal; the graded
    # answer row supplies the grade signal.
    quiz = quiz_services.create_quiz(course=course, assignment=quizzy)
    question = quiz_services.create_question(
        quiz=quiz,
        title="Q1",
        points="4",
        question_type="short_answer",
        expected={"accepted": ["x"]},
    )
    submitted_attempt = QuizAttempt.objects.create(
        quiz=quiz, enrollment=enrollment, state=QuizAttempt.State.SUBMITTED
    )
    QuizAnswerGrade.objects.create(
        attempt=submitted_attempt,
        question=question,
        state="graded",
        points=Decimal("4"),
        max_points=Decimal("4"),
        source="auto",
    )
    # Project: any attempt is a submission; a test run is an automated grade.
    project = project_services.create_project(course=course, assignment=projecty)
    version = ProjectVersion.objects.create(
        project=project,
        version=1,
        snapshot={},
        checksum="0" * 64,
        published_at=timezone.now(),
    )
    from apps.projects.models import CodeAttempt

    attempt = CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=instructor,
        project_version=version,
        attempt_number=1,
    )
    TestRun.objects.create(
        attempt=attempt, project_version=version, test_ref="t1", status="passed", score=Decimal("2")
    )
    assert ManualScore.objects.count() == 0

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/")

    assert response.status_code == 200
    rows = {row["name"]: row for row in _json(response)["results"]}
    assert rows["Plain"]["has_submissions"] is False
    assert rows["Plain"]["has_grades"] is False
    assert rows["Pdfish"]["has_submissions"] is True
    assert rows["Pdfish"]["has_grades"] is False
    assert rows["Quizzy"]["has_submissions"] is True
    assert rows["Quizzy"]["has_grades"] is True
    assert rows["Projecty"]["has_submissions"] is True
    assert rows["Projecty"]["has_grades"] is True


@pytest.mark.django_db
def test_assignment_list_in_progress_quiz_work_neither_submission_nor_grade(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """In-progress quiz attempts produce auto-graded rows via autosave, but
    the workflow gates on submitted work: neither flag may light up."""
    from apps.quizzes import services as quiz_services
    from apps.quizzes.models import QuizAnswerGrade, QuizAttempt

    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    student = Student.objects.create(connection=conn, provider_user_id="u-ip", name="Sam Student")
    enrollment = Enrollment.objects.create(course=course, student=student)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ip",
        name="In progress quiz",
        points_possible=Decimal("10.00"),
    )
    quiz = quiz_services.create_quiz(course=course, assignment=assignment)
    question = quiz_services.create_question(
        quiz=quiz,
        title="Q1",
        points="4",
        question_type="short_answer",
        expected={"accepted": ["x"]},
    )
    attempt = QuizAttempt.objects.create(quiz=quiz, enrollment=enrollment)
    assert attempt.state == QuizAttempt.State.IN_PROGRESS
    QuizAnswerGrade.objects.create(
        attempt=attempt,
        question=question,
        state="graded",
        points=Decimal("4"),
        max_points=Decimal("4"),
        source="auto",
    )

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/")

    assert response.status_code == 200
    row = _json(response)["results"][0]
    assert row["has_submissions"] is False
    assert row["has_grades"] is False


@pytest.mark.django_db
def test_staff_flag_and_superuser_get_empty_course_list(
    csrf_client: Client, course: Course, staff_user: User, superuser: User
) -> None:
    for email in ("staff@example.com", "root@example.com"):
        _login(csrf_client, email)
        response = csrf_client.get(COURSES_URL)
        assert response.status_code == 200
        assert _json(response)["results"] == []


@pytest.mark.django_db
def test_unauthenticated_course_access_denied(client: Client) -> None:
    Course.objects.create(name="Biology 101")
    response = client.get(COURSES_URL)
    assert response.status_code == 401
    assert _json(response)["code"] == "unauthenticated"


# --- member reads ---------------------------------------------------------


@pytest.mark.django_db
def test_members_list_visible_to_any_member(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")
    response = csrf_client.get(_member_url(course))
    assert response.status_code == 200
    emails = [m["user"]["email"] for m in _json(response)["results"]]
    assert sorted(emails) == ["instructor@example.com", "ta@example.com"]

    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_member_url(course)).status_code == 404


# --- membership mutations --------------------------------------------------


@pytest.mark.django_db
def test_instructor_adds_existing_user_as_ta(csrf_client: Client, course: Course, ta: User) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "TA@example.com", "role": "ta"},  # case-insensitive email
    )
    assert response.status_code == 201
    body = _json(response)
    assert body["role"] == "ta"
    assert body["user"]["email"] == "ta@example.com"
    assert CourseMember.objects.filter(course=course, user=ta).exists()


@pytest.mark.django_db
def test_instructor_can_add_second_instructor(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "outsider@example.com", "role": "instructor"},
    )
    assert response.status_code == 201
    assert _json(response)["role"] == "instructor"


@pytest.mark.django_db
def test_add_member_rejects_learner_backed_account(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    """The existing-member path cannot bypass the distinct learner-login
    boundary either (learner accounts hold no staff privileges)."""
    StudentRegistration.objects.create(
        email=outsider.email,
        name="Learner Person",
        password_hash="unusable-test-hash",
        user=outsider,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "outsider@example.com", "role": "ta"},
    )
    assert response.status_code == 400
    assert response.json()["field_errors"]["email"] == [
        "This email belongs to a learner account and cannot be added as course staff."
    ]
    assert not CourseMember.objects.filter(course=course, user=outsider).exists()


@pytest.mark.django_db
def test_add_rejects_unknown_email_and_duplicate(
    csrf_client: Client, course: Course, ta: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "nobody@example.com", "role": "ta"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    assert "email" in response.json()["field_errors"]

    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "ta@example.com", "role": "instructor"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"


@pytest.mark.django_db
def test_ta_cannot_manage_members(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")

    assert (
        _send(
            csrf_client,
            "POST",
            _member_url(course),
            {"email": "outsider@example.com", "role": "ta"},
        ).status_code
        == 403
    )
    assert (
        _send(
            csrf_client, "PATCH", _member_detail_url(course, member), {"role": "instructor"}
        ).status_code
        == 403
    )
    assert _send(csrf_client, "DELETE", _member_detail_url(course, member)).status_code == 403
    # TA cannot self-promote via role change either.
    assert CourseMember.objects.get(pk=member.pk).role == CourseMember.Role.TA


@pytest.mark.django_db
def test_outsider_cannot_mutate_membership(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "outsider@example.com")
    assert (
        _send(
            csrf_client,
            "POST",
            _member_url(course),
            {"email": "ta@example.com", "role": "instructor"},
        ).status_code
        == 404
    )
    assert _send(csrf_client, "DELETE", _member_detail_url(course, member)).status_code == 404


@pytest.mark.django_db
def test_role_change_and_removal(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    ta_member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "instructor@example.com")

    # Promote TA -> instructor, then demote back (two instructors exist).
    response = _send(
        csrf_client, "PATCH", _member_detail_url(course, ta_member), {"role": "instructor"}
    )
    assert response.status_code == 200
    assert _json(response)["role"] == "instructor"

    # Two instructors exist, so demoting the promoted member back is allowed.
    response = _send(csrf_client, "PATCH", _member_detail_url(course, ta_member), {"role": "ta"})
    assert response.status_code == 200

    # Remove the TA member entirely.
    response = _send(csrf_client, "DELETE", _member_detail_url(course, ta_member))
    assert response.status_code == 204
    assert not CourseMember.objects.filter(pk=ta_member.pk).exists()


@pytest.mark.django_db
def test_final_instructor_cannot_be_removed_or_demoted(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    member = CourseMember.objects.get(course=course, user=instructor)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "PATCH", _member_detail_url(course, member), {"role": "ta"})
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"

    response = _send(csrf_client, "DELETE", _member_detail_url(course, member))
    assert response.status_code == 409
    assert CourseMember.objects.filter(pk=member.pk).exists()


@pytest.mark.django_db
def test_member_mutations_require_csrf(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    # Unsafe request without a CSRF token is rejected.
    response = csrf_client.post(
        _member_url(course),
        data=json.dumps({"email": "x@example.com", "role": "ta"}),
        content_type="application/json",
    )
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_roster_endpoint_paginates_large_enrollments(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """P10-05: the roster endpoint must page large rosters, never return
    every enrollment in one response."""
    from apps.lms.models import Enrollment, LmsConnection, Student

    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://roster-paging.fake.invalid",
    )
    for i in range(60):
        student = Student.objects.create(
            connection=connection,
            provider_user_id=f"pager-student-{i:03d}",
            name=f"Pager Student {i:03d}",
        )
        Enrollment.objects.create(course=course, student=student)

    _login(csrf_client, "instructor@example.com")
    url = f"{COURSES_URL}{course.pk}/roster/"

    first = _json(csrf_client.get(url))
    assert first["count"] == 60
    assert len(first["results"]) == 50
    assert first["next"] is not None

    second = _json(csrf_client.get(f"{url}?page=2"))
    assert len(second["results"]) == 10
    assert second["next"] is None


@pytest.mark.django_db(transaction=True)
def test_concurrent_add_member_serializes_to_single_member(course: Course) -> None:
    """Two simultaneous adds of the same user: the course-row lock
    serializes the check-then-insert so exactly one wins and the loser
    gets ConflictError — never an unhandled IntegrityError/500."""
    User.objects.create_user(email="race-member@example.com", password="pw")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            course_services.add_member(
                course=course, email="race-member@example.com", role=CourseMember.Role.TA
            )
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)

    assert sorted(outcomes) == ["ConflictError", "ok"]
    assert (
        CourseMember.objects.filter(course=course, user__email="race-member@example.com").count()
        == 1
    )


# --- manual roster additions (ADR 0130) --------------------------------------


@pytest.mark.django_db
def test_manual_add_student_creates_marked_native_enrollment(
    csrf_client: Client, course: Course
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {
            "name": "Alex Doe",
            "role": "student",
            "email": "Alex.Student@Example.com",
            "sis_user_id": "00000001",
        },
    )
    assert response.status_code == 201, response.content
    body = _json(response)
    assert body["role"] == "student"
    assert body["member"] is None
    assert body["account_created"] is False
    row = body["enrollment"]
    assert row["student_name"] == "Alex Doe"
    assert row["login_id"] == "alex.student@example.com"
    assert row["sis_user_id"] == "00000001"
    assert row["state"] == "active"
    assert row["manually_added"] is True
    assert row["provider_user_id"].startswith("manual-")

    enrollment = Enrollment.objects.select_related("student").get(pk=int(row["id"]))
    assert enrollment.student.connection is None
    assert enrollment.student.manually_added is True
    # Manual roster records are not login accounts.
    assert not User.objects.filter(email="alex.student@example.com").exists()


@pytest.mark.django_db
def test_manual_add_student_conflicts_with_existing_login_id_case_insensitively(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://manual-duplicate.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection,
        provider_user_id="provider-student-1",
        name="Provider Person",
        login_id="duplicate@example.com",
    )
    Enrollment.objects.create(course=course, student=student)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {
            "name": "Manual Person",
            "role": "student",
            "email": "DUPLICATE@example.com",
        },
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "conflict"
    assert body["field_errors"]["email"] == ["A roster row already uses this login ID."]
    assert Student.objects.filter(connection__isnull=True).count() == 0


@pytest.mark.django_db
def test_manual_add_student_reactivates_inactive_manual_row(
    csrf_client: Client, course: Course
) -> None:
    student = Student.objects.create(
        connection=None,
        provider_user_id="manual-existing",
        name="Old Name",
        login_id="manual@example.com",
        manually_added=True,
    )
    enrollment = Enrollment.objects.create(
        course=course, student=student, state=Enrollment.State.INACTIVE
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {
            "name": "Corrected Name",
            "role": "student",
            "email": "manual@example.com",
            "sis_user_id": "00000002",
        },
    )
    assert response.status_code == 201, response.content
    enrollment.refresh_from_db()
    student.refresh_from_db()
    assert enrollment.state == Enrollment.State.ACTIVE
    assert student.name == "Corrected Name"
    assert student.sis_user_id == "00000002"
    assert Enrollment.objects.filter(course=course, student=student).count() == 1


@pytest.mark.django_db
def test_manual_add_new_staff_account_queues_password_reset(
    csrf_client: Client, course: Course
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {
            "name": "Sam Assistant",
            "role": "ta",
            "email": "Sam.TA@Example.com",
            "sis_user_id": "STAFF001",
        },
    )
    assert response.status_code == 201, response.content
    body = _json(response)
    assert body["role"] == "ta"
    assert body["enrollment"] is None
    assert body["account_created"] is True
    assert body["password_reset_queued"] is True
    assert body["member"]["role"] == "ta"
    assert body["member"]["sis_user_id"] == "STAFF001"
    assert body["member"]["manually_added"] is True

    user = User.objects.get(email="sam.ta@example.com")
    assert user.first_name == "Sam"
    assert user.last_name == "Assistant"
    assert not user.has_usable_password()
    member = CourseMember.objects.get(course=course, user=user)
    assert member.role == CourseMember.Role.TA
    assert member.sis_user_id == "STAFF001"
    assert member.manually_added is True
    reset = PasswordResetRequest.objects.get(user=user)
    assert reset.dispatch_pending is True


@pytest.mark.django_db
def test_manual_add_existing_staff_preserves_profile_and_sends_no_reset(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    outsider.first_name = "Existing"
    outsider.last_name = "Person"
    outsider.save(update_fields=["first_name", "last_name"])
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {
            "name": "Different Typed Name",
            "role": "instructor",
            "email": "outsider@example.com",
        },
    )
    assert response.status_code == 201, response.content
    body = _json(response)
    assert body["account_created"] is False
    assert body["password_reset_queued"] is False
    assert body["member"]["user"]["first_name"] == "Existing"
    assert body["member"]["user"]["last_name"] == "Person"
    assert not PasswordResetRequest.objects.filter(user=outsider).exists()


@pytest.mark.django_db
def test_manual_add_rejects_inactive_existing_account(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    outsider.is_active = False
    outsider.save(update_fields=["is_active"])
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {"name": "Inactive Person", "role": "ta", "email": "outsider@example.com"},
    )
    assert response.status_code == 400
    assert "email" in response.json()["field_errors"]
    assert not CourseMember.objects.filter(course=course, user=outsider).exists()


@pytest.mark.django_db
def test_manual_add_rejects_learner_backed_account(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    """An account that already backs learner registration access cannot
    cross the boundary into course staff through the roster form."""
    StudentRegistration.objects.create(
        email=outsider.email,
        name="Learner Person",
        password_hash="unusable-test-hash",
        user=outsider,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {"name": "Learner Person", "role": "ta", "email": "outsider@example.com"},
    )
    assert response.status_code == 400
    assert response.json()["field_errors"]["email"] == [
        "This email belongs to a learner account and cannot be added as course staff."
    ]
    assert not CourseMember.objects.filter(course=course, user=outsider).exists()


@pytest.mark.django_db
def test_manual_add_rejects_overlong_email_before_truncation(
    csrf_client: Client, course: Course
) -> None:
    _login(csrf_client, "instructor@example.com")
    overlong = f"{'a' * 245}@example.com"  # 257 characters, beyond User.email.
    for role in ("student", "ta"):
        response = _send(
            csrf_client,
            "POST",
            _manual_roster_url(course),
            {"name": "Long Email", "role": role, "email": overlong},
        )
        assert response.status_code == 400
        assert "email" in response.json()["field_errors"]
    assert not Student.objects.filter(login_id=overlong[:255]).exists()
    assert not User.objects.filter(email=overlong[:254]).exists()


@pytest.mark.django_db
def test_manual_add_member_duplicate_conflicts(
    csrf_client: Client, course: Course, ta: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {"name": "Duplicate Person", "role": "instructor", "email": "ta@example.com"},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "conflict"
    assert body["field_errors"]["email"] == ["This user is already a member of the course."]


@pytest.mark.django_db
def test_manual_add_denies_ta_when_restricted(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    course.roster_update_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["roster_update_policy"])
    payload = {"name": "Alex Doe", "role": "student", "email": "alex@example.com"}
    _login(csrf_client, "ta@example.com")
    assert _send(csrf_client, "POST", _manual_roster_url(course), payload).status_code == 403
    _login(csrf_client, "outsider@example.com")
    assert _send(csrf_client, "POST", _manual_roster_url(course), payload).status_code == 404
    assert not Enrollment.objects.filter(course=course).exists()


@pytest.mark.django_db
def test_manual_add_rejects_invalid_payload(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _manual_roster_url(course),
        {"name": "", "role": "student", "email": "not-an-email"},
    )
    assert response.status_code == 400
    errors = response.json()["field_errors"]
    assert "name" in errors
    assert "email" in errors


@pytest.mark.django_db(transaction=True)
def test_concurrent_manual_student_add_serializes_to_single_enrollment(course: Course) -> None:
    """Concurrent identical manual student adds cannot create duplicate rows."""
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            course_services.add_manual_student_enrollment(
                course=course,
                name="Alex Doe",
                email="race-student@example.com",
                sis_user_id=None,
            )
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)
    assert sorted(outcomes) == ["ConflictError", "ok"]
    assert (
        Enrollment.objects.filter(
            course=course, student__login_id="race-student@example.com"
        ).count()
        == 1
    )


@pytest.mark.django_db(transaction=True)
def test_concurrent_manual_staff_account_creation_reuses_single_user(
    course: Course, instructor: User
) -> None:
    """Concurrent first staff adds in different courses must not duplicate
    the globally unique login account or queue multiple first-reset emails."""
    other_course = Course.objects.create(name="Other manual staff course")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(target_course: Course) -> None:
        try:
            barrier.wait(timeout=10)
            _member, created = course_services.add_manual_staff_member(
                course=target_course,
                name="Race Staff",
                email="race-staff@example.com",
                role=CourseMember.Role.TA,
                sis_user_id=None,
                app_origin="http://testserver",
            )
            outcomes.append("created" if created else "reused")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker, args=(c,)) for c in (course, other_course)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)
    assert sorted(outcomes) == ["created", "reused"]
    user = User.objects.get(email="race-staff@example.com")
    assert CourseMember.objects.filter(user=user).count() == 2
    assert PasswordResetRequest.objects.filter(user=user).count() == 1


# --- roster edit/delete management (ADR 0131) -------------------------------


def _manual_student(course: Course, *, email: str = "manual@example.com") -> Enrollment:
    student = Student.objects.create(
        connection=None,
        provider_user_id=f"manual-{email}",
        name="Manual Person",
        login_id=email,
        sis_user_id="00000001",
        manually_added=True,
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.mark.django_db
def test_manual_student_edit_updates_native_identity_fields(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _manual_student(course)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _roster_enrollment_detail_url(course, enrollment),
        {"name": "Corrected Person", "email": "Corrected@Example.com", "sis_user_id": "00000002"},
    )
    assert response.status_code == 200, response.content
    body = _json(response)
    assert body["student_name"] == "Corrected Person"
    assert body["login_id"] == "corrected@example.com"
    assert body["sis_user_id"] == "00000002"
    enrollment.student.refresh_from_db()
    assert enrollment.student.name == "Corrected Person"
    assert enrollment.student.login_id == "corrected@example.com"
    assert enrollment.student.sis_user_id == "00000002"


@pytest.mark.django_db
def test_provider_student_edit_is_rejected(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://provider-edit.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection,
        provider_user_id="provider-1",
        name="Provider Person",
        login_id="provider@example.com",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _roster_enrollment_detail_url(course, enrollment),
        {"name": "Local Override"},
    )
    assert response.status_code == 400
    assert "Only manually added student roster rows can be edited." in response.json()["detail"]
    student.refresh_from_db()
    assert student.name == "Provider Person"


@pytest.mark.django_db(transaction=True)
def test_concurrent_manual_student_edits_cannot_create_duplicate_login_id(
    course: Course,
) -> None:
    """Concurrent edits serialize on the course row, so only one row can claim an email."""
    first = _manual_student(course, email="race-first@example.com")
    second = _manual_student(course, email="race-second@example.com")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(enrollment_id: int) -> None:
        try:
            barrier.wait(timeout=10)
            enrollment = Enrollment.objects.get(pk=enrollment_id)
            course_services.update_manual_student_enrollment(
                enrollment=enrollment, data={"email": "race-target@example.com"}
            )
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=worker, args=(enrollment.pk,)) for enrollment in (first, second)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)
    assert sorted(outcomes) == ["ConflictError", "ok"]
    assert (
        Enrollment.objects.filter(
            course=course, student__login_id="race-target@example.com"
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_manual_student_edit_rejects_duplicate_login_id(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    enrollment = _manual_student(course)
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://edit-duplicate.fake.invalid",
    )
    other = Student.objects.create(
        connection=connection,
        provider_user_id="provider-dup",
        name="Other Person",
        login_id="duplicate@example.com",
    )
    Enrollment.objects.create(course=course, student=other)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _roster_enrollment_detail_url(course, enrollment),
        {"email": "DUPLICATE@example.com"},
    )
    assert response.status_code == 409
    assert response.json()["field_errors"]["email"] == ["A roster row already uses this login ID."]
    enrollment.student.refresh_from_db()
    assert enrollment.student.login_id == "manual@example.com"


@pytest.mark.django_db
def test_unused_manual_student_delete_hard_deletes_enrollment_and_student(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _manual_student(course)
    student_pk = enrollment.student.pk
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    body = _json(response)
    assert body["deleted"] is True
    assert body["deactivated"] is False
    assert body["enrollment"] is None
    assert not Enrollment.objects.filter(pk=enrollment.pk).exists()
    assert not Student.objects.filter(pk=student_pk).exists()


@pytest.mark.django_db
def test_unused_provider_student_delete_hard_deletes_local_row(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://provider-delete.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection,
        provider_user_id="provider-delete-me",
        name="Provider Person",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    assert _json(response)["deleted"] is True
    assert not Enrollment.objects.filter(pk=enrollment.pk).exists()
    assert not Student.objects.filter(pk=student.pk).exists()


@pytest.mark.django_db
def test_student_delete_preserves_shared_student_with_other_course_enrollment(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://shared-student.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection,
        provider_user_id="shared-student",
        name="Shared Student",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    other_course = Course.objects.create(
        name="Other Course",
        lms_connection=connection,
        external_course_id="other-shared-course",
    )
    other_enrollment = Enrollment.objects.create(course=other_course, student=student)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    assert _json(response)["deleted"] is True
    assert not Enrollment.objects.filter(pk=enrollment.pk).exists()
    assert Student.objects.filter(pk=student.pk).exists()
    assert Enrollment.objects.filter(pk=other_enrollment.pk, student=student).exists()


@pytest.mark.django_db
def test_used_student_delete_deactivates_and_preserves_history(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _manual_student(course)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="delete-used-assignment",
        name="Homework",
        points_possible=Decimal("10"),
    )
    submission = Submission.objects.create(assignment=assignment, enrollment=enrollment)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    body = _json(response)
    assert body["deleted"] is False
    assert body["deactivated"] is True
    assert body["enrollment"]["state"] == "inactive"
    enrollment.refresh_from_db()
    assert enrollment.state == Enrollment.State.INACTIVE
    assert Submission.objects.filter(pk=submission.pk, enrollment=enrollment).exists()


@pytest.mark.django_db
def test_student_delete_hidden_exam_suggestion_deactivates_instead_of_erasing_evidence(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _manual_student(course)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="hidden-suggestion-assignment",
        name="Hidden Suggestion Exam",
        points_possible=Decimal("10"),
    )
    template = ExamTemplate.objects.create(assignment=assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="hidden-suggestion-scan.pdf",
        sha256="a" * 64,
        page_count=1,
    )
    packet = ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=batch,
        packet_index=0,
        page_map=[0],
        object_key="hidden-suggestion-packet.pdf",
        sha256="b" * 64,
        size_bytes=8,
        suggested_enrollment=enrollment,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    assert _json(response)["deactivated"] is True
    enrollment.refresh_from_db()
    packet.refresh_from_db()
    assert enrollment.state == Enrollment.State.INACTIVE
    assert packet.suggested_enrollment == enrollment


@pytest.mark.django_db
def test_student_delete_hidden_export_item_deactivates_instead_of_erasing_evidence(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _manual_student(course)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="hidden-export-assignment",
        name="Hidden Export Project",
        points_possible=Decimal("10"),
    )
    project = CodeProject.objects.create(course=course, assignment=assignment)
    batch = ProjectExportBatch.objects.create(
        project=project,
        results_revision=0,
        version=1,
        destination={"provider": "fake"},
    )
    item = ProjectExportItem.objects.create(
        batch=batch,
        enrollment=enrollment,
        student_name="Manual Person",
        provider_user_id="manual-export-target",
        intended_total=Decimal("0.00"),
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    assert _json(response)["deactivated"] is True
    enrollment.refresh_from_db()
    item.refresh_from_db()
    assert enrollment.state == Enrollment.State.INACTIVE
    assert item.enrollment == enrollment


@pytest.mark.django_db
def test_student_delete_hidden_registration_audit_deactivates_instead_of_erasing_evidence(
    csrf_client: Client, course: Course
) -> None:
    enrollment = _manual_student(course)
    registration = StudentRegistration.objects.create(
        email="audit-hidden@example.com",
        name="Audit Person",
        password_hash="not-a-live-password-hash",
    )
    event = StudentRegistrationEvent.objects.create(
        registration=registration,
        action=StudentRegistrationEvent.Action.APPROVED,
        enrollment=enrollment,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment))
    assert response.status_code == 200
    assert _json(response)["deactivated"] is True
    enrollment.refresh_from_db()
    event.refresh_from_db()
    assert enrollment.state == Enrollment.State.INACTIVE
    assert event.enrollment == enrollment


@pytest.mark.django_db(transaction=True)
def test_concurrent_student_deletes_one_gets_controlled_not_found(course: Course) -> None:
    """A double-delete race is a controlled 404, never an unhandled DoesNotExist."""
    enrollment = _manual_student(course)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            course_services.delete_roster_enrollment(enrollment=enrollment)
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)
    assert sorted(outcomes) == ["NotFound", "ok"]
    assert not Enrollment.objects.filter(pk=enrollment.pk).exists()


@pytest.mark.django_db
def test_stale_roster_mutation_rows_raise_controlled_not_found(
    course: Course, instructor: User, ta: User
) -> None:
    """Rows deleted between URL resolution and row locking map to a 404."""
    from rest_framework.exceptions import NotFound

    enrollment = _manual_student(course)
    staff_connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://stale-row.fake.invalid",
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=course,
        connection=staff_connection,
        provider_user_id="stale-staff",
        name="Stale Staff",
        role=StaffEnrollment.Role.TA,
    )
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)

    enrollment.delete()
    staff_enrollment.delete()
    member.delete()

    with pytest.raises(NotFound):
        course_services.update_manual_student_enrollment(
            enrollment=enrollment, data={"name": "Corrected"}
        )
    with pytest.raises(NotFound):
        course_services.delete_roster_enrollment(enrollment=enrollment)
    with pytest.raises(NotFound):
        course_services.update_provider_staff_role(
            staff_enrollment=staff_enrollment, role=StaffEnrollment.Role.INSTRUCTOR
        )
    with pytest.raises(NotFound):
        course_services.delete_provider_staff_enrollment(staff_enrollment=staff_enrollment)
    with pytest.raises(NotFound):
        course_services.update_member(member=member, data={"role": CourseMember.Role.INSTRUCTOR})
    with pytest.raises(NotFound):
        course_services.remove_member(member=member)


@pytest.mark.django_db
def test_roster_enrollment_mutations_require_instructor(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    enrollment = _manual_student(course)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    course.roster_update_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["roster_update_policy"])
    payload = {"name": "Nope"}
    _login(csrf_client, "ta@example.com")
    assert (
        _send(
            csrf_client,
            "PATCH",
            _roster_enrollment_detail_url(course, enrollment),
            payload,
        ).status_code
        == 403
    )
    assert (
        _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment)).status_code
        == 403
    )
    _login(csrf_client, "outsider@example.com")
    assert (
        _send(
            csrf_client,
            "PATCH",
            _roster_enrollment_detail_url(course, enrollment),
            payload,
        ).status_code
        == 404
    )
    assert (
        _send(csrf_client, "DELETE", _roster_enrollment_detail_url(course, enrollment)).status_code
        == 404
    )


@pytest.mark.django_db
def test_roster_detail_mutations_are_scoped_to_the_url_course(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    other_course = Course.objects.create(name="Other Scoped Course")
    foreign_enrollment = _manual_student(other_course, email="foreign@example.com")
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://foreign-staff.fake.invalid",
    )
    foreign_staff = StaffEnrollment.objects.create(
        course=other_course,
        connection=connection,
        provider_user_id="foreign-staff",
        name="Foreign Staff",
        role=StaffEnrollment.Role.TA,
    )
    _login(csrf_client, "instructor@example.com")

    assert (
        _send(
            csrf_client,
            "PATCH",
            _roster_enrollment_detail_url(course, foreign_enrollment),
            {"name": "Nope"},
        ).status_code
        == 404
    )
    assert (
        _send(
            csrf_client, "DELETE", _roster_enrollment_detail_url(course, foreign_enrollment)
        ).status_code
        == 404
    )
    assert (
        _send(
            csrf_client,
            "PATCH",
            _staff_enrollment_detail_url(course, foreign_staff),
            {"role": "instructor"},
        ).status_code
        == 404
    )
    assert (
        _send(
            csrf_client, "DELETE", _staff_enrollment_detail_url(course, foreign_staff)
        ).status_code
        == 404
    )


@pytest.mark.django_db
def test_provider_staff_role_override_and_delete(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://staff-override.fake.invalid",
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=course,
        connection=connection,
        provider_user_id="staff-1",
        name="Provider Staff",
        login_id="staff@example.com",
        role=StaffEnrollment.Role.TA,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _staff_enrollment_detail_url(course, staff_enrollment),
        {"role": "instructor"},
    )
    assert response.status_code == 200
    assert _json(response)["role"] == "instructor"
    staff_enrollment.refresh_from_db()
    assert staff_enrollment.role == StaffEnrollment.Role.INSTRUCTOR

    response = _send(csrf_client, "DELETE", _staff_enrollment_detail_url(course, staff_enrollment))
    assert response.status_code == 204
    assert not StaffEnrollment.objects.filter(pk=staff_enrollment.pk).exists()


@pytest.mark.django_db
def test_provider_staff_delete_rejects_rows_linked_to_course_members(
    csrf_client: Client, course: Course, instructor: User, ta: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://staff-delete-linked.fake.invalid",
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=course,
        connection=connection,
        provider_user_id="linked-delete-guard",
        name="Linked Staff",
        login_id="ta@example.com",
        role=StaffEnrollment.Role.TA,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "DELETE",
        _staff_enrollment_detail_url(course, staff_enrollment),
    )
    assert response.status_code == 400
    assert StaffEnrollment.objects.filter(pk=staff_enrollment.pk).exists()


@pytest.mark.django_db
def test_provider_staff_role_override_rejects_rows_linked_to_course_members(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://staff-linked.fake.invalid",
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=course,
        connection=connection,
        provider_user_id="staff-linked",
        name="Provider Staff",
        login_id="instructor@example.com",
        role=StaffEnrollment.Role.TA,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _staff_enrollment_detail_url(course, staff_enrollment),
        {"role": "instructor"},
    )
    assert response.status_code == 400
    assert "course membership role" in response.json()["detail"]
    staff_enrollment.refresh_from_db()
    assert staff_enrollment.role == StaffEnrollment.Role.TA


@pytest.mark.django_db
def test_provider_staff_mutations_require_instructor(
    csrf_client: Client, course: Course, instructor: User, ta: User, outsider: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://staff-auth.fake.invalid",
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=course,
        connection=connection,
        provider_user_id="staff-auth",
        name="Provider Staff",
        role=StaffEnrollment.Role.TA,
    )
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")
    assert (
        _send(
            csrf_client,
            "PATCH",
            _staff_enrollment_detail_url(course, staff_enrollment),
            {"role": "instructor"},
        ).status_code
        == 403
    )
    assert (
        _send(
            csrf_client, "DELETE", _staff_enrollment_detail_url(course, staff_enrollment)
        ).status_code
        == 403
    )
    _login(csrf_client, "outsider@example.com")
    assert (
        _send(
            csrf_client,
            "PATCH",
            _staff_enrollment_detail_url(course, staff_enrollment),
            {"role": "instructor"},
        ).status_code
        == 404
    )


@pytest.mark.django_db
def test_course_member_role_can_change_between_instructor_and_ta(
    csrf_client: Client, course: Course, ta: User
) -> None:
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _member_detail_url(course, member),
        {"role": "instructor"},
    )
    assert response.status_code == 200
    assert _json(response)["role"] == "instructor"
    member.refresh_from_db()
    assert member.role == CourseMember.Role.INSTRUCTOR

    response = _send(
        csrf_client,
        "PATCH",
        _member_detail_url(course, member),
        {"role": "ta"},
    )
    assert response.status_code == 200
    member.refresh_from_db()
    assert member.role == CourseMember.Role.TA


@pytest.mark.django_db(transaction=True)
def test_concurrent_instructor_demotions_keep_one_instructor(
    course: Course, instructor: User, ta: User
) -> None:
    """Demotions of the only two instructors serialize; the second sees one must remain."""
    second_instructor = CourseMember.objects.create(
        course=course, user=ta, role=CourseMember.Role.INSTRUCTOR
    )
    first_member = CourseMember.objects.get(course=course, user=instructor)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(member_id: int) -> None:
        try:
            barrier.wait(timeout=10)
            member = CourseMember.objects.get(pk=member_id)
            course_services.update_member(member=member, data={"role": CourseMember.Role.TA})
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=worker, args=(member.pk,))
        for member in (first_member, second_instructor)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)
    assert sorted(outcomes) == ["ConflictError", "ok"]
    assert (
        CourseMember.objects.filter(course=course, role=CourseMember.Role.INSTRUCTOR).count() == 1
    )


@pytest.mark.django_db
def test_course_member_role_change_preserves_final_instructor(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    member = CourseMember.objects.get(course=course, user=instructor)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _member_detail_url(course, member),
        {"role": "ta"},
    )
    assert response.status_code == 409
    assert "at least one instructor" in response.json()["detail"]
    member.refresh_from_db()
    assert member.role == CourseMember.Role.INSTRUCTOR


@pytest.mark.django_db
def test_member_delete_atomically_removes_linked_provider_staff_cache_row(
    csrf_client: Client, course: Course, instructor: User, ta: User
) -> None:
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://member-delete-linked.fake.invalid",
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=course,
        connection=connection,
        provider_user_id="linked-delete-staff",
        name="Linked Staff",
        login_id="TA@example.com",
        role=StaffEnrollment.Role.TA,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "DELETE", _member_detail_url(course, member))
    assert response.status_code == 204
    assert not CourseMember.objects.filter(pk=member.pk).exists()
    assert not StaffEnrollment.objects.filter(pk=staff_enrollment.pk).exists()


@pytest.mark.django_db
def test_manual_member_sis_edit_and_nonmanual_member_sis_rejection(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    manual_member = CourseMember.objects.create(
        course=course,
        user=ta,
        role=CourseMember.Role.TA,
        sis_user_id="OLD",
        manually_added=True,
    )
    nonmanual_member = CourseMember.objects.create(
        course=course,
        user=outsider,
        role=CourseMember.Role.TA,
        manually_added=False,
    )
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "PATCH",
        _member_detail_url(course, manual_member),
        {"sis_user_id": "NEW001"},
    )
    assert response.status_code == 200
    assert _json(response)["sis_user_id"] == "NEW001"
    manual_member.refresh_from_db()
    assert manual_member.sis_user_id == "NEW001"

    response = _send(
        csrf_client,
        "PATCH",
        _member_detail_url(course, nonmanual_member),
        {"sis_user_id": "NOPE"},
    )
    assert response.status_code == 400
    assert "sis_user_id" in response.json()["field_errors"]
    nonmanual_member.refresh_from_db()
    assert nonmanual_member.sis_user_id is None


# --- roster review acknowledgment ------------------------------------------


def _lms_connection(owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://roster-review.fake.invalid",
    )


def _flagged_enrollment(
    course: Course, connection: LmsConnection, provider_user_id: str, *, flagged: bool = True
) -> Enrollment:
    student = Student.objects.create(
        connection=connection,
        provider_user_id=provider_user_id,
        name=f"Student {provider_user_id}",
    )
    return Enrollment.objects.create(
        course=course,
        student=student,
        needs_review=flagged,
        review_changes=(
            [{"field": "state", "previous": "inactive", "current": "active"}] if flagged else []
        ),
    )


def _roster_review_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/roster/review/"


@pytest.mark.django_db
def test_roster_review_clears_named_enrollments_only(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    first = _flagged_enrollment(course, connection, "u1")
    second = _flagged_enrollment(course, connection, "u2")
    other_course = Course.objects.create(name="Other")
    foreign = _flagged_enrollment(other_course, connection, "u3")
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client, "POST", _roster_review_url(course), {"enrollment_ids": [first.pk]}
    )
    assert response.status_code == 200
    assert _json(response) == {"cleared": 1}
    first.refresh_from_db()
    second.refresh_from_db()
    foreign.refresh_from_db()
    assert first.needs_review is False
    assert first.review_changes == []
    assert second.needs_review is True
    assert second.review_changes == [
        {"field": "state", "previous": "inactive", "current": "active"}
    ]
    assert foreign.needs_review is True


@pytest.mark.django_db
def test_roster_review_all_flagged_scoped_to_course(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    _flagged_enrollment(course, connection, "u1")
    _flagged_enrollment(course, connection, "u2")
    _flagged_enrollment(course, connection, "u3", flagged=False)
    other_course = Course.objects.create(name="Other")
    foreign = _flagged_enrollment(other_course, connection, "u4")
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "POST", _roster_review_url(course), {"all_flagged": True})
    assert response.status_code == 200
    assert _json(response) == {"cleared": 2}
    assert not Enrollment.objects.filter(course=course, needs_review=True).exists()
    foreign.refresh_from_db()
    assert foreign.needs_review is True


@pytest.mark.django_db
def test_roster_review_rejects_ids_outside_course(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    other_course = Course.objects.create(name="Other")
    foreign = _flagged_enrollment(other_course, connection, "u1")
    _login(csrf_client, "instructor@example.com")

    for bad_id in (foreign.pk, 999999):
        response = _send(
            csrf_client,
            "POST",
            _roster_review_url(course),
            {"enrollment_ids": [bad_id]},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "validation_error"
    foreign.refresh_from_db()
    assert foreign.needs_review is True


@pytest.mark.django_db
def test_roster_review_requires_exactly_one_scope(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    enrollment = _flagged_enrollment(course, connection, "u1")
    _login(csrf_client, "instructor@example.com")

    payloads: list[dict[str, Any]] = [
        {},
        {"all_flagged": False},
        {"enrollment_ids": []},
        {"enrollment_ids": [], "all_flagged": True},
    ]
    for payload in payloads:
        response = _send(csrf_client, "POST", _roster_review_url(course), payload)
        assert response.status_code == 400
    response = _send(
        csrf_client,
        "POST",
        _roster_review_url(course),
        {"enrollment_ids": [enrollment.pk], "all_flagged": True},
    )
    assert response.status_code == 400
    enrollment.refresh_from_db()
    assert enrollment.needs_review is True


@pytest.mark.django_db
def test_roster_review_unflagged_id_clears_nothing(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    enrollment = _flagged_enrollment(course, connection, "u1", flagged=False)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _roster_review_url(course),
        {"enrollment_ids": [enrollment.pk]},
    )
    assert response.status_code == 200
    assert _json(response) == {"cleared": 0}


@pytest.mark.django_db
def test_roster_review_denies_ta_when_restricted(
    csrf_client: Client, course: Course, instructor: User, ta: User, outsider: User
) -> None:
    connection = _lms_connection(instructor)
    enrollment = _flagged_enrollment(course, connection, "u1")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    course.roster_update_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["roster_update_policy"])

    # Unauthenticated → 401.
    response = csrf_client.post(
        _roster_review_url(course),
        data=json.dumps({"all_flagged": True}),
        content_type="application/json",
    )
    assert response.status_code == 401

    # TA member → 403.
    _login(csrf_client, "ta@example.com")
    response = _send(csrf_client, "POST", _roster_review_url(course), {"all_flagged": True})
    assert response.status_code == 403

    # Non-member → 404 (no existence leak).
    _login(csrf_client, "outsider@example.com")
    response = _send(csrf_client, "POST", _roster_review_url(course), {"all_flagged": True})
    assert response.status_code == 404

    enrollment.refresh_from_db()
    assert enrollment.needs_review is True


def _assignment_completion_flag(client: Client, course: Course, assignment: Assignment) -> bool:
    response = client.get(f"{COURSES_URL}{course.pk}/assignments/{assignment.pk}/")
    assert response.status_code == 200
    return bool(_json(response)["grading_complete"])


def _assignment_completion_list_flag(
    client: Client, course: Course, assignment: Assignment
) -> bool:
    response = client.get(f"{COURSES_URL}{course.pk}/assignments/")
    assert response.status_code == 200
    rows = _json(response)["results"]
    return bool(next(row for row in rows if row["id"] == str(assignment.pk))["grading_complete"])


@pytest.mark.django_db
def test_assignment_grading_complete_waits_for_every_unified_submission(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """One saved unified-pipeline result opens review but does not complete
    the grading phase while another active submission still has ungraded work."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-unified-complete",
        name="Unified exam",
        points_possible=Decimal("10.00"),
    )
    question = Question.objects.create(
        assignment=assignment, title="Q1", points=Decimal("10.00"), position=0
    )
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    versions: list[SubmissionVersion] = []
    for provider_id, name in (("00000001", "Alex Doe"), ("00000002", "Blake Doe")):
        student = Student.objects.create(connection=conn, provider_user_id=provider_id, name=name)
        enrollment = Enrollment.objects.create(course=course, student=student)
        submission = Submission.objects.create(
            assignment=assignment,
            enrollment=enrollment,
            state=Submission.State.SUBMITTED,
        )
        versions.append(
            SubmissionVersion.objects.create(
                submission=submission,
                attempt=1,
                provider_submission_id=f"sub-{provider_id}",
            )
        )

    _login(csrf_client, "instructor@example.com")
    assert _assignment_completion_flag(csrf_client, course, assignment) is False

    GradingResult.objects.create(version=versions[0], question=question, score=Decimal("10.00"))
    assert _assignment_completion_flag(csrf_client, course, assignment) is False
    assert _assignment_completion_list_flag(csrf_client, course, assignment) is False

    GradingResult.objects.create(version=versions[1], question=question, score=Decimal("9.00"))
    assert _assignment_completion_flag(csrf_client, course, assignment) is True
    assert _assignment_completion_list_flag(csrf_client, course, assignment) is True


@pytest.mark.django_db
def test_assignment_grading_complete_waits_for_every_submitted_quiz_attempt(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """Quiz grading is complete only when every submitted active-roster
    attempt has every leaf graded or explicitly excluded."""
    from apps.quizzes import services as quiz_services
    from apps.quizzes.models import QuizAnswerGrade, QuizAttempt

    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-quiz-complete",
        name="Completion quiz",
        points_possible=Decimal("4.00"),
    )
    quiz = quiz_services.create_quiz(course=course, assignment=assignment)
    question = quiz_services.create_question(
        quiz=quiz,
        title="Q1",
        points="4",
        question_type="short_answer",
        expected={"accepted": ["x"]},
    )
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    attempts: list[QuizAttempt] = []
    for provider_id, name in (("00000003", "Alex Doe"), ("00000004", "Blake Doe")):
        student = Student.objects.create(connection=conn, provider_user_id=provider_id, name=name)
        enrollment = Enrollment.objects.create(course=course, student=student)
        attempts.append(
            QuizAttempt.objects.create(
                quiz=quiz, enrollment=enrollment, state=QuizAttempt.State.SUBMITTED
            )
        )

    _login(csrf_client, "instructor@example.com")
    assert _assignment_completion_flag(csrf_client, course, assignment) is False

    QuizAnswerGrade.objects.create(
        attempt=attempts[0],
        question=question,
        state=QuizAnswerGrade.State.GRADED,
        points=Decimal("4"),
        max_points=Decimal("4"),
        source=QuizAnswerGrade.Source.MANUAL,
    )
    assert _assignment_completion_flag(csrf_client, course, assignment) is False

    QuizAnswerGrade.objects.create(
        attempt=attempts[1],
        question=question,
        state=QuizAnswerGrade.State.EXCLUDED,
        max_points=Decimal("4"),
        source=QuizAnswerGrade.Source.MANUAL,
    )
    assert _assignment_completion_flag(csrf_client, course, assignment) is True


@pytest.mark.django_db
def test_assignment_grading_complete_waits_for_project_manual_scores(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """A completed project attempt is not workflow-complete while one of its
    current-version manual criteria still lacks a score."""
    from apps.projects import services as project_services
    from apps.projects.models import CodeAttempt, ManualScore

    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-project-complete",
        name="Completion project",
        points_possible=Decimal("5.00"),
    )
    project = project_services.create_project(course=course, assignment=assignment)
    criterion = project_services.create_criterion(
        project=project, name="Style", max_points=Decimal("5.00")
    )
    project_services.publish_project(project=project, actor=instructor)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None

    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    attempts: list[CodeAttempt] = []
    for provider_id, name in (("00000005", "Alex Doe"), ("00000006", "Blake Doe")):
        student = Student.objects.create(connection=conn, provider_user_id=provider_id, name=name)
        enrollment = Enrollment.objects.create(course=course, student=student)
        attempts.append(
            CodeAttempt.objects.create(
                project=project,
                enrollment=enrollment,
                submitted_by=instructor,
                project_version=version,
                attempt_number=1,
                state=CodeAttempt.State.COMPLETED,
                finished_at=timezone.now(),
            )
        )

    _login(csrf_client, "instructor@example.com")
    assert _assignment_completion_flag(csrf_client, course, assignment) is False

    ManualScore.objects.create(
        attempt=attempts[0],
        criterion_key=criterion.stable_key,
        criterion_name=criterion.name,
        max_points=criterion.max_points,
        score=Decimal("5.00"),
        graded_by=instructor,
        last_grader=instructor,
        graded_at=timezone.now(),
    )
    assert _assignment_completion_flag(csrf_client, course, assignment) is False

    ManualScore.objects.create(
        attempt=attempts[1],
        criterion_key=criterion.stable_key,
        criterion_name=criterion.name,
        max_points=criterion.max_points,
        score=Decimal("4.00"),
        graded_by=instructor,
        last_grader=instructor,
        graded_at=timezone.now(),
    )
    assert _assignment_completion_flag(csrf_client, course, assignment) is True
