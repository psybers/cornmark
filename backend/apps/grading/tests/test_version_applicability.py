"""ADR 0058 applicability tests: per-version question sets drive grading
denominators, N/A cells, result-save rejection, and review/CSV output.
"""

from decimal import Decimal
from typing import Any

import pytest
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams import matching
from apps.exams import services as exam_services
from apps.exams.models import ExamPacket, PacketStatus
from apps.grading import services
from apps.grading.models import GradingClaim
from apps.jobs.models import JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from config.exceptions import ConflictError


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="ai@example.com", password="pw")


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c1",
        last_roster_sync_at=timezone.now(),
    )


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ai1",
        name="Exam 1",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def leaf_a(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part A", points=Decimal("10.00")
    )


@pytest.fixture
def leaf_b(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part B", points=Decimal("10.00")
    )


@pytest.fixture
def published(assignment: Assignment, leaf_a: Question, leaf_b: Question, instructor: User) -> None:
    for leaf in (leaf_a, leaf_b):
        outline_services.create_rubric_entry(
            question=leaf, kind="item", title="Core", points=Decimal("5.00")
        )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


MARKER_REGION = {"kind": "marker", "page": 0, "rect": [0.6, 0.02, 0.3, 0.04]}
NAME_REGION = {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}


def _version_b(template: Any, instructor: User, leaf_a: Question) -> Any:
    """Second version applying only ``leaf_a``."""
    version_a = template.versions.order_by("position", "id").first()
    assert version_a is not None
    exam_services.update_version_meta(
        version=version_a, actor=instructor, marker_texts=["Version A"]
    )
    rev = version_a.current_revision
    assert rev is not None
    exam_services.create_revision(
        version=version_a,
        actor=instructor,
        expected_revision_id=rev.pk,
        regions=[NAME_REGION, MARKER_REGION],
    )
    version_b, _warnings = exam_services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=EXAM_PDF_3PAGE,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
        applicable_questions=[leaf_a.pk],
    )
    return version_b


def _confirmed_version_on(
    *,
    template: Any,
    version: Any,
    course: Course,
    connection: LmsConnection,
    instructor: User,
    name: str,
) -> SubmissionVersion:
    """Split a one-packet scan batch for ``version`` and confirm it."""
    scan = build_pdf([PdfPage(f"Scan p{i}") for i in range(3)])
    batch, _created = exam_services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=scan,
        filename="scan.pdf",
        version=version,
    )
    job, _j = create_job(
        kind=exam_services.KIND_BATCH_SPLIT,
        actor=None,
        course=course,
        dedup_suffix=str(batch.pk),
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    exam_services.split_scan_batch(item, job)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    assert packet.status == PacketStatus.CANDIDATE
    student = Student.objects.create(connection=connection, provider_user_id=f"u-{name}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    packet.refresh_from_db()
    version_row = packet.submission_versions.get()
    return version_row


@pytest.fixture
def versioned_setup(
    private_root: Any,
    assignment: Assignment,
    instructor: User,
    connection: LmsConnection,
    course: Course,
    leaf_a: Question,
    leaf_b: Question,
    published: None,
) -> dict[str, Any]:
    """Template with version A (all questions) + version B (leaf_a only)
    and one confirmed packet-backed submission on version B."""
    template = exam_services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    version_b = _version_b(template, instructor, leaf_a)
    sv = _confirmed_version_on(
        template=template,
        version=version_b,
        course=course,
        connection=connection,
        instructor=instructor,
        name="Bea",
    )
    return {"template": template, "version_b": version_b, "sv": sv}


def test_claim_release_ignores_versions_where_question_is_not_applicable(
    versioned_setup: dict[str, Any],
    course: Course,
    connection: LmsConnection,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
) -> None:
    template = versioned_setup["template"]
    version_a = template.versions.order_by("position", "id").first()
    assert version_a is not None
    version_c, _warnings = exam_services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=EXAM_PDF_3PAGE,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version C"],
        applicable_questions=[leaf_b.pk],
    )
    sv_b = versioned_setup["sv"]
    _sv_c = _confirmed_version_on(
        template=template,
        version=version_c,
        course=course,
        connection=connection,
        instructor=instructor,
        name="Cara",
    )
    GradingClaim.objects.create(
        user=instructor,
        version=sv_b,
        question=leaf_a,
        expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
    )

    services.create_result(version=sv_b, question=leaf_a, actor=instructor)

    assert not GradingClaim.objects.filter(question=leaf_a).exists()


def test_save_rejected_for_inapplicable_question(
    versioned_setup: dict[str, Any], leaf_a: Question, leaf_b: Question, instructor: User
) -> None:
    sv = versioned_setup["sv"]
    assert sv.exam_packet_id is not None
    services.create_result(version=sv, question=leaf_a, actor=instructor, adjustment="8.00")
    with pytest.raises(exceptions.ValidationError) as excinfo:
        services.create_result(version=sv, question=leaf_b, actor=instructor, adjustment="8.00")
    assert "not on the student's exam version" in str(excinfo.value)


def test_applicable_ids_resolution(
    versioned_setup: dict[str, Any], leaf_a: Question, leaf_b: Question
) -> None:
    sv = versioned_setup["sv"]
    applicable = services._exam_version_applicable_ids(sv)
    assert applicable == {leaf_a.pk}
    # Canvas-style packet-less versions stay unrestricted.
    assert services._exam_version_applicable_ids(None) is None


def test_review_dataset_marks_n_a_and_per_version_totals(
    versioned_setup: dict[str, Any],
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
) -> None:
    sv = versioned_setup["sv"]
    services.create_result(version=sv, question=leaf_a, actor=instructor, adjustment="8.00")
    dataset = services.review_dataset(assignment=assignment)
    assert dataset["students"][0]["state"] == "complete"
    scores = dataset["students"][0]["scores"]
    assert scores[str(leaf_a.pk)] == "8.00"
    assert scores[str(leaf_b.pk)] == "n/a"
    # Total is the applicable-only sum (10-point question, not 20).
    assert dataset["students"][0]["total"] == "8.00"
    # Per-question stats: leaf_b has no applicable population.
    per_q = {q["question_id"]: q for q in dataset["per_question"]}
    assert per_q[leaf_b.pk]["applicable"] == 0
    assert per_q[leaf_b.pk]["graded"] == 0
    assert per_q[leaf_b.pk]["complete"] is False
    assert per_q[leaf_b.pk]["count"] == 0
    assert per_q[leaf_a.pk]["applicable"] == 1
    assert per_q[leaf_a.pk]["graded"] == 1
    assert per_q[leaf_a.pk]["complete"] is True
    assert per_q[leaf_a.pk]["count"] == 1


def test_empty_applicable_set_is_never_complete(
    versioned_setup: dict[str, Any], assignment: Assignment
) -> None:
    """A version applying zero scored leaves can never be fully graded.

    Without this guard the student reported ``complete`` with total
    ``0.00`` and became an export target writing zero to the LMS —
    ``start_export`` selects exactly ``state == "complete"`` rows with a
    non-null total from the approval snapshot.
    """
    version = versioned_setup["version_b"]
    version.applicable_questions = []
    version.save(update_fields=["applicable_questions"])

    dataset = services.review_dataset(assignment=assignment)
    row = dataset["students"][0]
    assert row["state"] == "incomplete"
    assert row["total"] is None
    assert set(row["scores"].values()) == {"n/a"}
    assert dataset["counts"]["incomplete"] == 1
    assert dataset["complete_count"] == 0
    # No statistics may be computed over an empty applicable population.
    assert dataset["totals"]["count"] == 0
    assert dataset["histogram"] == []


def test_matrix_cell_n_a(
    versioned_setup: dict[str, Any], assignment: Assignment, leaf_b: Question
) -> None:
    matrix = services.grading_matrix(assignment=assignment)
    row = matrix["results"][0]
    assert row["cells"][str(leaf_b.pk)] == "n/a"


def test_progress_uses_applicable_denominator(
    versioned_setup: dict[str, Any], assignment: Assignment, leaf_a: Question, leaf_b: Question
) -> None:
    progress = services.grading_progress(assignment=assignment)
    # One eligible version applying only leaf_a → 1 cell, not 2.
    assert progress["total_cells"] == 1
    per_q = {q["question_id"]: q for q in progress["per_question"]}
    assert per_q[leaf_a.pk]["applicable"] == 1
    assert per_q[leaf_b.pk]["applicable"] == 0


def test_csv_shows_n_a(
    versioned_setup: dict[str, Any],
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
) -> None:
    sv = versioned_setup["sv"]
    services.create_result(version=sv, question=leaf_a, actor=instructor, adjustment="8.00")
    dataset = services.review_dataset(assignment=assignment)
    csv_text = services.review_csv(assignment=assignment, dataset=dataset)
    assert "n/a" in csv_text


def test_update_version_questions_blocks_removal_after_grading(
    versioned_setup: dict[str, Any],
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
) -> None:
    """PLAN.md §3 lock-after-grading: once a (version, question) pair has
    a persisted GradingResult, removing that question from the version's
    applicable set is rejected — it would silently change denominators.
    Removing an ungraded question stays allowed."""
    version_b = versioned_setup["version_b"]  # applies [leaf_a] only
    sv = versioned_setup["sv"]
    services.create_result(version=sv, question=leaf_a, actor=instructor, adjustment="8.00")

    with pytest.raises(ConflictError, match="graded results"):
        exam_services.update_version_questions(
            version=version_b,
            actor=instructor,
            expected_revision=version_b.revision,
            question_ids=[],
        )
    version_b.refresh_from_db()
    assert version_b.applicable_questions == [leaf_a.pk]

    # Version A applies both leaves; leaf_b has no graded result, so
    # dropping it is permitted.
    template = versioned_setup["template"]
    version_a = template.versions.order_by("position", "id").first()
    assert version_a is not None
    updated = exam_services.update_version_questions(
        version=version_a,
        actor=instructor,
        expected_revision=version_a.revision,
        question_ids=[leaf_a.pk],
    )
    assert updated.applicable_questions == [leaf_a.pk]
