"""P09-02 tests: review approval + export preview bound to eligibility."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams.models import (
    BatchStatus,
    ExamPacket,
    ExamTemplate,
    PacketStatus,
    ScanBatch,
)
from apps.grading import services
from apps.grading.models import GradingResult, ReviewApproval
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)

APPROVAL_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/review/approval/"
APPROVE_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/review/approve/"
PREVIEW_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/review/export-preview/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="ai@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="at@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="ao@example.com", password="pw")


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://ap1",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c-ap",
    )


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ap1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part A", points=Decimal("10.00")
    )


@pytest.fixture
def published(assignment: Assignment, leaf: Question, instructor: User) -> None:
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Core", points=Decimal("5.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


_counter = {"n": 0}


def _submission(
    assignment: Assignment, course: Course, instructor: User, *, name: str, **kw: Any
) -> tuple[Submission, SubmissionVersion]:
    _counter["n"] += 1
    conn = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url=f"fake://apx/{_counter['n']}"
    )
    student = Student.objects.create(
        connection=conn, provider_user_id=f"apu{_counter['n']}", name=name
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(
        assignment=assignment,
        enrollment=enrollment,
        state=kw.pop("state", Submission.State.SUBMITTED),
        **kw,
    )
    version = SubmissionVersion.objects.create(
        submission=sub, attempt=1, provider_submission_id=f"ap-{sub.pk}"
    )
    return sub, version


def _grade(version: SubmissionVersion, question: Question, actor: User, score: str) -> None:
    existing = GradingResult.objects.filter(version=version, question=question).first()
    if existing is None:
        services.create_result(
            version=version,
            question=question,
            actor=actor,
            adjustment=score,
        )
    else:
        services.update_result(
            result=existing,
            actor=actor,
            expected_revision=existing.revision,
            adjustment=score,
        )


def _approval_url(course: Course, assignment: Assignment) -> str:
    return APPROVAL_URL.format(course=course.pk, assignment=assignment.pk)


def _approve_url(course: Course, assignment: Assignment) -> str:
    return APPROVE_URL.format(course=course.pk, assignment=assignment.pk)


def _preview_url(course: Course, assignment: Assignment) -> str:
    return PREVIEW_URL.format(course=course.pk, assignment=assignment.pk)


# --- approval lifecycle -------------------------------------------------------


@pytest.mark.django_db
def test_approve_binds_revision_and_snapshot(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _submission(assignment, course, instructor, name="Bob", state=Submission.State.MISSING)

    client.force_login(instructor)
    resp = client.post(_approve_url(course, assignment))
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assignment.refresh_from_db()
    assert body["grading_revision"] == assignment.grading_revision
    assert body["approved_by_email"] == "ai@example.com"
    assert body["snapshot"]["complete_count"] == 1
    assert body["snapshot"]["students"][0]["student_name"] == "Amy"
    assert body["snapshot"]["students"][0]["total"] == "8.00"

    state = client.get(_approval_url(course, assignment)).json()
    assert state["grading_revision"] == assignment.grading_revision
    assert state["approval_current"] is True
    assert state["approval"]["id"] == body["id"]
    assert state["blockers"] == []


@pytest.mark.django_db
def test_grade_change_stales_approval_but_retains_record(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    client.force_login(instructor)
    first = client.post(_approve_url(course, assignment)).json()

    # A later score save bumps grading_revision and stales the approval.
    _grade(v1, leaf, instructor, "9.00")
    assignment.refresh_from_db()
    state = client.get(_approval_url(course, assignment)).json()
    assert state["approval"]["id"] == first["id"]
    assert state["approval"]["grading_revision"] < state["grading_revision"]
    assert state["approval_current"] is False

    # Re-approval binds the new revision; history is retained.
    second = client.post(_approve_url(course, assignment))
    assert second.status_code == 201
    assert second.json()["grading_revision"] == assignment.grading_revision
    assert ReviewApproval.objects.filter(assignment=assignment).count() == 2


@pytest.mark.django_db
def test_ta_cannot_approve_outsider_gets_404(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
) -> None:
    client.force_login(ta)
    assert client.post(_approve_url(course, assignment)).status_code == 403
    state = client.get(_approval_url(course, assignment))
    assert state.status_code == 200  # members may read approval state

    client.force_login(outsider)
    assert client.post(_approve_url(course, assignment)).status_code == 404
    assert client.get(_approval_url(course, assignment)).status_code == 404
    assert client.get(_preview_url(course, assignment)).status_code == 404


@pytest.mark.django_db
def test_destination_change_stales_approval(
    client: Client,
    course: Course,
    assignment: Assignment,
    connection: LmsConnection,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    client.force_login(instructor)
    first = client.post(_approve_url(course, assignment)).json()
    assert first["snapshot"]["destination"]["external_assignment_id"] == "ext-ap1"

    # Reconnecting the course to a different LMS instance stales the
    # approval even though grading_revision is unchanged.
    connection.base_url = "fake://other"
    connection.save(update_fields=["base_url"])
    state = client.get(_approval_url(course, assignment)).json()
    assert state["approval_current"] is False

    # Re-approval binds the new destination and is current again.
    second = client.post(_approve_url(course, assignment))
    assert second.status_code == 201
    assert client.get(_approval_url(course, assignment)).json()["approval_current"] is True

    # Retargeting the assignment's external id also stales it.
    assignment.external_assignment_id = "ext-ap9"
    assignment.save(update_fields=["external_assignment_id"])
    assert client.get(_approval_url(course, assignment)).json()["approval_current"] is False


# --- identity blockers ---------------------------------------------------------


@pytest.fixture
def uploaded_assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ap2",
        name="Scan Exam",
        points_possible=Decimal("10"),
        ingestion_mode="uploaded_scans",
    )


def _candidate_packet(assignment: Assignment, index: int = 0) -> ExamPacket:
    template = ExamTemplate.objects.create(assignment=assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key=f"b/{assignment.pk}/{index}.pdf",
        sha256=f"{index:064x}",
        page_count=2,
        packet_size=2,
        status=BatchStatus.READY,
    )
    return ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=batch,
        packet_index=index,
        page_map=[0, 1],
        object_key=f"p/{assignment.pk}/{index}.pdf",
        sha256=f"{index + 100:064x}",
        status=PacketStatus.CANDIDATE,
        suggestion={"status": "ambiguous"},
    )


@pytest.mark.django_db
def test_zero_submission_approve_and_export_is_empty_noop(
    assignment: Assignment, published: None, instructor: User
) -> None:
    """Approving a review with no submissions records an empty snapshot;
    export then produces a batch with zero items rather than erroring
    or writing anything to the LMS."""
    approval = services.approve_review(assignment=assignment, actor=instructor)
    assert approval.snapshot["students"] == []
    assert approval.snapshot["complete_count"] == 0

    batch = services.start_export(assignment=assignment, actor=instructor)
    assert batch.items.count() == 0


@pytest.mark.django_db
def test_candidate_packet_does_not_block_approval(
    client: Client,
    course: Course,
    uploaded_assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    """Unconfirmed packets are ignored for grading — they never block."""
    _candidate_packet(uploaded_assignment)

    client.force_login(instructor)
    resp = client.post(_approve_url(course, uploaded_assignment))
    assert resp.status_code == 201

    state = client.get(_approval_url(course, uploaded_assignment)).json()
    assert state["approval_current"] is True
    assert state["blockers"] == []


@pytest.mark.django_db
def test_unfinished_batch_blocks_approval_before_packets_exist(
    client: Client,
    course: Course,
    uploaded_assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    """A queued/processing batch has no packet rows yet but still blocks."""
    template = ExamTemplate.objects.create(assignment=uploaded_assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="b/pending.pdf",
        sha256="f" * 64,
        page_count=2,
        packet_size=2,
        status=BatchStatus.QUEUED,
    )

    client.force_login(instructor)
    resp = client.post(_approve_url(course, uploaded_assignment))
    assert resp.status_code == 409
    blockers = resp.json()["blockers"]
    assert blockers == [
        {
            "packet_id": None,
            "batch_id": batch.pk,
            "packet_index": None,
            "code": "batch_pending",
            "match_status": "queued",
        }
    ]

    # Once split finishes and its packets are resolved, approval opens.
    batch.status = BatchStatus.READY
    batch.save(update_fields=["status"])
    assert client.post(_approve_url(course, uploaded_assignment)).status_code == 201


@pytest.mark.django_db
def test_failed_batch_without_packets_blocks_approval(
    client: Client,
    course: Course,
    uploaded_assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    """A failed split with no packet rows leaves scans unresolved."""
    template = ExamTemplate.objects.create(assignment=uploaded_assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="b/failed.pdf",
        sha256="e" * 64,
        page_count=2,
        packet_size=2,
        status=BatchStatus.FAILED,
        error="render failed",
    )

    client.force_login(instructor)
    resp = client.post(_approve_url(course, uploaded_assignment))
    assert resp.status_code == 409
    assert resp.json()["blockers"] == [
        {
            "packet_id": None,
            "batch_id": batch.pk,
            "packet_index": None,
            "code": "batch_failed",
            "match_status": "failed",
        }
    ]

    # A successful retry clears the blocker.
    batch.status = BatchStatus.READY
    batch.save(update_fields=["status"])
    assert client.post(_approve_url(course, uploaded_assignment)).status_code == 201


@pytest.mark.django_db
def test_failed_batch_with_partial_packets_still_blocks(
    client: Client,
    course: Course,
    uploaded_assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    """Mid-split failure leaves a partial packet set — still unresolved."""
    template = ExamTemplate.objects.create(assignment=uploaded_assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="b/partial.pdf",
        sha256="d" * 64,
        page_count=4,
        packet_size=2,  # expects 2 packets
        status=BatchStatus.FAILED,
        error="render failed",
    )
    # One packet exists and is still unconfirmed — resolving it must not
    # unblock approval while the batch is missing its second packet.
    ExamPacket.objects.create(
        template=template,
        assignment=uploaded_assignment,
        batch=batch,
        packet_index=0,
        page_map=[0, 1],
        object_key="p/partial-0.pdf",
        sha256="d1" + "0" * 62,
        status=PacketStatus.CANDIDATE,
    )

    client.force_login(instructor)
    resp = client.post(_approve_url(course, uploaded_assignment))
    assert resp.status_code == 409
    assert resp.json()["blockers"] == [
        {
            "packet_id": None,
            "batch_id": batch.pk,
            "packet_index": None,
            "code": "batch_failed",
            "match_status": "failed",
        }
    ]

    # Completing the expected packet set clears the batch-level blocker.
    ExamPacket.objects.create(
        template=template,
        assignment=uploaded_assignment,
        batch=batch,
        packet_index=1,
        page_map=[2, 3],
        object_key="p/partial-1.pdf",
        sha256="d2" + "0" * 62,
        status=PacketStatus.CANDIDATE,
    )
    assert client.post(_approve_url(course, uploaded_assignment)).status_code == 201


@pytest.mark.django_db
def test_failed_batch_expected_packets_use_effective_included_pages(
    client: Client,
    course: Course,
    uploaded_assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    """Ignored source pages are not expected packets when a failed split
    is assessed: a corrected 4-effective-page/2-per-packet batch needs
    two packets even though the immutable source PDF has six pages."""
    template = ExamTemplate.objects.create(assignment=uploaded_assignment)
    batch = ScanBatch.objects.create(
        template=template,
        object_key="b/partial-ignored.pdf",
        sha256="f" * 64,
        page_count=6,
        ignored_pages=[0, 1],
        packet_size=2,
        status=BatchStatus.FAILED,
        error="render failed",
    )
    for index, page_map in enumerate(([2, 3], [4, 5])):
        ExamPacket.objects.create(
            template=template,
            assignment=uploaded_assignment,
            batch=batch,
            packet_index=index,
            page_map=page_map,
            object_key=f"p/partial-ignored-{index}.pdf",
            sha256=f"f{index}" + "0" * 62,
            status=PacketStatus.CANDIDATE,
        )

    client.force_login(instructor)
    assert client.post(_approve_url(course, uploaded_assignment)).status_code == 201


# --- export preview -------------------------------------------------------------


@pytest.mark.django_db
def test_export_preview_binds_destination_snapshot_and_revision(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _submission(assignment, course, instructor, name="Bob")  # ungraded -> incomplete

    client.force_login(instructor)
    client.post(_approve_url(course, assignment))

    preview = client.get(_preview_url(course, assignment)).json()
    assignment.refresh_from_db()
    assert preview["grading_revision"] == assignment.grading_revision
    assert preview["approval_current"] is True
    assert preview["destination"]["provider"] == "fake"
    assert preview["destination"]["external_assignment_id"] == "ext-ap1"
    assert preview["destination"]["name"] == "Exam 1"
    # Only fully graded eligible submissions carry exportable totals.
    assert [s["student_name"] for s in preview["students"]] == ["Amy"]
    assert preview["students"][0]["total"] == "8.00"
    assert preview["counts"]["incomplete"] == 1
    assert preview["complete_count"] == 1
    assert preview["blockers"] == []

    # A score change moves the revision; the preview reports the new
    # state while the persisted approval stays bound to the old one.
    _grade(v1, leaf, instructor, "7.00")
    assignment.refresh_from_db()
    preview2 = client.get(_preview_url(course, assignment)).json()
    assert preview2["grading_revision"] == assignment.grading_revision
    assert preview2["approval_current"] is False
    assert preview2["students"][0]["total"] == "7.00"
