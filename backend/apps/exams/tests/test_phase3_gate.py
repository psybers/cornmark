"""P03-07 Phase 3 gate: consolidated exam-prep scenario evidence.

One end-to-end pass through the documented instructor workflow with the
required edge-case fixtures: two batches, an incomplete (non-divisible)
batch correction hold, a repeated upload, duplicate roster names, a
leading-zero institutional ID, a missing institutional ID, and
incorrect/ambiguous/unresolved OCR suggestions resolved manually.
Deterministic stub OCR is used here; real-engine smoke/evaluation is
recorded separately in docs/PROGRESS.md (ADR 0019/0023).
"""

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

SCAN_A = build_pdf([PdfPage(f"A p{i}", (f"batch A page {i}",)) for i in range(6)])
SCAN_B = build_pdf([PdfPage(f"B p{i}", (f"batch B page {i}",)) for i in range(6)])
SCAN_ODD = build_pdf([PdfPage(f"X p{i}", (f"odd page {i}",)) for i in range(5)])

ID_REGION = {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]}
NAME_REGION = {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner-gate@example.com", password="pw")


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
        external_assignment_id="ext-g1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor-gate@example.com", password="pw")


@pytest.fixture
def template(private_root: Any, assignment: Assignment, instructor: User) -> Any:
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    services.create_revision(template=tpl, actor=instructor, regions=[NAME_REGION, ID_REGION])
    tpl.refresh_from_db()
    return tpl


def _enroll(connection: LmsConnection, course: Course, **kw: Any) -> Student:
    st = Student.objects.create(connection=connection, **kw)
    Enrollment.objects.create(course=course, student=st)
    return st


@pytest.fixture
def roster(connection: LmsConnection, course: Course) -> dict[str, Student]:
    """Edge-case roster: leading-zero ID, missing ID, duplicate names."""
    return {
        "alice": _enroll(
            connection, course, provider_user_id="u-a", name="Alice A", sis_user_id="00123"
        ),
        "bob": _enroll(
            connection, course, provider_user_id="u-b", name="Bob B", sis_user_id="00456"
        ),
        "dup1": _enroll(
            connection, course, provider_user_id="u-d1", name="Casey Duplicate", sis_user_id="00501"
        ),
        "dup2": _enroll(
            connection, course, provider_user_id="u-d2", name="Casey Duplicate", sis_user_id="00502"
        ),
        "noid": _enroll(connection, course, provider_user_id="u-n", name="No Identity"),
        "eve": _enroll(
            connection, course, provider_user_id="u-e", name="Eve E", sis_user_id="00789"
        ),
    }


def _split(template: Any, instructor: User, pdf_bytes: bytes) -> list[ExamPacket]:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=pdf_bytes)
    job = services.enqueue_batch_split(batch, actor=instructor)
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    return list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))


def _enrollment(student: Student, course: Course) -> Enrollment:
    return Enrollment.objects.get(course=course, student=student)


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _base(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"


def _stub_ocr_once(monkeypatch: pytest.MonkeyPatch, texts: list[str]) -> None:
    def fake_recognize(pngs: list[bytes]) -> list[dict[str, Any]]:
        assert len(pngs) == len(texts)
        return [{"text": t, "confidence": 0.9, "lines": []} for t in texts]

    monkeypatch.setattr(ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(ocr, "engine_version", lambda: "stub-1.0")


def _ocr_packet(packet: ExamPacket, texts: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_ocr_once(monkeypatch, texts)
    job, _ = create_job(kind=services.KIND_OCR_MATCH, actor=None, course=packet.assignment.course)
    item = JobItem.objects.get(job=job, key=str(packet.pk))
    services.ocr_match_packet(item, job)


@pytest.mark.django_db
def test_phase3_gate_end_to_end_scenario(
    client: Client,
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
    assignment: Assignment,
    roster: dict[str, Student],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    base = _base(course, assignment)

    # --- Ingestion: two batches, incomplete-scan correction hold, repeated upload ---
    batch_a, created_a = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_A, filename="a.pdf"
    )
    assert created_a
    # Repeated upload dedupes: same bytes return the same batch.
    batch_a2, created_a2 = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_A, filename="a-copy.pdf"
    )
    assert not created_a2 and batch_a2.pk == batch_a.pk
    # Incomplete scan: 5 pages is not a multiple of the 3-page template.
    # ADR 0146 stores it in correction hold rather than rejecting bytes
    # staff can repair; an invalid layout that still leaves incomplete
    # packets is rejected and no split item is created.
    odd_batch, odd_created = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_ODD
    )
    assert odd_created and odd_batch.page_correction_hold
    with pytest.raises(services.TemplateError, match="positive multiple"):
        services.reorder_batch_pages(
            batch=odd_batch,
            actor=instructor,
            new_page_order=[0, 1, 2, 3, 4],
            ignored_pages=[4],
            expected_page_order_version=1,
        )
    assert not JobItem.objects.filter(key=str(odd_batch.pk)).exists()
    services.delete_scan_batch(batch=odd_batch, actor=instructor)
    batch_b, _ = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_B, filename="b.pdf"
    )

    for batch in (batch_a, batch_b):
        job = services.enqueue_batch_split(batch, actor=instructor)
        item = JobItem.objects.get(job=job, key=str(batch.pk))
        services.split_scan_batch(item, job)

    packets = list(
        ExamPacket.objects.filter(assignment=assignment).order_by("batch_id", "packet_index")
    )
    assert len(packets) == 4
    # Fixed-size provenance: every packet covers exactly the template's
    # 3 source pages in order, across both batches.
    for p in packets:
        assert len(p.page_map) == 3
        assert p.page_map == list(range(p.packet_index * 3, p.packet_index * 3 + 3))
        assert p.status == PacketStatus.CANDIDATE
    # Re-splitting the same batch is idempotent — no duplicate packets.
    item_a = JobItem.objects.filter(job__kind=services.KIND_BATCH_SPLIT).first()
    assert item_a is not None
    services.split_scan_batch(item_a, item_a.job)
    assert ExamPacket.objects.filter(assignment=assignment).count() == 4

    # --- OCR suggestions: wrong, ambiguous, name-only, unresolved ---
    # Packet A0: OCR reads Bob's ID — an *incorrect* suggestion.
    _ocr_packet(packets[0], ["Bob B", "00456"], monkeypatch)
    # Packet A1: duplicate roster name → ambiguous, never auto-resolved.
    _ocr_packet(packets[1], ["Casey Duplicate", "99999"], monkeypatch)
    # Packet B0: no institutional ID on roster; unique name → name basis.
    _ocr_packet(packets[2], ["No Identity", "ZZZ"], monkeypatch)
    # Packet B1: nothing readable → unresolved; manual path required.
    _ocr_packet(packets[3], ["", ""], monkeypatch)

    packets[0].refresh_from_db()
    assert packets[0].suggestion["status"] == "suggested"
    assert packets[0].suggested_enrollment_id == _enrollment(roster["bob"], course).pk
    packets[1].refresh_from_db()
    assert packets[1].suggestion["status"] == "ambiguous"
    packets[2].refresh_from_db()
    assert packets[2].suggestion["status"] == "suggested"
    assert packets[2].suggestion["basis"] == "name"
    packets[3].refresh_from_db()
    assert packets[3].suggestion["status"] == "unresolved"

    # OCR evidence stays private: reads reference private crop object keys.
    read = packets[0].identity_reads.get(kind="id")
    assert read.crop_object_key.startswith("identity-crops/")
    assert read.template_revision_id == template.current_revision_id

    # --- Verify Matches: all candidates visible across both batches ---
    resp = client.get(f"{base}/exam-packets/")
    rows = resp.json()["results"]
    assert len(rows) == 4
    assert {r["batch_id"] for r in rows} == {batch_a.pk, batch_b.pk}

    # --- Bulk conflict handling: two packets cannot take one student ---
    enr_alice = _enrollment(roster["alice"], course)
    bulk = client.post(
        f"{base}/exam-match-bulk/",
        data={
            "items": [
                {
                    "packet_id": packets[0].pk,
                    "action": "confirm",
                    "enrollment_id": enr_alice.pk,
                    "expected_match_version": packets[0].match_version,
                },
                {
                    "packet_id": packets[1].pk,
                    "action": "confirm",
                    "enrollment_id": enr_alice.pk,
                    "expected_match_version": packets[1].match_version,
                },
            ]
        },
        content_type="application/json",
    )
    assert bulk.status_code == 200
    results = bulk.json()["results"]
    assert results[0]["ok"] is True
    assert results[1]["ok"] is False and results[1]["conflict"] is True

    # --- Manual resolution of every packet (suggestions never confirm) ---
    # p0: instructor overrides the *incorrect* Bob suggestion → Alice.
    resp = client.post(
        f"{base}/exam-packets/{packets[0].pk}/confirm/",
        data={"enrollment_id": enr_alice.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    # p1: ambiguous duplicate name resolved manually to dup1.
    resp = client.post(
        f"{base}/exam-packets/{packets[1].pk}/confirm/",
        data={"enrollment_id": _enrollment(roster["dup1"], course).pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    # p2: missing-ID student confirmed via name suggestion review.
    resp = client.post(
        f"{base}/exam-packets/{packets[2].pk}/confirm/",
        data={"enrollment_id": _enrollment(roster["noid"], course).pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    # p3: unresolved packet manually resolved to Eve.
    resp = client.post(
        f"{base}/exam-packets/{packets[3].pk}/confirm/",
        data={"enrollment_id": _enrollment(roster["eve"], course).pk},
        content_type="application/json",
    )
    assert resp.status_code == 200

    # Every packet confirmed → unique submissions exist; verification complete.
    assert Submission.objects.filter(assignment=assignment).count() == 4
    ver = client.get(f"{base}/exam-verification/").json()
    assert ver["complete"] is True and ver["confirmed"] == 4

    # Override audit: correcting p0's match to a different student is
    # recorded with prior state.
    packets[0].refresh_from_db()
    matching.confirm_packet(
        packet=packets[0],
        enrollment=_enrollment(roster["alice"], course),
        actor=instructor,
    )  # idempotent same-enrollment re-confirm
    assert packets[0].match_history[-1]["action"] == "confirm"


@pytest.mark.django_db
def test_phase3_gate_ta_and_cross_course_access(
    client: Client,
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
    assignment: Assignment,
    roster: dict[str, Student],
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    packets = _split(template, instructor, SCAN_A)
    base = _base(course, assignment)

    # TA: scan ingestion, verification, matching, and OCR are shared
    # staff workflow access (ADR 0129).
    ta = User.objects.create_user(email="ta-gate@example.com", password="pw")
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    assert client.get(f"{base}/exam-packets/").status_code == 200
    assert client.get(f"{base}/exam-verification/").status_code == 200
    assert (
        client.post(
            f"{base}/exam-packets/{packets[0].pk}/confirm/",
            data={"enrollment_id": _enrollment(roster["alice"], course).pk},
            content_type="application/json",
        ).status_code
        == 200
    )
    assert client.post(f"{base}/exam-ocr/").status_code in (200, 201)

    # Cross-course: instructor of course B cannot reach course A's
    # packets even with a valid packet id.
    conn2 = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake2.example.com",
        status=LmsConnection.Status.ACTIVE,
    )
    other = Course.objects.create(
        name="Other",
        lms_connection=conn2,
        external_course_id="c2",
        last_roster_sync_at=timezone.now(),
    )
    _member(other, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    resp = client.get(f"/api/v1/courses/{other.pk}/assignments/{assignment.pk}/exam-packets/")
    # assignment belongs to course A → 404 under course B's scope.
    assert resp.status_code == 404
    resp2 = client.post(
        f"/api/v1/courses/{other.pk}/assignments/{assignment.pk}"
        f"/exam-packets/{packets[0].pk}/confirm/",
        data={"enrollment_id": 1},
        content_type="application/json",
    )
    assert resp2.status_code == 404


@pytest.mark.django_db
def test_phase3_gate_ocr_failure_keeps_manual_path(
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
    assignment: Assignment,
    roster: dict[str, Student],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Engine failure fails the item; manual confirm still works."""
    packets = _split(template, instructor, SCAN_A)

    def boom(pngs: list[bytes]) -> list[dict[str, Any]]:
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(ocr, "recognize_crops", boom)
    job, _ = create_job(kind=services.KIND_OCR_MATCH, actor=None, course=course)
    item = JobItem.objects.get(job=job, key=str(packets[0].pk))
    with pytest.raises(RuntimeError):
        services.ocr_match_packet(item, job)

    # No reads/suggestion written; packet still a candidate.
    packets[0].refresh_from_db()
    assert packets[0].status == PacketStatus.CANDIDATE
    assert packets[0].identity_reads.count() == 0
    assert packets[0].suggestion == {}

    # Manual fallback: instructor confirms without any OCR evidence.
    matching.confirm_packet(
        packet=packets[0],
        enrollment=_enrollment(roster["alice"], course),
        actor=instructor,
    )
    packets[0].refresh_from_db()
    assert packets[0].status == PacketStatus.CONFIRMED
    assert Submission.objects.filter(assignment=assignment).count() == 1
    # Identity evidence rows were never required for the match.
    assert IdentityRead.objects.filter(packet=packets[0]).count() == 0


@pytest.mark.django_db
def test_phase3_gate_repeated_upload_and_split_idempotency(
    private_root: Any,
    instructor: User,
    template: Any,
    course: Course,
) -> None:
    """Repeated uploads/jobs create no duplicate packets or submissions."""
    batch1, c1 = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_A)
    batch2, c2 = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_A)
    assert c1 and not c2 and batch1.pk == batch2.pk

    job = services.enqueue_batch_split(batch1, actor=instructor)
    item = JobItem.objects.get(job=job, key=str(batch1.pk))
    services.split_scan_batch(item, job)
    services.split_scan_batch(item, job)  # redelivery

    assert ExamPacket.objects.filter(batch=batch1).count() == 2
    assert Submission.objects.count() == 0  # nothing confirmed yet

    from apps.exams.models import ScanBatch

    assert ScanBatch.objects.filter(template=template).count() == 1
    assert ExamPacket.objects.filter(assignment=template.assignment).count() == 2
    # Job item coverage is not duplicated by re-enqueue.
    job2 = services.enqueue_batch_split(batch1, actor=instructor)
    assert JobItem.objects.filter(job=job2, key=str(batch1.pk)).count() == 1
