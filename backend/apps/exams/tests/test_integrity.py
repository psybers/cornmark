"""P03-06 match-integrity: audit trail, verification reopen, reprocessing."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.exams import matching, ocr, services
from apps.exams.models import ExamPacket, IdentityRead, PacketStatus
from apps.jobs.models import JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf

SCAN_6PAGE = build_pdf([PdfPage(f"Scan p{i}", (f"packet page {i}",)) for i in range(6)])
SCAN_6PAGE_B = build_pdf([PdfPage(f"Scan2 p{i}", (f"second batch page {i}",)) for i in range(6)])

ID_REGION = {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]}
NAME_REGION = {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner4@example.com", password="pw")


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
    return User.objects.create_user(email="instructor4@example.com", password="pw")


@pytest.fixture
def template(private_root: Any, assignment: Assignment, instructor: User) -> Any:
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[NAME_REGION, ID_REGION],
    )
    tpl.refresh_from_db()
    return tpl


def _split(template: Any, instructor: User, pdf_bytes: bytes = SCAN_6PAGE) -> list[ExamPacket]:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=pdf_bytes)
    job = services.enqueue_batch_split(batch, actor=instructor)
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    return list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))


@pytest.fixture
def packets(private_root: Any, template: Any, instructor: User) -> list[ExamPacket]:
    return _split(template, instructor)


@pytest.fixture
def student_a(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(
        connection=connection,
        provider_user_id="u-a",
        name="Alice A",
        sis_user_id="00123",
    )
    Enrollment.objects.create(course=course, student=st)
    return st


@pytest.fixture
def student_b(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(
        connection=connection,
        provider_user_id="u-b",
        name="Bob B",
        sis_user_id="00456",
    )
    Enrollment.objects.create(course=course, student=st)
    return st


def _enrollment(student: Student, course: Course) -> Enrollment:
    return Enrollment.objects.get(course=course, student=student)


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _base(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"


def _stub_ocr(monkeypatch: pytest.MonkeyPatch, texts: list[str]) -> None:
    def fake_recognize(pngs: list[bytes]) -> list[dict[str, Any]]:
        assert len(pngs) == len(texts)
        return [{"text": t, "confidence": 0.9, "lines": []} for t in texts]

    monkeypatch.setattr(ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(ocr, "engine_version", lambda: "stub-1.0")


def _run_ocr_item(packet: ExamPacket) -> JobItem:
    job, _ = create_job(kind=services.KIND_OCR_MATCH, actor=None, course=packet.assignment.course)
    item = JobItem.objects.get(job=job, key=str(packet.pk))
    services.ocr_match_packet(item, job)
    item.refresh_from_db()
    return item


# --- verification rollup ----------------------------------------------------


@pytest.mark.django_db
def test_verification_rollup_reopens_for_new_batch(
    client: Client,
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
    assignment: Assignment,
    student_a: Student,
    student_b: Student,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    base = _base(course, assignment)
    packets = _split(template, instructor)
    assert len(packets) == 2

    resp = client.get(f"{base}/exam-verification/")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "total": 2,
        "candidate": 2,
        "confirmed": 0,
        "all_candidates_resolved": False,
        "complete": False,
    }

    # Resolve both packets: each confirmed to a different student.
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    matching.confirm_packet(packet=packets[0], enrollment=enr_a, actor=instructor)
    matching.confirm_packet(packet=packets[1], enrollment=enr_b, actor=instructor)

    body = client.get(f"{base}/exam-verification/").json()
    assert body["complete"] is True
    assert body["all_candidates_resolved"] is True
    assert body["confirmed"] == 2

    # A new batch adds candidates but they are ignored for grading —
    # verification stays complete and the confirmed packets are untouched.
    _split(template, instructor, SCAN_6PAGE_B)
    body = client.get(f"{base}/exam-verification/").json()
    assert body["complete"] is True
    assert body["candidate"] == 2
    assert body["confirmed"] == 2
    assert body["total"] == 4

    kept = ExamPacket.objects.get(pk=packets[0].pk)
    assert kept.status == PacketStatus.CONFIRMED
    assert kept.enrollment_id == enr_a.pk


@pytest.mark.django_db
def test_verification_complete_requires_a_confirmed_packet(
    client: Client,
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
) -> None:
    """PLAN.md: at least one confirmed packet — all-unconfirmed is not complete."""
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    base = _base(course, assignment)

    # Empty assignment: nothing imported yet.
    empty_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-empty",
        name="Exam 2",
        points_possible=Decimal("10"),
    )
    body = client.get(f"{_base(course, empty_assignment)}/exam-verification/").json()
    assert body["total"] == 0
    assert body["all_candidates_resolved"] is True
    assert body["complete"] is False

    # Every packet left unconfirmed: unresolved and not complete.
    body = client.get(f"{base}/exam-verification/").json()
    assert body["candidate"] == 2
    assert body["all_candidates_resolved"] is False
    assert body["confirmed"] == 0
    assert body["complete"] is False


@pytest.mark.django_db
def test_verification_endpoint_allows_ta_and_hides_outsiders(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    ta = User.objects.create_user(email="ta4@example.com", password="pw")
    _member(course, ta, CourseMember.Role.TA)
    outsider = User.objects.create_user(email="out4@example.com", password="pw")
    base = _base(course, assignment)

    client.force_login(instructor)
    assert client.get(f"{base}/exam-verification/").status_code == 200

    client.force_login(ta)
    assert client.get(f"{base}/exam-verification/").status_code == 200

    client.force_login(outsider)
    assert client.get(f"{base}/exam-verification/").status_code == 404


# --- match audit trail ------------------------------------------------------


@pytest.mark.django_db
def test_match_history_records_confirm_override_unconfirm(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    base = _base(course, assignment)
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    packet = packets[0]

    matching.confirm_packet(packet=packet, enrollment=enr_a, actor=instructor)
    # Override to a different student — an audited identity correction.
    matching.confirm_packet(packet=packet, enrollment=enr_b, actor=instructor)
    matching.unconfirm_packet(packet=packet, actor=instructor)

    packet.refresh_from_db()
    actions = [h["action"] for h in packet.match_history]
    assert actions == ["confirm", "confirm", "unconfirm"]
    assert all(h["by"] == instructor.pk for h in packet.match_history)
    assert all(h["at"] for h in packet.match_history)
    # The override entry records the prior confirmed state.
    override = packet.match_history[1]
    assert override["previous"]["status"] == "confirmed"
    assert override["previous"]["enrollment_id"] == enr_a.pk
    assert override["enrollment_id"] == enr_b.pk
    assert packet.match_history[2]["previous"]["enrollment_id"] == enr_b.pk

    # The audit trail is exposed through the packet list API.
    resp = client.get(f"{base}/exam-packets/?status=candidate")
    row = resp.json()["results"][0]
    assert [h["action"] for h in row["match_history"]] == actions


# --- template reprocessing --------------------------------------------------


@pytest.mark.django_db
def test_stale_revision_reads_do_not_drive_suggestion(
    private_root: Any,
    instructor: User,
    template: Any,
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr_item(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"

    # New template revision: the stored reads now predate the current
    # revision, so recomputing must not reuse them as evidence.
    old_revision = template.current_revision
    services.create_revision(
        template=template,
        actor=instructor,
        regions=[NAME_REGION, ID_REGION],
    )
    template.refresh_from_db()
    fresh = ExamPacket.objects.select_related(
        "template__current_revision", "assignment__course"
    ).get(pk=packet.pk)
    suggestion = matching.compute_packet_suggestion(packet=fresh)
    assert suggestion["status"] == "unresolved"
    assert suggestion["template_revision"] == template.current_revision_id
    assert suggestion["stale_reads"] == 2
    assert suggestion["reads"] == 0
    assert any("template revision" in r for r in suggestion["reasons"])
    # The old revision object is untouched (immutable revisions).
    assert old_revision.pk != template.current_revision_id


@pytest.mark.django_db
def test_reprocess_requeues_candidates_but_not_confirmed(
    private_root: Any,
    instructor: User,
    template: Any,
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet_a, packet_b = packets
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr_item(packet_a)
    packet_a.refresh_from_db()
    assert packet_a.suggestion["status"] == "suggested"

    # Confirm packet A, then revise the template.
    matching.confirm_packet(
        packet=packet_a,
        enrollment=_enrollment(student_a, course),
        actor=instructor,
    )
    submission_before = Submission.objects.get().pk
    services.create_revision(
        template=template,
        actor=instructor,
        regions=[NAME_REGION, ID_REGION],
    )

    # The OCR resolver re-pends only candidate packets lacking
    # current-revision reads.
    pending = services._packets_needing_ocr(course)
    assert pending == [packet_b.pk]

    # Re-run OCR on the candidate: fresh revision-scoped evidence.
    _stub_ocr(monkeypatch, ["Bob B", "00456"])
    _run_ocr_item(packet_b)
    packet_b.refresh_from_db()
    assert packet_b.suggestion["status"] == "suggested"
    template.refresh_from_db()
    assert all(
        r.template_revision_id == template.current_revision_id
        for r in packet_b.identity_reads.all()
    )

    # Confirmed packet A is untouched: same match, same submission,
    # and its reads remain as historical evidence of revision 2.
    packet_a.refresh_from_db()
    assert packet_a.status == PacketStatus.CONFIRMED
    assert packet_a.enrollment_id == _enrollment(student_a, course).pk
    assert (
        packet_a.identity_reads.filter(template_revision_id=template.current_revision_id).count()
        == 0
    )
    assert Submission.objects.get().pk == submission_before


@pytest.mark.django_db
def test_suggestion_stale_flag_in_packet_list(
    client: Client,
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    base = _base(course, assignment)

    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr_item(packets[0])

    resp = client.get(f"{base}/exam-packets/")
    rows = {r["id"]: r for r in resp.json()["results"]}
    assert rows[packets[0].pk]["suggestion_stale"] is False
    assert rows[packets[0].pk]["suggestion"]["status"] == "suggested"

    services.create_revision(
        template=template,
        actor=instructor,
        regions=[NAME_REGION, ID_REGION],
    )
    resp = client.get(f"{base}/exam-packets/")
    rows = {r["id"]: r for r in resp.json()["results"]}
    assert rows[packets[0].pk]["suggestion_stale"] is True

    # The match-suggestion detail endpoint exposes the same audit fields.
    detail = client.get(f"{base}/exam-packets/{packets[0].pk}/match-suggestion/").json()
    template.refresh_from_db()
    assert detail["suggestion"]["template_revision"] != template.current_revision_id


@pytest.mark.django_db
def test_identity_reads_replaced_per_revision(
    private_root: Any,
    instructor: User,
    template: Any,
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-running OCR under a new revision replaces reads wholesale."""
    packet = packets[0]
    old_revision_id = template.current_revision_id
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr_item(packet)
    assert packet.identity_reads.count() == 2

    services.create_revision(
        template=template,
        actor=instructor,
        regions=[NAME_REGION, ID_REGION],
    )
    template.refresh_from_db()
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr_item(packet)
    packet.refresh_from_db()
    reads = list(packet.identity_reads.all())
    assert len(reads) == 2
    assert all(r.template_revision_id == template.current_revision_id for r in reads)
    assert all(r.template_revision_id != old_revision_id for r in reads)
    assert packet.suggestion["template_revision"] == template.current_revision_id


@pytest.mark.django_db
def test_manual_identity_read_fixture_rejected_by_revision_filter(
    private_root: Any,
    instructor: User,
    template: Any,
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
) -> None:
    """Reads written under a superseded revision never match the roster."""
    packet = packets[0]
    IdentityRead.objects.create(
        packet=packet,
        ordinal=0,
        kind="id",
        page=0,
        template_revision=template.current_revision,
        raw_text="00123",
        normalized_text="00123",
        confidence=0.99,
        engine="stub",
        engine_version="0",
    )
    services.create_revision(
        template=template,
        actor=instructor,
        regions=[NAME_REGION, ID_REGION],
    )
    template.refresh_from_db()
    fresh = ExamPacket.objects.select_related(
        "template__current_revision", "assignment__course"
    ).get(pk=packet.pk)
    suggestion = matching.compute_packet_suggestion(packet=fresh)
    # Exact-ID evidence existed but is stale → unresolved, not suggested.
    assert suggestion["status"] == "unresolved"
    assert suggestion["enrollment_id"] is None
    assert suggestion["stale_reads"] == 1
    assert _enrollment(student_a, course).pk not in [suggestion["enrollment_id"]]


@pytest.mark.django_db
def test_native_student_matched_by_claimed_student_id(
    private_root: Any,
    template: Any,
    packets: list[ExamPacket],
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0110: a disconnected-course native student's claimed student
    ID (stored as ``sis_user_id``) produces an ID-basis suggestion."""
    native = Student.objects.create(
        connection=None,
        provider_user_id="native-1",
        name="Native Student",
        login_id="native.student@example.com",
        sis_user_id="N00999",
    )
    native_enrollment = Enrollment.objects.create(course=course, student=native)

    packet = packets[0]
    _stub_ocr(monkeypatch, ["Native Student", "N00999"])
    _run_ocr_item(packet)
    packet.refresh_from_db()

    suggestion = packet.suggestion
    assert suggestion["status"] == "suggested"
    assert suggestion["basis"] == "id"
    assert suggestion["enrollment_id"] == native_enrollment.pk
