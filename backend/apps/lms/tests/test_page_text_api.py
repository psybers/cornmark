"""Staff page-text endpoint tests (A11Y-01).

``GET …/submission-files/<id>/page-text/`` serves course staff the same
per-page extraction document the learner endpoints serve students, so
screen-reader users on grading/review surfaces can read scan content as
text. Authorization mirrors the download endpoint exactly: any course
member (instructor or TA), everything else hidden behind the same 404.
Extraction runs eagerly under pytest (CELERY_TASK_ALWAYS_EAGER), so the
first endpoint hit exercises the real lazy-dispatch → extraction →
stored-transcript pipeline end to end. ADR 0066 anonymous-grading
redaction behavior lives in apps/exams/tests/test_anonymous_redaction.py
alongside the pixel-redaction evidence.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.storage import default_store

LONG_LINE = "The quick brown fox jumps over the lazy dog again and again."
TEXT_PDF = build_pdf([PdfPage("Answers", lines=(LONG_LINE,))])


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="pt-owner@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://pt.fake.invalid",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(name="Bio 101", lms_connection=connection, external_course_id="c1")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pt",
        name="Problem set",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def enrollment(course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-pt", name="Alex Doe"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="pt-instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="pt-ta@example.com", password="pw")


def _file(
    enrollment: Enrollment,
    assignment: Assignment,
    key: str,
    data: bytes = TEXT_PDF,
    *,
    source_type: str = SubmissionVersion.SourceType.LMS,
    status: str = SubmissionFile.Status.IMPORTED,
) -> SubmissionFile:
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=source_type,
        provider_submission_id=f"ps-{key}",
    )
    if data:
        default_store.put(key, data)
    return SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id=f"pf-{key}",
        filename="work.pdf",
        content_type="application/pdf",
        size_bytes=len(data),
        object_key=key if data else None,
        sha256="0" * 64,
        page_count=1,
        status=status,
    )


def _url(course: Course, submission_file: SubmissionFile) -> str:
    return f"/api/v1/courses/{course.pk}/submission-files/{submission_file.pk}/page-text/"


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


@pytest.mark.django_db
def test_instructor_reads_complete_transcript_end_to_end(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    """First read lazy-dispatches extraction; eager execution completes
    inline so the response already carries the transcript."""
    submission_file = _file(enrollment, assignment, "pt/e2e.pdf")
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    response = client.get(_url(course, submission_file))
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "complete"
    assert len(body["pages"]) == 1
    assert body["pages"][0]["source"] == "embedded"
    assert LONG_LINE in body["pages"][0]["text"]


@pytest.mark.django_db
def test_ta_member_can_read(
    client: Client,
    ta: User,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    submission_file = _file(enrollment, assignment, "pt/ta.pdf")
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    assert client.get(_url(course, submission_file)).status_code == 200


@pytest.mark.django_db
def test_learner_role_denied(
    client: Client,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    """An approved learner linked to the file's own enrollment holds no
    course membership, so the staff endpoint stays hidden."""
    submission_file = _file(enrollment, assignment, "pt/learner.pdf")
    learner_user = User.objects.create_user(email="pt-learner@example.com", password="pw")
    approved_learner_link(user=learner_user, enrollment=enrollment, name="Alex Doe")
    client.force_login(learner_user)
    assert client.get(_url(course, submission_file)).status_code == 404


@pytest.mark.django_db
def test_non_member_and_unauthenticated_denied(
    client: Client,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    submission_file = _file(enrollment, assignment, "pt/denied.pdf")
    assert client.get(_url(course, submission_file)).status_code == 401
    outsider = User.objects.create_user(email="pt-outsider@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(_url(course, submission_file)).status_code == 404


@pytest.mark.django_db
def test_other_course_staff_denied(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    connection: LmsConnection,
    private_root: Path,
) -> None:
    """Staff of course B cannot read course A's file through either URL."""
    submission_file = _file(enrollment, assignment, "pt/cross.pdf")
    other_course = Course.objects.create(
        name="Other", lms_connection=connection, external_course_id="c2"
    )
    _member(other_course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    assert client.get(_url(course, submission_file)).status_code == 404
    assert client.get(_url(other_course, submission_file)).status_code == 404


@pytest.mark.django_db
def test_non_imported_file_404(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    submission_file = _file(
        enrollment,
        assignment,
        "pt/pending.pdf",
        status=SubmissionFile.Status.PENDING,
    )
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    assert client.get(_url(course, submission_file)).status_code == 404


@pytest.mark.django_db
def test_student_upload_not_redacted_under_anonymous_grading(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    """PDF-assignment/direct student uploads carry no template identity
    regions — their templates mark question regions only — so ADR 0066
    does not apply and the transcript serves intact even when the course
    anonymizes exam grading."""
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    submission_file = _file(
        enrollment,
        assignment,
        "pt/upload.pdf",
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    response = client.get(_url(course, submission_file))
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "complete"
    assert LONG_LINE in body["pages"][0]["text"]
    assert body["pages"][0]["source"] == "embedded"


@pytest.mark.django_db
def test_lms_import_not_redacted_under_anonymous_grading(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    """Canvas-imported files carry no marked regions (same rule as the
    download endpoint), so anonymous grading changes nothing."""
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    submission_file = _file(enrollment, assignment, "pt/lms.pdf")
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    response = client.get(_url(course, submission_file))
    assert response.status_code == 200, response.content
    body: dict[str, Any] = response.json()
    assert LONG_LINE in body["pages"][0]["text"]
