"""Learner exam endpoints tests.

Covers the learner-scoped ``/api/v1/learner/courses/{id}/exams/`` read
model and the released exam detail/file endpoints: exam-mapped
assignment discovery mirrors the staff signals, scope stays behind the
ADR 0038 approved-enrollment link, and list/detail visibility requires
active matched work before course-wide ``ExamGradeRelease`` controls
feedback access (ADRs 0070/0124/0125) — not Canvas export acceptance.
"""

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.assignments.models import Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.exams import matching
from apps.exams.models import BatchStatus, ExamPacket, ExamTemplate, ScanBatch
from apps.grading.models import GradingResult
from apps.grading.services import release_exam_grades
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.projects.models import CodeProject
from apps.quizzes.models import Quiz
from apps.storage import default_store

EXAMS_URL = "/api/v1/learner/courses/{course}/exams/"
EXAM_DETAIL_URL = "/api/v1/learner/courses/{course}/exams/{assignment}/"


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


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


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


def _version(submission: Submission) -> SubmissionVersion:
    return SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.LMS,
        provider_submission_id=f"sub-{submission.pk}-1",
    )


def _matched_work(enrollment: Enrollment, assignment: Assignment) -> SubmissionVersion:
    return _version(_submission(enrollment, assignment))


def _scan_packet(assignment: Assignment) -> ExamPacket:
    """Minimal confirmed-able scan packet for visibility tests."""
    template = ExamTemplate.objects.create(assignment=assignment)
    assignment.ingestion_mode = "uploaded_scans"
    assignment.save(update_fields=["ingestion_mode"])
    batch = ScanBatch.objects.create(
        template=template,
        object_key=f"scan-{assignment.pk}.pdf",
        sha256=hashlib.sha256(f"scan-{assignment.pk}".encode()).hexdigest(),
        page_count=1,
        status=BatchStatus.READY,
        packet_size=1,
    )
    return ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=batch,
        packet_index=0,
        page_map=[0],
        object_key=f"packet-{assignment.pk}.pdf",
        sha256=hashlib.sha256(f"packet-{assignment.pk}".encode()).hexdigest(),
        size_bytes=8,
    )


def _graded_version(submission: Submission, assignment: Assignment) -> SubmissionVersion:
    """One acknowledged version with a graded leaf result + rubric pick."""
    version = _version(submission)
    question = Question.objects.get(assignment=assignment)
    entry, _created = RubricEntry.objects.get_or_create(
        question=question,
        position=0,
        defaults={
            "kind": RubricEntry.Kind.ITEM,
            "title": "Correct setup",
            "points": Decimal("5.00"),
        },
    )
    result = GradingResult.objects.create(
        version=version,
        question=question,
        score=Decimal("4.00"),
        comment="Check your units.",
    )
    result.selected_items.add(entry)
    return version


def _exam_file(version: SubmissionVersion, object_key: str) -> SubmissionFile:
    return SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id=f"file-{version.pk}",
        filename="exam.pdf",
        content_type="application/pdf",
        size_bytes=8,
        object_key=object_key,
        sha256="0" * 64,
        page_count=1,
        status=SubmissionFile.Status.IMPORTED,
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
def test_exam_list_packet_match_moves_unmatched_to_pending_to_released(
    client: Client, course: Course, connection: LmsConnection, instructor: User, learner: Any
) -> None:
    """The three learner visibility states: no matched work hides the
    exam; a confirmed packet shows it as pending; course-wide release
    flips the card to released/actionable."""
    user, enrollment = learner
    exam = _exam_assignment(
        course,
        name="Midterm",
        due_at=timezone.now() - timedelta(days=1),
    )
    packet = _scan_packet(exam)
    # A plain Canvas assignment stays out even when the learner has
    # submission work for it, and another roster learner's matched exam
    # work never makes the exam visible to this caller.
    plain = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-plain",
        name="Reading quiz",
        points_possible=Decimal("10.00"),
    )
    _matched_work(enrollment, plain)
    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-other", name="Other Student"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    _matched_work(other_enrollment, exam)

    client.force_login(user)
    response = client.get(EXAMS_URL.format(course=course.pk))
    assert response.status_code == 200
    assert response.json() == []

    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    assert [row["id"] for row in rows] == [exam.pk]
    assert rows[0]["name"] == "Midterm"
    assert rows[0]["points_possible"] == "100.00"
    assert rows[0]["grade_released"] is False
    assert rows[0]["time_zone"] == course.lms_time_zone

    release_exam_grades(assignment=exam, actor=instructor)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    assert [row["id"] for row in rows] == [exam.pk]
    assert rows[0]["grade_released"] is True


@pytest.mark.django_db
def test_scan_exam_visibility_follows_packet_work_not_stale_lms_history(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    """An uploaded-scan exam is matched by its confirmed packet. LMS
    import history left behind from before the ingestion-mode switch
    neither exposes the exam nor keeps it visible after unconfirm."""
    user, enrollment = learner
    exam = _exam_assignment(course, name="Scan exam")
    _matched_work(enrollment, exam)  # pre-switch LMS-version history
    packet = _scan_packet(exam)

    client.force_login(user)
    assert client.get(EXAMS_URL.format(course=course.pk)).json() == []

    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    assert [row["id"] for row in client.get(EXAMS_URL.format(course=course.pk)).json()] == [exam.pk]

    matching.unconfirm_packet(packet=packet, actor=instructor)
    assert client.get(EXAMS_URL.format(course=course.pk)).json() == []


@pytest.mark.django_db
def test_exam_list_hides_superseded_or_excluded_work(
    client: Client, course: Course, learner: Any
) -> None:
    """Only active submitted work counts as matched: unconfirming or an
    identity correction supersedes the version, and staff-excluded work
    no longer exposes the exam card."""
    user, enrollment = learner
    exam = _exam_assignment(course, name="Matched exam")
    version = _matched_work(enrollment, exam)

    client.force_login(user)
    assert [row["id"] for row in client.get(EXAMS_URL.format(course=course.pk)).json()] == [exam.pk]

    version.superseded = True
    version.save(update_fields=["superseded"])
    assert client.get(EXAMS_URL.format(course=course.pk)).json() == []

    version.superseded = False
    version.save(update_fields=["superseded"])
    version.submission.state = Submission.State.EXCLUDED
    version.submission.save(update_fields=["state"])
    assert client.get(EXAMS_URL.format(course=course.pk)).json() == []


@pytest.mark.django_db
def test_exam_list_excludes_code_project_mapped_assignments(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    """A matched, released assignment carrying both exam signals and a
    code project must appear only on the project side of the list."""
    user, enrollment = learner
    dual_mapped = _exam_assignment(course, name="Dual mapped")
    _matched_work(enrollment, dual_mapped)
    CodeProject.objects.create(course=course, assignment=dual_mapped)
    release_exam_grades(assignment=dual_mapped, actor=instructor)

    client.force_login(user)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    assert rows == []


@pytest.mark.django_db
def test_exam_list_excludes_quiz_mapped_assignments(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    """A matched, released assignment carrying both exam signals and a
    quiz must appear only on the quiz side of the coursework list."""
    user, enrollment = learner
    dual_mapped = _exam_assignment(course, name="Quiz mapped")
    _matched_work(enrollment, dual_mapped)
    Quiz.objects.create(course=course, assignment=dual_mapped)
    release_exam_grades(assignment=dual_mapped, actor=instructor)

    client.force_login(user)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    assert rows == []


@pytest.mark.django_db
def test_exam_list_grade_released_follows_course_wide_release(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    """Matched exams are visible before release, while only the exam with
    ``ExamGradeRelease`` is marked released/actionable."""
    user, enrollment = learner
    released_exam = _exam_assignment(course, name="Released exam")
    pending_exam = _exam_assignment(course, name="Pending exam")
    _matched_work(enrollment, released_exam)
    _matched_work(enrollment, pending_exam)

    client.force_login(user)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    by_name = {row["name"]: row for row in rows}
    assert by_name["Released exam"]["grade_released"] is False
    assert by_name["Pending exam"]["grade_released"] is False

    release_exam_grades(assignment=released_exam, actor=instructor)
    rows = client.get(EXAMS_URL.format(course=course.pk)).json()
    by_name = {row["name"]: row for row in rows}
    assert by_name["Released exam"]["grade_released"] is True
    assert by_name["Pending exam"]["grade_released"] is False


# --- Released exam detail + file endpoints (ADR 0070) ------------------------


@pytest.mark.django_db
def test_exam_detail_404_until_released(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    user, enrollment = learner
    assignment = _exam_assignment(course)
    _graded_version(_submission(enrollment, assignment), assignment)
    url = EXAM_DETAIL_URL.format(course=course.pk, assignment=assignment.pk)

    client.force_login(user)
    assert client.get(url).status_code == 404
    # Course staff are not learners — the detail stays out of scope.
    client.force_login(instructor)
    assert client.get(url).status_code == 404

    release_exam_grades(assignment=assignment, actor=instructor)
    client.force_login(user)
    assert client.get(url).status_code == 200


@pytest.mark.django_db
def test_exam_detail_returns_own_question_grades(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    user, enrollment = learner
    assignment = _exam_assignment(course)
    version = _graded_version(_submission(enrollment, assignment), assignment)
    release_exam_grades(assignment=assignment, actor=instructor)

    client.force_login(user)
    doc = _json(client.get(EXAM_DETAIL_URL.format(course=course.pk, assignment=assignment.pk)))
    assert doc["name"] == assignment.name
    assert doc["points_possible"] == "100.00"
    assert doc["version"]["id"] == version.pk
    assert doc["total"] == "4.00"
    assert doc["all_graded"] is True
    assert len(doc["questions"]) == 1
    question = doc["questions"][0]
    assert question["title"] == "Question 1"
    assert question["points"] == "5.00"
    assert question["result"]["score"] == "4.00"
    assert question["result"]["comment"] == "Check your units."
    assert [item["title"] for item in question["result"]["items"]] == ["Correct setup"]
    assert question["result"]["items"][0]["points"] == "5.00"


@pytest.mark.django_db
def test_exam_detail_never_shows_other_students_work(
    client: Client, course: Course, connection: LmsConnection, instructor: User, learner: Any
) -> None:
    user, enrollment = learner
    assignment = _exam_assignment(course)
    _graded_version(_submission(enrollment, assignment), assignment)

    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-2", name="Other Student"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    other_version = _graded_version(_submission(other_enrollment, assignment), assignment)
    _exam_file(other_version, "learner-exams/other.pdf")
    release_exam_grades(assignment=assignment, actor=instructor)

    client.force_login(user)
    doc = _json(client.get(EXAM_DETAIL_URL.format(course=course.pk, assignment=assignment.pk)))
    # The learner's own version only — the other student's file is
    # never listed (their own Canvas version carries no files here).
    own_version = doc["version"]
    assert own_version is not None
    assert own_version["id"] != other_version.pk
    assert doc["files"] == []


@pytest.mark.django_db
def test_exam_detail_requires_matched_work_then_shows_ungraded_questions(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    """Released exams 404 for unmatched learners; once the learner has
    active matched but still ungraded work, the detail scopes to it."""
    user, enrollment = learner
    assignment = _exam_assignment(course)
    release_exam_grades(assignment=assignment, actor=instructor)
    url = EXAM_DETAIL_URL.format(course=course.pk, assignment=assignment.pk)

    client.force_login(user)
    assert client.get(url).status_code == 404

    version = _matched_work(enrollment, assignment)
    doc = _json(client.get(url))
    assert doc["version"]["id"] == version.pk
    assert doc["total"] is None
    assert doc["files"] == []
    assert [q["result"] for q in doc["questions"]] == [None]


@pytest.mark.django_db
def test_exam_file_requires_release_and_serves_only_own_files(
    client: Client,
    course: Course,
    instructor: User,
    connection: LmsConnection,
    learner: Any,
    private_root: Path,
) -> None:
    user, enrollment = learner
    assignment = _exam_assignment(course)
    own_version = _graded_version(_submission(enrollment, assignment), assignment)
    own_file = _exam_file(own_version, "learner-exams/own.pdf")
    default_store.put("learner-exams/own.pdf", b"%PDF-1.4 own")

    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-2", name="Other Student"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    other_version = _graded_version(_submission(other_enrollment, assignment), assignment)
    other_file = _exam_file(other_version, "learner-exams/other.pdf")
    default_store.put("learner-exams/other.pdf", b"%PDF-1.4 other")

    def _file_url(file_id: int) -> str:
        return f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/files/{file_id}/"

    file_url = _file_url(own_file.pk)
    other_url = _file_url(other_file.pk)

    client.force_login(user)
    # Unreleased: both the detail and file paths stay hidden.
    assert client.get(file_url).status_code == 404
    assert client.get(other_url).status_code == 404

    release_exam_grades(assignment=assignment, actor=instructor)
    response = client.get(file_url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Cache-Control"] == "private, no-store"
    assert b"".join(cast(Any, response).streaming_content) == b"%PDF-1.4 own"
    # Another student's file id on the same exam is out of scope.
    assert client.get(other_url).status_code == 404


@pytest.mark.django_db
def test_exam_detail_total_is_partial_until_all_leaves_graded(
    client: Client, course: Course, instructor: User, learner: Any
) -> None:
    """``total`` sums graded leaves only; ``all_graded`` flags when it is
    not the complete exam score so the client can label it partial."""
    user, enrollment = learner
    assignment = _exam_assignment(course)
    version = _graded_version(_submission(enrollment, assignment), assignment)
    # A second applicable leaf with no result keeps the total partial.
    Question.objects.create(
        assignment=assignment, title="Question 2", points=Decimal("5.00"), position=1
    )
    release_exam_grades(assignment=assignment, actor=instructor)

    client.force_login(user)
    doc = _json(client.get(EXAM_DETAIL_URL.format(course=course.pk, assignment=assignment.pk)))
    assert doc["version"]["id"] == version.pk
    assert doc["total"] == "4.00"
    assert doc["all_graded"] is False
    assert [q["result"] is None for q in doc["questions"]].count(True) == 1


@pytest.mark.django_db
def test_exam_file_orphaned_uploaded_exam_fails_closed_under_anonymous(
    client: Client, course: Course, instructor: User, learner: Any, private_root: Path
) -> None:
    """Under anonymous grading an uploaded-exam version whose packet link
    was lost (SET_NULL) has no safe variant — the file endpoint 404s
    rather than risk serving identity pixels (ADR 0066)."""
    user, enrollment = learner
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    assignment = _exam_assignment(course)
    submission = _submission(enrollment, assignment)
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=None,
    )
    exam_file = _exam_file(version, "learner-exams/orphan.pdf")
    default_store.put("learner-exams/orphan.pdf", b"%PDF-1.4 orphan")
    release_exam_grades(assignment=assignment, actor=instructor)

    client.force_login(user)
    url = f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/files/{exam_file.pk}/"
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_exam_file_canvas_import_serves_raw_under_anonymous(
    client: Client, course: Course, instructor: User, learner: Any, private_root: Path
) -> None:
    """Canvas-imported files carry no marked identity regions, so they
    serve unchanged even when the course anonymizes grading."""
    user, enrollment = learner
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    assignment = _exam_assignment(course)
    version = _graded_version(_submission(enrollment, assignment), assignment)
    exam_file = _exam_file(version, "learner-exams/canvas.pdf")
    default_store.put("learner-exams/canvas.pdf", b"%PDF-1.4 canvas")
    release_exam_grades(assignment=assignment, actor=instructor)

    client.force_login(user)
    url = f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/files/{exam_file.pk}/"
    response = client.get(url)
    assert response.status_code == 200
    assert b"".join(cast(Any, response).streaming_content) == b"%PDF-1.4 canvas"


@pytest.mark.django_db
def test_exam_file_page_text_end_to_end(
    client: Client, course: Course, instructor: User, learner: Any, private_root: Path
) -> None:
    """LA-01: the page-text endpoint mirrors the file stream's release
    gating and ownership scope; first read lazy-dispatches extraction,
    which completes inline under eager test execution."""
    from apps.lms.pdf_fixtures import PdfPage, build_pdf

    user, enrollment = learner
    assignment = _exam_assignment(course)
    version = _graded_version(_submission(enrollment, assignment), assignment)
    data = build_pdf(
        [
            PdfPage(
                "Midterm answers",
                lines=("My answer to question one is long enough to be embedded text.",),
            )
        ]
    )
    exam_file = _exam_file(version, "learner-exams/pt-own.pdf")
    default_store.put("learner-exams/pt-own.pdf", data)
    url = (
        f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/files/{exam_file.pk}/page-text/"
    )

    client.force_login(user)
    # Unreleased: hidden, same as the file stream.
    assert client.get(url).status_code == 404

    release_exam_grades(assignment=assignment, actor=instructor)
    response = client.get(url)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "complete"
    assert len(body["pages"]) == 1
    assert body["pages"][0]["source"] == "embedded"
    assert "My answer to question one" in body["pages"][0]["text"]


@pytest.mark.django_db
def test_exam_file_page_text_scoped_to_own_version(
    client: Client,
    course: Course,
    connection: LmsConnection,
    instructor: User,
    learner: Any,
    private_root: Path,
) -> None:
    user, enrollment = learner
    assignment = _exam_assignment(course)
    version = _graded_version(_submission(enrollment, assignment), assignment)
    exam_file = _exam_file(version, "learner-exams/pt-scope.pdf")
    default_store.put("learner-exams/pt-scope.pdf", b"%PDF-1.4 scope")

    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-pt2", name="Other Student"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    other_version = _graded_version(_submission(other_enrollment, assignment), assignment)
    other_file = _exam_file(other_version, "learner-exams/pt-other.pdf")
    release_exam_grades(assignment=assignment, actor=instructor)

    client.force_login(user)
    base = f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/files"
    # Another student's file id is out of scope even on the same exam.
    assert client.get(f"{base}/{other_file.pk}/page-text/").status_code == 404

    outsider = User.objects.create_user(email="pt-outsider@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(f"{base}/{exam_file.pk}/page-text/").status_code == 404
