"""Demo seed/reset tests (P01-04).

Verifies the demo-mode guard, idempotent fixture materialization, scoped
reset, session revocation, and that seeded accounts work through the real
auth/session API.
"""

import hashlib
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings

from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading.models import GradingResult
from apps.lms import demo, fixtures
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    StaffEnrollment,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.pdfassignments.models import PdfAssignment
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectExtension,
    ProjectRelease,
    ProjectVersion,
)
from apps.quizzes.models import Quiz, QuizAttempt, QuizQuestion

CSRF_URL = "/api/v1/auth/csrf/"
LOGIN_URL = "/api/v1/auth/login/"
ME_URL = "/api/v1/auth/me/"
COURSES_URL = "/api/v1/courses/"


@pytest.fixture
def demo_env(tmp_path: Path) -> Iterator[Path]:
    """Enable demo mode in a debug configuration with isolated file storage.

    pytest-django forces ``DEBUG=False`` (production posture); the demo
    commands require it on, so tests opt back in explicitly.
    """
    with override_settings(DEMO_MODE=True, DEBUG=True, PRIVATE_FILE_ROOT=tmp_path / "private"):
        yield tmp_path / "private"


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _login(client: Client, email: str, password: str = demo.DEMO_PASSWORD) -> Any:
    token = str(_json(client.get(CSRF_URL))["csrf_token"])
    return client.post(
        LOGIN_URL,
        data=json.dumps({"email": email, "password": password}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )


def _course_results(response_body: dict[str, Any]) -> list[dict[str, Any]]:
    results = response_body.get("results", response_body)
    return cast(list[dict[str, Any]], results)


def test_seed_refuses_without_demo_mode(db: None) -> None:
    with pytest.raises(CommandError, match="Demo mode is disabled"):
        call_command("seed_demo")
    with pytest.raises(CommandError, match="Demo mode is disabled"):
        call_command("reset_demo")


def test_seed_refuses_in_production(db: None, demo_env: Path) -> None:
    """Demo mode alone must not unlock seed/reset on a production config."""
    with override_settings(DEMO_MODE=True, DEBUG=False):
        with pytest.raises(CommandError, match="DEBUG disabled"):
            call_command("seed_demo")
        with pytest.raises(CommandError, match="DEBUG disabled"):
            call_command("reset_demo")
    assert not User.objects.exists()


@pytest.mark.filterwarnings("ignore:Overriding setting DATABASES")
def test_seed_refuses_remote_database(db: None, demo_env: Path) -> None:
    """Demo mode + debug must not unlock seed/reset on a remote DB host."""
    remote_databases = {
        "default": {
            **settings.DATABASES["default"],
            "HOST": "db.production.internal",
        }
    }
    with override_settings(DATABASES=remote_databases):
        with pytest.raises(CommandError, match="local development database"):
            call_command("seed_demo")
        with pytest.raises(CommandError, match="local development database"):
            call_command("reset_demo")
    assert not User.objects.exists()


def test_seed_materializes_fixture_data(db: None, demo_env: Path) -> None:
    call_command("seed_demo")

    instructor = User.objects.get(email="instructor@demo.cornmark.com")
    ta = User.objects.get(email="ta@demo.cornmark.com")
    for user in (instructor, ta):
        assert user.check_password(demo.DEMO_PASSWORD)
        assert user.is_active and not user.is_staff and not user.is_superuser

    connection = LmsConnection.objects.get()
    assert connection.provider == "fake"
    assert connection.owner == instructor

    courses = Course.objects.filter(lms_connection=connection)
    assert courses.count() == len(fixtures.COURSES)
    assert {c.external_course_id for c in courses} == {
        fixtures.COURSE_ID,
        fixtures.COURSE2_ID,
        fixtures.COURSE3_ID,
    }
    members = CourseMember.objects.filter(course__in=courses)
    assert members.count() == 2 * len(fixtures.COURSES)
    assert set(members.filter(user=instructor).values_list("role", flat=True)) == {"instructor"}
    assert set(members.filter(user=ta).values_list("role", flat=True)) == {"ta"}

    learner = User.objects.get(email=fixtures.LEARNER_LOGIN_IDENTITIES[0].email)
    assert learner.check_password(demo.DEMO_PASSWORD)
    assert not CourseMember.objects.filter(user=learner).exists()
    registration = StudentRegistration.objects.get(email=learner.email)
    assert registration.user == learner
    assert registration.status == StudentRegistration.Status.APPROVED
    learner_links = CourseJoinRequest.objects.filter(
        registration=registration, status=CourseJoinRequest.Status.APPROVED
    )
    assert learner_links.count() == len(fixtures.LEARNER_LOGIN_IDENTITIES[0].course_ids)
    assert set(learner_links.values_list("enrollment__state", flat=True)) == {"active"}

    assert Student.objects.filter(connection=connection).count() == len(fixtures.ROSTER)
    # Provider-reported staff are cached per course like a roster sync
    # would leave them (ADR 0102).
    assert StaffEnrollment.objects.filter(course__in=courses).count() == (
        len(fixtures.STAFF_PROVIDER_USERS) * len(fixtures.COURSES)
    )
    # Course 1 and course 3 enroll the whole roster; course 2 enrolls the
    # students its submissions reference (Midterm + dedicated Exam 2 for
    # the learner, plus the two extra midterm submissions).
    assert Enrollment.objects.filter(course__in=courses).count() == 2 * len(fixtures.ROSTER) + 3

    assignments = Assignment.objects.filter(course__in=courses)
    assert assignments.count() == len(fixtures.ASSIGNMENTS)
    points = {
        (a.course.external_course_id, a.external_assignment_id): a.points_possible
        for a in assignments
    }
    for provider_assignment in fixtures.ASSIGNMENTS:
        assert (
            points[(provider_assignment.course_id, provider_assignment.provider_assignment_id)]
            == provider_assignment.points_possible
        )

    # Course 1: six logical submissions (five provider records plus the
    # fully-missing student) plus two Phase 24 PDF submissions; course 2:
    # four (Midterm + Exam 2 for the learner, two extra midterms); course
    # 3: six on the populated exam (five confirmed packets + one missing).
    submissions = Submission.objects.filter(assignment__course__in=courses)
    assert submissions.count() == 2 * len(fixtures.ROSTER) + 6
    missing = Submission.objects.get(
        assignment__course__external_course_id=fixtures.COURSE_ID,
        enrollment__student__provider_user_id="fake-student-003",
        state=Submission.State.MISSING,
    )
    assert missing.state == Submission.State.MISSING
    assert missing.versions.count() == 0

    # The graded-zero fixture keeps its zero score and the retry fixture
    # keeps both attempts.
    zero_version = SubmissionVersion.objects.get(
        submission__enrollment__student__provider_user_id="fake-student-004",
        submission__assignment__course__external_course_id=fixtures.COURSE_ID,
    )
    assert zero_version.score == Decimal("0")
    retry_versions = SubmissionVersion.objects.filter(
        submission__enrollment__student__provider_user_id="fake-student-006",
        submission__assignment__course__external_course_id=fixtures.COURSE_ID,
    ).order_by("attempt")
    assert [v.attempt for v in retry_versions] == [1, 2]

    files = SubmissionFile.objects.filter(
        version__submission__assignment__course__in=courses,
        version__source_type=SubmissionVersion.SourceType.LMS,
    )
    assert files.count() == sum(len(s.files) for s in fixtures.SUBMISSIONS)
    assert (
        SubmissionFile.objects.filter(
            version__source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD
        ).count()
        == 3
    )
    for submission_file in files:
        content = fixtures.PDF_FILES[submission_file.provider_file_id]
        assert submission_file.sha256 == hashlib.sha256(content).hexdigest()
        assert submission_file.size_bytes == len(content)
        assert submission_file.object_key is not None
        assert (demo_env / submission_file.object_key).read_bytes() == content

    # Phase 19 fixtures: released exam grade + published project attempt.
    # The released exam lives on Biology 202's dedicated Exam 2 so Biology
    # 101's Exam 1 remains the clean workflow-spec target.
    exam_assignment = Assignment.objects.get(
        course__external_course_id=fixtures.COURSE2_ID,
        external_assignment_id=fixtures.EXAM2_ASSIGNMENT_ID,
    )
    assert Question.objects.filter(assignment=exam_assignment).count() == 2
    assert (
        GradingResult.objects.filter(version__submission__assignment=exam_assignment).count() == 2
    )
    assert exam_assignment.grade_release is not None

    project_assignment = Assignment.objects.get(
        course__external_course_id=fixtures.COURSE2_ID,
        external_assignment_id=fixtures.PROJECT_ASSIGNMENT_ID,
    )
    project = CodeProject.objects.get(assignment=project_assignment)
    assert project.state == CodeProject.State.PUBLISHED
    assert project.active_version is not None
    assert ProjectVersion.objects.filter(project=project).count() == 1
    # Diverse attempt portfolio: two completed + one pending for the demo
    # learner, one completed + one refunded compile-error for a classmate.
    attempts = CodeAttempt.objects.filter(project=project)
    assert attempts.count() == 5
    assert attempts.filter(state=CodeAttempt.State.COMPLETED).count() == 3
    assert attempts.filter(state=CodeAttempt.State.PENDING).count() == 1
    assert attempts.filter(state=CodeAttempt.State.FAILED).count() == 1
    assert ProjectExtension.objects.filter(project=project).count() == 2
    assert ProjectRelease.objects.filter(project=project).exists()

    # Phase 24 fixture: the spare "Problem Set 2 - PDF" assignment is
    # claimed by a populated PdfAssignment; "Problem Set 1 - PDF" stays
    # unclaimed for the staff-create e2e flow.
    pdf_assignment = Assignment.objects.get(
        course__external_course_id=fixtures.COURSE_ID,
        external_assignment_id=fixtures.PDF2_ASSIGNMENT_ID,
    )
    assert PdfAssignment.objects.filter(assignment=pdf_assignment).exists()
    pdf_versions = SubmissionVersion.objects.filter(
        submission__assignment=pdf_assignment,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    assert pdf_versions.count() == 3
    assert GradingResult.objects.filter(version__in=pdf_versions).exists()
    unclaimed = Assignment.objects.get(
        course__external_course_id=fixtures.COURSE_ID,
        external_assignment_id=fixtures.PDF_ASSIGNMENT_ID,
    )
    assert not PdfAssignment.objects.filter(assignment=unclaimed).exists()

    # Populated-demo course 3: anonymous grading flag, pending join
    # requests, the multi-version graded exam, and the seeded quiz.
    rich_course = Course.objects.get(
        lms_connection=connection, external_course_id=fixtures.COURSE3_ID
    )
    assert rich_course.anonymous_grading is True
    assert Course.objects.exclude(pk=rich_course.pk).filter(anonymous_grading=True).count() == 0

    pending = CourseJoinRequest.objects.filter(status=CourseJoinRequest.Status.PENDING)
    assert pending.count() == sum(len(s.course_ids) for s in fixtures.PENDING_REGISTRATIONS)
    assert StudentRegistration.objects.filter(
        email__in=[s.email for s in fixtures.PENDING_REGISTRATIONS]
    ).count() == len(fixtures.PENDING_REGISTRATIONS)

    rich_exam = Assignment.objects.get(
        course=rich_course, external_assignment_id=fixtures.EXAM3_ASSIGNMENT_ID
    )
    assert rich_exam.ingestion_mode == "uploaded_scans"
    template = rich_exam.exam_template
    assert template.versions.count() == 2
    assert template.versions.filter(current_revision__isnull=False).count() == 2
    packets = rich_exam.exam_packets.all()
    assert packets.filter(status="confirmed").count() == 5
    assert packets.filter(status="candidate").count() == 1
    assert Question.objects.filter(assignment=rich_exam).count() == 2
    assert GradingResult.objects.filter(version__submission__assignment=rich_exam).count() == 10
    assert rich_exam.review_approvals.exists()
    assert rich_exam.grade_release is not None
    assert rich_exam.export_batches.exists()
    from apps.grouping.models import AnswerGroupRun

    assert AnswerGroupRun.objects.filter(assignment=rich_exam, status="succeeded").exists()
    from apps.grading.models import ExamRegradeRequest

    assert ExamRegradeRequest.objects.filter(assignment=rich_exam).count() == 3

    review_quiz = Quiz.objects.get(
        assignment__course=rich_course,
        assignment__external_assignment_id=fixtures.QUIZ2_ASSIGNMENT_ID,
    )
    assert review_quiz.state == Quiz.State.PUBLISHED
    quiz_attempts = QuizAttempt.objects.filter(quiz=review_quiz)
    assert quiz_attempts.filter(state=QuizAttempt.State.SUBMITTED).count() == 3
    assert quiz_attempts.filter(state=QuizAttempt.State.IN_PROGRESS).count() == 1
    from apps.quizzes.models import QuizRegradeRequest

    assert QuizRegradeRequest.objects.filter(quiz=review_quiz).count() == 1


def test_seed_is_idempotent(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    course_pks = list(Course.objects.values_list("pk", flat=True))
    user_pks = list(User.objects.values_list("pk", flat=True))
    project = CodeProject.objects.get()
    project_state = (project.pk, project.active_version_id, project.revision)
    project_version_count = ProjectVersion.objects.filter(project=project).count()

    call_command("seed_demo")

    project.refresh_from_db()
    assert (project.pk, project.active_version_id, project.revision) == project_state
    assert ProjectVersion.objects.filter(project=project).count() == project_version_count
    assert list(Course.objects.values_list("pk", flat=True)) == course_pks
    assert list(User.objects.values_list("pk", flat=True)) == user_pks
    assert User.objects.count() == len(fixtures.LOGIN_IDENTITIES) + len(
        fixtures.LEARNER_LOGIN_IDENTITIES
    )
    assert Course.objects.count() == len(fixtures.COURSES)
    # Fixture files + student uploads + one imported file per confirmed
    # rich-exam packet.
    assert SubmissionFile.objects.count() == (
        sum(len(s.files) for s in fixtures.SUBMISSIONS) + 3 + 5
    )
    assert (
        SubmissionFile.objects.filter(
            version__source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD
        ).count()
        == 3
    )


def test_seed_quiz_fixture(db: None, demo_env: Path) -> None:
    """Phase 29: the spare Biology 101 assignment is claimed by a
    published quiz with the four-leaf type mix and no attempts, so the
    take → grade → release → export flow stays drivable."""
    call_command("seed_demo")

    quiz_assignment = Assignment.objects.get(
        course__external_course_id=fixtures.COURSE_ID,
        external_assignment_id=fixtures.QUIZ_ASSIGNMENT_ID,
    )
    quiz = Quiz.objects.get(assignment=quiz_assignment)
    assert quiz.state == Quiz.State.PUBLISHED
    assert quiz.course.external_course_id == fixtures.COURSE_ID

    leaves = list(quiz.questions.filter(question_type__isnull=False).order_by("position"))
    assert [(q.title, q.question_type, q.points) for q in leaves] == [
        ("Cell structures", QuizQuestion.Type.SHORT_ANSWER, Decimal("4")),
        ("Osmosis", QuizQuestion.Type.NUMERIC, Decimal("2")),
        ("Membrane transport", QuizQuestion.Type.MULTIPLE_CHOICE, Decimal("2")),
        ("Explain osmosis", QuizQuestion.Type.ESSAY, Decimal("2")),
    ]
    assert sum(q.points or Decimal("0") for q in leaves) == quiz_assignment.points_possible
    assert not QuizAttempt.objects.filter(quiz=quiz).exists()

    # Re-seeding leaves the populated quiz untouched.
    call_command("seed_demo")
    assert QuizQuestion.objects.filter(quiz=quiz).count() == 4
    assert not QuizAttempt.objects.filter(quiz=quiz).exists()


def test_seed_custom_password(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    call_command("seed_demo", password="custom-demo-pw")
    for email in (
        "instructor@demo.cornmark.com",
        "ta@demo.cornmark.com",
        fixtures.LEARNER_LOGIN_IDENTITIES[0].email,
    ):
        assert User.objects.get(email=email).check_password("custom-demo-pw")


def test_reset_restores_fixture_state_and_preserves_other_data(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    # Mutate demo state and add non-demo data that must survive.
    User.objects.get(email="ta@demo.cornmark.com").set_password("changed")
    Student.objects.filter(provider_user_id="fake-student-003").delete()
    User.objects.create_user(email="real@example.com", password="pw")
    Course.objects.create(name="Real Course")

    call_command("reset_demo")

    assert User.objects.filter(email="real@example.com").exists()
    assert Course.objects.filter(name="Real Course", lms_connection__isnull=True).exists()
    assert User.objects.get(email="ta@demo.cornmark.com").check_password(demo.DEMO_PASSWORD)
    assert Student.objects.filter(provider_user_id="fake-student-003").exists()
    assert LmsConnection.objects.filter(provider="fake").count() == 1
    # Demo rows were rebuilt, not duplicated.
    assert Submission.objects.count() == 2 * len(fixtures.ROSTER) + 6


def test_reset_revokes_sessions(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    client = Client(enforce_csrf_checks=True)
    assert _login(client, "instructor@demo.cornmark.com").status_code == 200
    assert client.get(ME_URL).status_code == 200
    assert Session.objects.exists()

    call_command("reset_demo")

    assert not Session.objects.exists()
    assert client.get(ME_URL).status_code == 401


def test_seeded_accounts_use_real_auth_api(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    client = Client(enforce_csrf_checks=True)

    response = _login(client, "instructor@demo.cornmark.com")
    assert response.status_code == 200
    payload = _json(response)
    assert payload["email"] == "instructor@demo.cornmark.com"
    assert "sessionid" not in json.dumps(payload)

    courses = _course_results(_json(client.get(COURSES_URL)))
    assert len(courses) == len(fixtures.COURSES)
    assert {c["role"] for c in courses} == {"instructor"}

    # The TA logs in separately and sees the ta role on the same courses.
    ta_client = Client(enforce_csrf_checks=True)
    assert _login(ta_client, "ta@demo.cornmark.com").status_code == 200
    ta_courses = _course_results(_json(ta_client.get(COURSES_URL)))
    assert {c["role"] for c in ta_courses} == {"ta"}


def test_reset_replaces_private_pdf_files(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    expected = sum(len(s.files) for s in fixtures.SUBMISSIONS)
    # Exam demo data adds one PDF per template revision, scan batch,
    # and packet under the same demo/ prefix.
    from apps.exams.models import ExamPacket, ScanBatch, TemplateRevision

    expected += (
        TemplateRevision.objects.count() + ScanBatch.objects.count() + ExamPacket.objects.count()
    )
    # Phase 24 student-upload PDFs live under uploads/ but still end in .pdf.
    expected += SubmissionFile.objects.filter(
        version__source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD
    ).count()
    assert len(list(demo_env.rglob("*.pdf"))) == expected
    # A stray file under the demo prefix is removed by reset.
    stray = demo_env / "demo" / "stray.pdf"
    stray.write_bytes(b"not a fixture")

    call_command("reset_demo")

    written = sorted(p.relative_to(demo_env).as_posix() for p in demo_env.rglob("*.pdf"))
    assert stray.relative_to(demo_env).as_posix() not in written
    assert len(written) == expected
    for submission_file in SubmissionFile.objects.filter(
        version__source_type=SubmissionVersion.SourceType.LMS
    ):
        assert submission_file.object_key is not None
        assert (demo_env / submission_file.object_key).read_bytes() == fixtures.PDF_FILES[
            submission_file.provider_file_id
        ]
