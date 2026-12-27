"""Course exam-attention summary API tests."""

from decimal import Decimal

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams.models import BatchStatus, ExamPacket, ExamTemplate, PacketStatus, ScanBatch
from apps.grading.models import ExportBatch, ExportItem, GradingResult, ReviewApproval
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.projects import services as project_services
from apps.projects.models import CodeAttempt, ProjectVersion, TestRun
from apps.quizzes import services as quiz_services
from apps.quizzes.models import QuizAnswerGrade, QuizAttempt


def attention_url(course: Course) -> str:
    return f"/api/v1/courses/{course.pk}/exam-attention/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="attention-instructor@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://attention",
        status=LmsConnection.Status.ACTIVE,
    )
    course = Course.objects.create(
        name="Attention course",
        lms_connection=connection,
        external_course_id="attention-course",
    )
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


def _student(course: Course, *, suffix: str) -> Enrollment:
    connection = course.lms_connection
    assert connection is not None
    student = Student.objects.create(
        connection=connection,
        provider_user_id=f"attention-{suffix}",
        # Obviously synthetic roster person; never a real student record.
        name="Alex Doe" if suffix == "one" else "Blair Doe",
    )
    return Enrollment.objects.create(course=course, student=student)


def _submission(
    assignment: Assignment, enrollment: Enrollment, *, attempt: int
) -> SubmissionVersion:
    submission = Submission.objects.create(
        assignment=assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    return SubmissionVersion.objects.create(
        submission=submission,
        attempt=attempt,
        provider_submission_id=f"attention-version-{submission.pk}",
    )


@pytest.mark.django_db
def test_exam_attention_counts_work_without_student_identifiers(
    client: Client, course: Course, instructor: User
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="attention-exam",
        name="Attention exam",
        points_possible=Decimal("10.00"),
        ingestion_mode="uploaded_scans",
    )
    question = Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("10.00"), position=0
    )
    first = _submission(assignment, _student(course, suffix="one"), attempt=1)
    _submission(assignment, _student(course, suffix="two"), attempt=1)
    GradingResult.objects.create(
        version=first,
        question=question,
        status=GradingResult.Status.GRADED,
        score=Decimal("8.00"),
        revision=1,
    )
    # The production save path bumps this monotonic revision atomically;
    # mirror the resulting state so the older approval below is stale.
    Assignment.objects.filter(pk=assignment.pk).update(grading_revision=1)

    template = ExamTemplate.objects.create(assignment=assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="attention/batch.pdf",
        sha256="a" * 64,
        page_count=2,
        status=BatchStatus.QUEUED,
    )
    ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=batch,
        packet_index=0,
        page_map=[0, 1],
        object_key="attention/packet.pdf",
        sha256="b" * 64,
        status=PacketStatus.CANDIDATE,
    )

    # Grading the first row bumped the assignment revision, so binding this
    # approval to revision zero exercises the explicit stale state.
    approval = ReviewApproval.objects.create(
        assignment=assignment,
        approved_by=instructor,
        grading_revision=0,
        snapshot={},
    )
    export_batch = ExportBatch.objects.create(
        assignment=assignment,
        approval=approval,
        grading_revision=0,
        destination={},
    )
    ExportItem.objects.create(
        batch=export_batch,
        position=0,
        student_name="Alex Doe",
        provider_user_id="attention-one",
        intended_total=Decimal("8.00"),
        status=ExportItem.Status.FAILED,
    )
    ExportItem.objects.create(
        batch=export_batch,
        position=1,
        student_name="Blair Doe",
        provider_user_id="attention-two",
        intended_total=Decimal("7.00"),
        status=ExportItem.Status.UNCERTAIN,
    )
    ExportItem.objects.create(
        batch=export_batch,
        position=2,
        student_name="Casey Doe",
        provider_user_id="attention-three",
        intended_total=Decimal("8.00"),
        status=ExportItem.Status.ACCEPTED,
        needs_reexport=True,
    )

    client.force_login(instructor)
    response = client.get(attention_url(course))
    assert response.status_code == 200, response.content
    rows = response.json()
    assert rows == [
        {
            "assignment_id": assignment.pk,
            "unresolved_batch_count": 1,
            "unverified_packet_count": 1,
            "eligible_count": 2,
            "complete_count": 1,
            "incomplete_count": 1,
            "approval_state": "stale",
            "export_failed_count": 1,
            "export_uncertain_count": 1,
            "needs_reexport_count": 1,
        }
    ]
    assert "Alex Doe" not in response.content.decode()
    assert "attention-one" not in response.content.decode()


@pytest.mark.django_db
def test_exam_attention_failed_batch_expected_packets_use_effective_pages(
    client: Client, course: Course, instructor: User
) -> None:
    """Course attention matches review/export accounting: explicitly
    ignored pages are not missing packets for a failed corrected batch."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="attention-ignored-batch",
        name="Attention ignored batch exam",
        points_possible=Decimal("10.00"),
        ingestion_mode="uploaded_scans",
    )
    template = ExamTemplate.objects.create(assignment=assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="attention/ignored-batch.pdf",
        sha256="c" * 64,
        page_count=6,
        ignored_pages=[0, 1],
        packet_size=2,
        status=BatchStatus.FAILED,
    )
    for index, page_map in enumerate(([2, 3], [4, 5])):
        ExamPacket.objects.create(
            template=template,
            assignment=assignment,
            batch=batch,
            packet_index=index,
            page_map=page_map,
            object_key=f"attention/ignored-packet-{index}.pdf",
            sha256=f"c{index}" + "0" * 62,
            status=PacketStatus.CANDIDATE,
        )

    client.force_login(instructor)
    response = client.get(attention_url(course))
    assert response.status_code == 200, response.content
    row = next(item for item in response.json() if item["assignment_id"] == assignment.pk)
    assert row["unresolved_batch_count"] == 0


@pytest.mark.django_db
def test_export_attention_survives_newer_clean_partial_reexport(
    client: Client, course: Course, instructor: User
) -> None:
    """A narrow successful re-export does not erase other recipients' failures."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="attention-export-history",
        name="Attention export history exam",
        points_possible=Decimal("10.00"),
        ingestion_mode="uploaded_scans",
    )
    ExamTemplate.objects.create(assignment=assignment)

    full_batch = ExportBatch.objects.create(
        assignment=assignment,
        grading_revision=0,
        destination={},
    )
    ExportItem.objects.create(
        batch=full_batch,
        position=0,
        student_name="Alex Doe",
        provider_user_id="attention-one",
        intended_total=Decimal("8.00"),
        status=ExportItem.Status.FAILED,
    )
    ExportItem.objects.create(
        batch=full_batch,
        position=1,
        student_name="Casey Doe",
        provider_user_id="attention-three",
        intended_total=Decimal("7.00"),
        status=ExportItem.Status.UNCERTAIN,
    )

    # This newer batch intentionally omits both unresolved recipients: a
    # targeted re-export only contains previously accepted diverged targets.
    partial_reexport = ExportBatch.objects.create(
        assignment=assignment,
        grading_revision=0,
        destination={},
        reexport=True,
    )
    ExportItem.objects.create(
        batch=partial_reexport,
        position=0,
        student_name="Blair Doe",
        provider_user_id="attention-two",
        intended_total=Decimal("9.00"),
        status=ExportItem.Status.ACCEPTED,
    )

    client.force_login(instructor)
    response = client.get(attention_url(course))
    assert response.status_code == 200, response.content
    row = next(row for row in response.json() if row["assignment_id"] == assignment.pk)
    assert row["export_failed_count"] == 1
    assert row["export_uncertain_count"] == 1


def _complete_exam_submission(course: Course, suffix: str) -> Assignment:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"attention-scaling-{suffix}",
        name=f"Attention scaling exam {suffix}",
        points_possible=Decimal("10.00"),
        ingestion_mode="uploaded_scans",
    )
    question = Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("10.00"), position=0
    )
    version = _submission(assignment, _student(course, suffix=f"scaling-{suffix}"), attempt=1)
    GradingResult.objects.create(
        version=version,
        question=question,
        status=GradingResult.Status.GRADED,
        score=Decimal("10.00"),
        revision=1,
    )
    return assignment


@pytest.mark.django_db
def test_exam_attention_query_count_does_not_scale_per_exam(
    client: Client, course: Course, instructor: User
) -> None:
    first = _complete_exam_submission(course, "one")
    client.force_login(instructor)

    with CaptureQueriesContext(connection) as baseline_queries:
        response = client.get(attention_url(course))
    assert response.status_code == 200, response.content
    assert response.json()[0]["assignment_id"] == first.pk
    baseline_count = len(baseline_queries)

    second = _complete_exam_submission(course, "two")
    third = _complete_exam_submission(course, "three")
    with CaptureQueriesContext(connection) as scaled_queries:
        response = client.get(attention_url(course))
    assert response.status_code == 200, response.content
    assert {row["assignment_id"] for row in response.json()} == {
        first.pk,
        second.pk,
        third.pk,
    }
    assert all(row["complete_count"] == 1 for row in response.json())
    assert len(scaled_queries) == baseline_count


@pytest.mark.django_db
def test_exam_attention_hides_course_from_nonmember(client: Client, course: Course) -> None:
    outsider = User.objects.create_user(email="attention-outsider@example.com", password="pw")
    client.force_login(outsider)
    response = client.get(attention_url(course))
    assert response.status_code == 404


@pytest.mark.django_db
def test_exam_attention_excludes_graded_quizzes_and_code_projects(
    client: Client, course: Course, instructor: User
) -> None:
    """Quiz/project grade signals must not create zero-row exam attention."""
    enrollment = _student(course, suffix="one")

    quiz_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="attention-quiz",
        name="Attention quiz",
        points_possible=Decimal("4.00"),
    )
    quiz = quiz_services.create_quiz(course=course, assignment=quiz_assignment)
    quiz_question = quiz_services.create_question(
        quiz=quiz,
        title="Quiz question",
        points="4",
        question_type="short_answer",
        expected={"accepted": ["x"]},
    )
    quiz_attempt = QuizAttempt.objects.create(
        quiz=quiz,
        enrollment=enrollment,
        state=QuizAttempt.State.SUBMITTED,
    )
    QuizAnswerGrade.objects.create(
        attempt=quiz_attempt,
        question=quiz_question,
        state=QuizAnswerGrade.State.GRADED,
        points=Decimal("4.00"),
        max_points=Decimal("4.00"),
        source=QuizAnswerGrade.Source.AUTO,
    )

    project_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="attention-project",
        name="Attention project",
        points_possible=Decimal("2.00"),
    )
    project = project_services.create_project(course=course, assignment=project_assignment)
    project_version = ProjectVersion.objects.create(
        project=project,
        version=1,
        snapshot={},
        checksum="0" * 64,
        published_at=timezone.now(),
    )
    code_attempt = CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=instructor,
        project_version=project_version,
        attempt_number=1,
    )
    TestRun.objects.create(
        attempt=code_attempt,
        project_version=project_version,
        test_ref="test-one",
        status=TestRun.Status.PASSED,
        score=Decimal("2.00"),
    )

    client.force_login(instructor)
    assignments_response = client.get(f"/api/v1/courses/{course.pk}/assignments/")
    assert assignments_response.status_code == 200, assignments_response.content
    assignment_rows = {row["name"]: row for row in assignments_response.json()["results"]}
    assert assignment_rows["Attention quiz"]["has_grades"] is True
    assert assignment_rows["Attention project"]["has_grades"] is True

    response = client.get(attention_url(course))
    assert response.status_code == 200, response.content
    assert response.json() == []
