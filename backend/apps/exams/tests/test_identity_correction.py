"""P06-04 identity correction: preview, audited apply, collisions, races."""

import threading
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams import identity, matching, services
from apps.exams.models import ExamPacket, PacketStatus
from apps.grading import services as grading_services
from apps.grading.models import GradingResult
from apps.jobs.models import JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from config.exceptions import ConflictError

SCAN_6PAGE = build_pdf([PdfPage(f"Scan p{i}", (f"packet page {i}",)) for i in range(6)])


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner-ic@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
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
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor-ic@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta-ic@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider-ic@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def template(private_root: Any, assignment: Assignment, instructor: User) -> Any:
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}],
    )
    tpl.refresh_from_db()
    return tpl


@pytest.fixture
def packets(private_root: Any, template: Any, instructor: User) -> list[ExamPacket]:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT,
        actor=None,
        course=template.assignment.course,
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    return list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))


@pytest.fixture
def student_a(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(connection=connection, provider_user_id="u-a", name="Alice A")
    Enrollment.objects.create(course=course, student=st)
    return st


@pytest.fixture
def student_b(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(connection=connection, provider_user_id="u-b", name="Bob B")
    Enrollment.objects.create(course=course, student=st)
    return st


@pytest.fixture
def leaf(assignment: Assignment, instructor: User) -> Question:
    """Published outline so grading saves are allowed."""
    q = outline_services.create_question(assignment=assignment, title="Q1", points=Decimal("10.00"))
    outline_services.update_rubric_config(
        question=q,
        scoring_mode="manual",
        scoring_mode_set=True,
        manual_base=Decimal("0.00"),
        manual_base_set=True,
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    return q


def _enrollment(student: Student, course: Course) -> Enrollment:
    return Enrollment.objects.get(course=course, student=student)


def _confirm(packet: ExamPacket, enrollment: Enrollment, instructor: User) -> None:
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)


def _packet_version(packet: ExamPacket) -> SubmissionVersion:
    return packet.submission_versions.get(superseded=False)


def _submission_for(assignment: Assignment, enrollment: Enrollment) -> Submission:
    sub, _ = Submission.objects.get_or_create(assignment=assignment, enrollment=enrollment)
    return sub


# --- preview ----------------------------------------------------------------


@pytest.mark.django_db
def test_preview_reports_impact(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
    leaf: Question,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    packets[0].refresh_from_db()
    version = _packet_version(packets[0])
    grading_services.create_result(
        version=version, question=leaf, actor=instructor, status="graded", manual_score="7.50"
    )

    preview = identity.preview_identity_correction(packet=packets[0], enrollment_id=enr_b.pk)
    assert preview["from_enrollment_id"] == enr_a.pk
    assert preview["to_enrollment_id"] == enr_b.pk
    assert preview["to_student_name"] == "Bob B"
    assert preview["grading_started"] is True
    assert preview["results"]["result_count"] == 1
    assert preview["results"]["graded_count"] == 1
    assert preview["results"]["graded_score_total"] == "7.50"
    assert preview["target"]["requires_acknowledgement"] is False
    assert preview["blockers"] == []


@pytest.mark.django_db
def test_preview_reports_blockers(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    # Candidate packet -> not confirmed blocker.
    preview = identity.preview_identity_correction(packet=packets[0], enrollment_id=enr_b.pk)
    assert any("confirmed" in b for b in preview["blockers"])
    # Same-student blocker.
    _confirm(packets[0], enr_a, instructor)
    packets[0].refresh_from_db()
    preview = identity.preview_identity_correction(packet=packets[0], enrollment_id=enr_a.pk)
    assert any("already" in b for b in preview["blockers"])


# --- apply -------------------------------------------------------------------


@pytest.mark.django_db
def test_correction_moves_scores_and_preserves_history(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    leaf: Question,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    packet = packets[0]
    _confirm(packet, enr_a, instructor)
    old_version = _packet_version(packet)
    graded = grading_services.create_result(
        version=old_version,
        question=leaf,
        actor=instructor,
        status="graded",
        manual_score="7.50",
        comment="solid",
    )
    packet.refresh_from_db()
    packet, info = identity.correct_packet_identity(
        packet=packet,
        enrollment=enr_b,
        actor=instructor,
        expected_match_version=packet.match_version,
    )

    # Packet now points at Bob; audit trail records the correction.
    assert packet.enrollment_id == enr_b.pk
    last = packet.match_history[-1]
    assert last["action"] == "identity_correction"
    assert last["previous"]["enrollment_id"] == enr_a.pk
    assert info["transferred_result_count"] == 1

    # Old version superseded but keeps its result rows as frozen history.
    old_version.refresh_from_db()
    assert old_version.superseded is True
    assert GradingResult.objects.filter(version=old_version).count() == 1

    # New version on Bob's submission carries the copied result.
    new_version = SubmissionVersion.objects.get(pk=info["new_version_id"])
    assert new_version.submission.enrollment_id == enr_b.pk
    assert new_version.exam_packet_id == packet.pk
    assert new_version.superseded is False
    new_result = GradingResult.objects.get(version=new_version, question=leaf)
    assert new_result.status == "graded"
    assert new_result.score == Decimal("7.50")
    assert new_result.manual_score == Decimal("7.50")
    assert new_result.comment == "solid"
    assert new_result.revision == graded.revision
    assert new_result.first_grader_id == instructor.pk
    assert new_result.entries.count() == 1

    # Source submission lost its only active version -> missing again.
    src = Submission.objects.get(assignment=assignment, enrollment=enr_a)
    assert src.state == Submission.State.MISSING
    dst = Submission.objects.get(assignment=assignment, enrollment=enr_b)
    assert dst.state == Submission.State.SUBMITTED
    assert grading_services.active_version(dst) == new_version

    # Results revision bumped atomically with the correction.
    assignment.refresh_from_db()
    assert assignment.grading_revision >= 1


@pytest.mark.django_db
def test_correction_rejects_unconfirmed_and_same_target(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    with pytest.raises(matching.MatchError):
        identity.correct_packet_identity(
            packet=packets[0],
            enrollment=enr_b,
            actor=instructor,
            expected_match_version=packets[0].match_version,
        )
    _confirm(packets[0], enr_a, instructor)
    packets[0].refresh_from_db()
    with pytest.raises(matching.MatchError, match="already confirmed"):
        identity.correct_packet_identity(
            packet=packets[0],
            enrollment=enr_a,
            actor=instructor,
            expected_match_version=packets[0].match_version,
        )


@pytest.mark.django_db
def test_correction_rejects_target_packet_collision(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    _confirm(packets[1], enr_b, instructor)
    packets[0].refresh_from_db()
    with pytest.raises(ConflictError, match="already has a confirmed packet"):
        identity.correct_packet_identity(
            packet=packets[0],
            enrollment=enr_b,
            actor=instructor,
            expected_match_version=packets[0].match_version,
        )


@pytest.mark.django_db
def test_correction_target_graded_work_requires_acknowledgement(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    leaf: Question,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    # Bob already has his own graded attempt (e.g. a second packet later
    # excluded, or LMS-imported work).
    bob_sub = _submission_for(assignment, enr_b)
    bob_sub.state = Submission.State.SUBMITTED
    bob_sub.save(update_fields=["state"])
    bob_version = SubmissionVersion.objects.create(
        submission=bob_sub,
        attempt=1,
        provider_submission_id="bob-own-1",
    )
    grading_services.create_result(
        version=bob_version, question=leaf, actor=instructor, status="graded"
    )

    packets[0].refresh_from_db()
    with pytest.raises(ConflictError, match="acknowledge") as exc_info:
        identity.correct_packet_identity(
            packet=packets[0],
            enrollment=enr_b,
            actor=instructor,
            expected_match_version=packets[0].match_version,
        )
    assert exc_info.value.payload is not None
    assert exc_info.value.payload["target_active_result_count"] == 1

    packets[0].refresh_from_db()
    packet, _info = identity.correct_packet_identity(
        packet=packets[0],
        enrollment=enr_b,
        actor=instructor,
        expected_match_version=packets[0].match_version,
        acknowledge_target_work=True,
    )
    assert packet.enrollment_id == enr_b.pk
    # Bob's prior version is preserved (non-active, not superseded by us).
    bob_version.refresh_from_db()
    assert bob_version.superseded is False
    assert GradingResult.objects.filter(version=bob_version).count() == 1


@pytest.mark.django_db
def test_correction_stale_match_version_conflicts(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    packets[0].refresh_from_db()
    with pytest.raises(ConflictError, match="match state changed"):
        identity.correct_packet_identity(
            packet=packets[0],
            enrollment=enr_b,
            actor=instructor,
            expected_match_version=packets[0].match_version - 1,
        )


@pytest.mark.django_db
def test_ordinary_reassign_blocked_after_grading_but_exclude_allowed(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    leaf: Question,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    version = _packet_version(packets[0])
    grading_services.create_result(version=version, question=leaf, actor=instructor)
    assignment.refresh_from_db()
    assert assignment.grading_started_at is not None

    # Ordinary reassignment is blocked; the correction flow is the path.
    with pytest.raises(ConflictError, match="identity-correction"):
        matching.confirm_packet(packet=packets[0], enrollment=enr_b, actor=instructor)
    # Same-student re-confirm stays idempotent; exclude still works.
    matching.confirm_packet(packet=packets[0], enrollment=enr_a, actor=instructor)
    matching.exclude_packet(packet=packets[0], actor=instructor, reason="wrong scan")
    packets[0].refresh_from_db()
    assert packets[0].status == PacketStatus.EXCLUDED


@pytest.mark.django_db
def test_match_mutations_bump_grading_revision(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    leaf: Question,
) -> None:
    """Every mutation that changes the active results set bumps the
    results revision Phase 9 binds review/export snapshots to."""
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    version = _packet_version(packets[0])
    grading_services.create_result(version=version, question=leaf, actor=instructor)
    assignment.refresh_from_db()
    rev_after_save = assignment.grading_revision
    assert rev_after_save >= 1

    # Excluding the graded packet supersedes its version — the results
    # set changes, so the revision must bump atomically.
    matching.exclude_packet(packet=packets[0], actor=instructor, reason="wrong scan")
    assignment.refresh_from_db()
    assert assignment.grading_revision == rev_after_save + 1
    # Idempotent re-exclude is a no-op and must not bump again.
    matching.exclude_packet(packet=packets[0], actor=instructor, reason="wrong scan")
    assignment.refresh_from_db()
    assert assignment.grading_revision == rev_after_save + 1

    # Confirming another candidate post-grading adds active work —
    # also an attempt change that invalidates snapshots.
    _confirm(packets[1], enr_b, instructor)
    assignment.refresh_from_db()
    assert assignment.grading_revision == rev_after_save + 2


# --- concurrency (real PostgreSQL, independent connections) ------------------


@pytest.mark.django_db(transaction=True)
def test_correction_races_grading_save_serializes(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    leaf: Question,
) -> None:
    """Save on the packet's version vs identity correction.

    Both serialize on the assignment row. If the save wins it commits
    before the supersede and its result is copied to the corrected
    version; if the correction wins the version is superseded and the
    save 409s. No result may be lost or land on ineligible state.
    """
    from django.db import connection

    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    packet = packets[0]
    _confirm(packet, enr_a, instructor)
    packet.refresh_from_db()
    version = _packet_version(packet)
    expected = packet.match_version
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def saver() -> None:
        try:
            barrier.wait(timeout=10)
            grading_services.create_result(version=version, question=leaf, actor=instructor)
            outcomes["save"] = "ok"
        except ConflictError:
            outcomes["save"] = "conflict"
        finally:
            connection.close()

    def corrector() -> None:
        try:
            barrier.wait(timeout=10)
            identity.correct_packet_identity(
                packet=packet,
                enrollment=enr_b,
                actor=instructor,
                expected_match_version=expected,
            )
            outcomes["correct"] = "ok"
        except Exception as exc:
            outcomes["correct"] = f"err:{exc}"
        finally:
            connection.close()

    threads = [threading.Thread(target=saver), threading.Thread(target=corrector)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert outcomes["correct"] == "ok"
    assert outcomes["save"] in {"ok", "conflict"}

    packet.refresh_from_db()
    assert packet.enrollment_id == enr_b.pk
    old_version = SubmissionVersion.objects.get(pk=version.pk)
    assert old_version.superseded is True
    new_version = packet.submission_versions.get(superseded=False)
    assert new_version.submission.enrollment_id == enr_b.pk
    if outcomes["save"] == "ok":
        # Save committed pre-supersede: result preserved on the old
        # version AND copied onto the corrected version.
        assert GradingResult.objects.filter(version=old_version).count() == 1
        assert GradingResult.objects.filter(version=new_version).count() == 1
    else:
        assert not GradingResult.objects.filter(version=old_version).exists()
        assert not GradingResult.objects.filter(version=new_version).exists()


# --- API ---------------------------------------------------------------------


def _base(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"


def _corr_url(course: Course, assignment: Assignment, packet: ExamPacket) -> str:
    return f"{_base(course, assignment)}/exam-packets/{packet.pk}/identity-correction/"


@pytest.mark.django_db
def test_api_identity_correction_flow(
    client: Client,
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    client.force_login(instructor)
    url = _corr_url(course, assignment, packets[0])

    # Preview requires enrollment_id.
    assert client.get(url).status_code == 400
    preview = client.get(url, {"enrollment_id": enr_b.pk})
    assert preview.status_code == 200
    body = preview.json()
    assert body["to_student_name"] == "Bob B"
    assert body["blockers"] == []

    packets[0].refresh_from_db()
    resp = client.post(
        url,
        {
            "enrollment_id": enr_b.pk,
            "expected_match_version": packets[0].match_version,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.json()
    data = resp.json()
    assert data["packet"]["enrollment_id"] == enr_b.pk
    assert data["transferred_result_count"] == 0
    assert data["grading_revision"] >= 1


@pytest.mark.django_db
def test_api_identity_correction_requires_instructor(
    client: Client,
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
) -> None:
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    _confirm(packets[0], enr_a, instructor)
    url = _corr_url(course, assignment, packets[0])

    client.force_login(ta)
    assert client.get(url, {"enrollment_id": enr_b.pk}).status_code == 403
    assert (
        client.post(
            url,
            {"enrollment_id": enr_b.pk, "expected_match_version": 1},
            content_type="application/json",
        ).status_code
        == 403
    )

    client.force_login(outsider)
    assert client.get(url, {"enrollment_id": enr_b.pk}).status_code == 404
