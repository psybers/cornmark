"""P03-05 queued local OCR and explainable roster suggestions."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.exams import ocr, services
from apps.exams.models import ExamPacket, IdentityRead, PacketStatus
from apps.jobs.models import Job, JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf

SCAN_6PAGE = build_pdf([PdfPage(f"Scan p{i}", (f"packet page {i}",)) for i in range(6)])

ID_REGION: dict[str, Any] = {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]}
NAME_REGION: dict[str, Any] = {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner3@example.com", password="pw")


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
    return User.objects.create_user(email="instructor3@example.com", password="pw")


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


@pytest.fixture
def packets(private_root: Any, template: Any, instructor: User) -> list[ExamPacket]:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT, actor=None, course=template.assignment.course
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    return list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))


@pytest.fixture
def student_a(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(
        connection=connection,
        provider_user_id="u-a",
        name="Alice A",
        sis_user_id="00123",
        login_id="alice.a@example.com",
    )
    Enrollment.objects.create(course=course, student=st, section="Section A")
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


def _stub_ocr(
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    noise_texts: list[str] | None = None,
) -> None:
    """Stub the engine boundary: one result per crop PNG, in order.

    ``tag="template-noise"`` calls probe the blank template's printed
    text — they return ``noise_texts`` (one entry per probe crop) or
    empty reads when ``None``. Packet reads (``tag="identity"``)
    return ``texts``.
    """

    def fake_recognize(pngs: list[bytes], *, tag: str = "identity") -> list[dict[str, Any]]:
        if tag == "template-noise":
            probe = noise_texts if noise_texts is not None else [""] * len(pngs)
            assert len(pngs) == len(probe)
            return [{"text": t, "confidence": 0.9, "lines": []} for t in probe]
        assert len(pngs) == len(texts)
        return [{"text": t, "confidence": 0.9, "lines": []} for t in texts]

    monkeypatch.setattr(ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(ocr, "engine_version", lambda: "stub-1.0")


def _run_ocr(packet: ExamPacket) -> JobItem:
    job, _ = create_job(kind=services.KIND_OCR_MATCH, actor=None, course=packet.assignment.course)
    item = JobItem.objects.get(job=job, key=str(packet.pk))
    services.ocr_match_packet(item, job)
    item.refresh_from_db()
    return item


def _enrollment(student: Student, course: Course) -> Enrollment:
    return Enrollment.objects.get(course=course, student=student)


# --- suggestion rules ------------------------------------------------------


@pytest.mark.django_db
def test_unique_id_match_suggests_with_leading_zeros(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)

    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "id"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk
    # Leading zeros survived normalization end-to-end.
    id_read = packet.identity_reads.get(kind="id")
    assert id_read.normalized_text == "00123"
    assert id_read.raw_text == "00123"
    assert id_read.crop_object_key.endswith(".png")
    assert id_read.engine == ocr.ENGINE_NAME
    assert id_read.engine_version == "stub-1.0"
    assert id_read.template_revision_id == packet.template.current_revision_id


@pytest.mark.django_db
def test_login_id_alone_is_exact_id_evidence(
    packets: list[ExamPacket],
    student_a: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``login_id`` is ID evidence even with no ``sis_user_id``."""
    student_a.sis_user_id = None
    student_a.login_id = "00987"
    student_a.save(update_fields=["sis_user_id", "login_id"])
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00987"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "id"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk


@pytest.mark.django_db
def test_id_does_not_match_without_leading_zeros(
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``123`` must not match SIS ID ``00123`` — zeros are significant."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "123"])
    _run_ocr(packet)
    packet.refresh_from_db()
    # Falls back to the unique name match instead.
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "name"


@pytest.mark.django_db
def test_duplicate_id_is_ambiguous(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Student.objects.create(
        connection=connection, provider_user_id="u-c", name="Cat C", sis_user_id="00123"
    )
    Enrollment.objects.create(course=course, student=Student.objects.get(provider_user_id="u-c"))
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "ambiguous"
    assert packet.suggested_enrollment_id is None


@pytest.mark.django_db
def test_name_only_unique_match_is_weak_suggestion(
    packets: list[ExamPacket], student_b: Student, monkeypatch: pytest.MonkeyPatch
) -> None:
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Bob B", "99999"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "name"
    assert "no institutional-id evidence" in packet.suggestion["reasons"][0].lower()


@pytest.mark.django_db
def test_conflicting_name_and_id_evidence_is_ambiguous(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ID says Alice, name says Bob → unresolved, never auto-picked."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Bob B", "00123"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "ambiguous"
    assert packet.suggested_enrollment_id is None


@pytest.mark.django_db
def test_unknown_student_is_unresolved(
    packets: list[ExamPacket], student_a: Student, monkeypatch: pytest.MonkeyPatch
) -> None:
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Zed Z", "77777"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "unresolved"
    assert packet.suggested_enrollment_id is None


@pytest.mark.django_db
def test_low_confidence_reads_are_not_evidence(
    packets: list[ExamPacket], student_a: Student, monkeypatch: pytest.MonkeyPatch
) -> None:
    packet = packets[0]

    def fake_recognize(pngs: list[bytes], *, tag: str = "identity") -> list[dict[str, Any]]:
        if tag == "template-noise":
            return [{"text": "", "confidence": 0.9, "lines": []} for _ in pngs]
        return [
            {"text": "Alice A", "confidence": 0.2, "lines": []},
            {"text": "00123", "confidence": 0.2, "lines": []},
        ]

    monkeypatch.setattr(ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(ocr, "engine_version", lambda: "stub-1.0")
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "unresolved"
    assert packet.suggestion["low_confidence_reads"] == 2
    # Reads are still recorded for the instructor.
    assert packet.identity_reads.count() == 2


@pytest.mark.django_db
def test_rerun_replaces_reads_idempotently(
    packets: list[ExamPacket], student_a: Student, monkeypatch: pytest.MonkeyPatch
) -> None:
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)
    _stub_ocr(monkeypatch, ["Alice A", "00456"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.identity_reads.count() == 2
    assert packet.identity_reads.get(kind="id").normalized_text == "00456"


@pytest.mark.django_db
def test_confirmed_packet_is_skipped(
    packets: list[ExamPacket],
    student_b: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_b, course)
    packet.status = PacketStatus.CONFIRMED
    packet.enrollment = enrollment
    packet.save(update_fields=["status", "enrollment"])
    called = False

    def fake_recognize(pngs: list[bytes], *, tag: str = "identity") -> list[dict[str, Any]]:
        nonlocal called
        called = True
        return [{"text": "x", "confidence": 0.9, "lines": []} for _ in pngs]

    monkeypatch.setattr(ocr, "recognize_crops", fake_recognize)
    # The confirmed packet is not in the resolver's pending set, so
    # build its item directly — the handler must skip it anyway.
    job = Job.objects.create(
        kind=services.KIND_OCR_MATCH,
        course=course,
        dedup_key=f"ocr-test-{packet.pk}",
    )
    item = JobItem.objects.create(job=job, key=str(packet.pk))
    services.ocr_match_packet(item, job)
    packet.refresh_from_db()
    assert not called
    assert packet.identity_reads.count() == 0
    assert packet.suggestion == {}


@pytest.mark.django_db
def test_ocr_failure_preserves_manual_path(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = packets[0]

    def boom(pngs: list[bytes], *, tag: str = "identity") -> list[dict[str, Any]]:
        raise ocr.OcrError("engine exploded")

    monkeypatch.setattr(ocr, "recognize_crops", boom)
    job, _ = create_job(kind=services.KIND_OCR_MATCH, actor=None, course=packet.assignment.course)
    item = JobItem.objects.get(job=job, key=str(packet.pk))
    with pytest.raises(ocr.OcrError):
        services.ocr_match_packet(item, job)
    # The worker marks the item FAILED; the direct call leaves it pending
    # and writes nothing — prior state and the manual path are intact.
    assert item.status == JobItem.Status.PENDING
    packet.refresh_from_db()
    assert packet.identity_reads.count() == 0
    assert packet.suggestion == {}
    # Manual confirm still works.
    from apps.exams import matching

    matching.confirm_packet(
        packet=packet,
        enrollment=_enrollment(student_a, course),
        actor=None,
    )
    packet.refresh_from_db()
    assert packet.status == PacketStatus.CONFIRMED


@pytest.mark.django_db
def test_enqueue_scopes_items_to_pending_candidates(
    packets: list[ExamPacket], monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    assignment = packets[0].assignment
    # The split auto-enqueues OCR; enqueue_ocr dedups onto the active
    # job covering both pending candidates.
    job = Job.objects.get(kind=services.KIND_OCR_MATCH)
    assert job.total_items == len(packets)
    job2, created2 = services.enqueue_ocr(assignment, actor=None)
    assert not created2
    assert job2.pk == job.pk

    # Once the job is terminal, a packet that still needs OCR gets a
    # fresh job scoped to just the pending packets.
    _run_ocr(packets[0])
    Job.objects.filter(pk=job.pk).update(status=Job.Status.SUCCEEDED)
    job3, created3 = services.enqueue_ocr(assignment, actor=None)
    assert created3
    assert job3.total_items == 1
    keys = set(JobItem.objects.filter(job=job3).values_list("key", flat=True))
    assert keys == {str(packets[1].pk)}


@pytest.mark.django_db
def test_packets_with_only_error_reads_are_requeued(
    packets: list[ExamPacket], monkeypatch: pytest.MonkeyPatch
) -> None:
    """All-error reads leave a packet pending so a re-run retries it."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)
    IdentityRead.objects.filter(packet=packet).update(error="ImportError")
    assignment = packet.assignment
    assert packet.pk in services._packets_needing_ocr(assignment.course, assignment=assignment)
    # One clean read on the current revision is enough evidence to skip.
    IdentityRead.objects.filter(packet=packet, kind="name").update(error="")
    assert packet.pk not in services._packets_needing_ocr(assignment.course, assignment=assignment)


@pytest.mark.django_db
def test_reads_from_a_different_engine_are_stale(
    packets: list[ExamPacket], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An engine upgrade re-pends candidates holding old-engine reads."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)
    assignment = packet.assignment
    assert packet.pk not in services._packets_needing_ocr(assignment.course, assignment=assignment)
    IdentityRead.objects.filter(packet=packet).update(engine="rapidocr_onnxruntime")
    assert packet.pk in services._packets_needing_ocr(assignment.course, assignment=assignment)


@pytest.mark.django_db
def test_ocr_kind_routes_to_heavy_queue() -> None:
    from apps.jobs.registry import queue_for_kind

    assert queue_for_kind(services.KIND_OCR_MATCH) == "heavy"
    assert queue_for_kind(services.KIND_BATCH_SPLIT) == "sync"
    # Ink warming rasterizes every packet page — same heavy queue.
    assert queue_for_kind(services.KIND_INK_WARM) == "heavy"


# --- API -------------------------------------------------------------------


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_api_run_ocr_and_suggestion_endpoint(
    private_root: Any,
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    assignment: Assignment,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    client = _client(instructor)
    base = f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"

    resp = client.post(f"{base}/exam-ocr/")
    # Split already auto-enqueued OCR, so the endpoint dedups (200);
    # 201 only when no active job covers the course.
    assert resp.status_code in (200, 201), resp.content
    assert resp.json()["kind"] == services.KIND_OCR_MATCH

    # Run the job items for real (stub engine).
    job = Job.objects.get(pk=resp.json()["id"])
    for item in JobItem.objects.filter(job=job):
        services.ocr_match_packet(item, job)

    packet = packets[0]
    resp = client.get(f"{base}/exam-packets/?suggestion=suggested")
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert any(r["id"] == packet.pk for r in results)
    row = next(r for r in results if r["id"] == packet.pk)
    assert row["suggested_student_name"] == "Alice A"
    assert row["suggested_login_id"] == "alice.a@example.com"
    assert row["suggested_sis_user_id"] == "00123"
    assert row["suggested_provider_user_id"] == "u-a"
    assert row["suggested_section"] == "Section A"
    assert row["suggested_manually_added"] is False
    assert row["suggested_enrollment_state"] == "active"
    assert row["suggestion"]["status"] == "suggested"

    resp = client.get(f"{base}/exam-packets/{packet.pk}/match-suggestion/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["suggestion"]["status"] == "suggested"
    assert len(body["reads"]) == 2
    kinds = {r["kind"] for r in body["reads"]}
    assert kinds == {"name", "id"}


@pytest.mark.django_db
def test_api_ta_can_run_ocr(
    private_root: Any,
    packets: list[ExamPacket],
    course: Course,
    assignment: Assignment,
    instructor: User,
) -> None:
    ta = User.objects.create_user(email="ta3@example.com", password="pw")
    _member(course, ta, CourseMember.Role.TA)
    resp = _client(ta).post(f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/exam-ocr/")
    assert resp.status_code in (200, 201), resp.content
    assert resp.json()["kind"] == services.KIND_OCR_MATCH


@pytest.mark.django_db
def test_api_suggestion_denies_other_course(
    private_root: Any,
    packets: list[ExamPacket],
    course: Course,
    assignment: Assignment,
    instructor: User,
) -> None:
    other = User.objects.create_user(email="other3@example.com", password="pw")
    _member(course, other, CourseMember.Role.INSTRUCTOR)
    resp = _client(other).get(
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-packets/{packets[0].pk}/match-suggestion/"
    )
    # `other` IS an instructor of this course → allowed; use a non-member instead.
    assert resp.status_code == 200
    outsider = User.objects.create_user(email="outsider3@example.com", password="pw")
    resp = _client(outsider).get(
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-packets/{packets[0].pk}/match-suggestion/"
    )
    assert resp.status_code == 404


# --- real engine smoke -----------------------------------------------------


@pytest.mark.django_db
def test_real_rapidocr_recognizes_printed_text() -> None:
    """Smoke test against the real local engine (ADR 0019 evidence).

    Deterministic unit tests stub the engine; this one proves the
    sandboxed RapidOCR path actually returns text for a clean printed
    crop. Not a handwriting-accuracy claim.
    """
    import io

    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (500, 100), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=40)
    draw.text((10, 20), "ID 0012345", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    results = ocr.recognize_crops([buf.getvalue()])
    assert len(results) == 1
    text = results[0]["text"]
    assert "0012345" in ocr.normalize_id(text)
    assert results[0]["confidence"] is not None


def test_real_rapidocr_line_mode_recognizes_single_line() -> None:
    """``mode="line"`` skips detection: the whole crop is one text line.

    Used for short-answer grouping crops where the detector fails on
    tiny sparse handwriting (Phase 11 benchmark).
    """
    import io

    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (500, 100), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=40)
    draw.text((10, 20), "1/2", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    results = ocr.recognize_crops([buf.getvalue()], mode="line")
    assert len(results) == 1
    assert "1/2" in results[0]["text"]


def test_recognize_crops_rejects_unknown_mode() -> None:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (10, 10), "white").save(buf, format="PNG")
    with pytest.raises(ocr.OcrError):
        ocr.recognize_crops([buf.getvalue()], mode="bogus")


@pytest.mark.django_db
def test_approximate_id_and_name_typo_suggests(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One-digit ID misread + name typo → approximate suggestion."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alicia A", "00128"])  # Alice A is 00123
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "approximate"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk
    assert "approximate" in packet.suggestion["reasons"][0].lower()


@pytest.mark.django_db
def test_approximate_requires_clear_margin(
    packets: list[ExamPacket],
    student_a: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two roster students similarly close → stays unresolved."""
    Student.objects.create(
        connection=connection,
        provider_user_id="u-a2",
        name="Alice B",
        sis_user_id="00124",
    )
    Enrollment.objects.create(course=course, student=Student.objects.get(provider_user_id="u-a2"))
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alicia A", "00129"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "unresolved"
    assert packet.suggested_enrollment_id is None


@pytest.mark.django_db
def test_approximate_name_only_when_id_unreadable(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No usable ID digits → name similarity alone can suggest."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alica A", ""])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "approximate"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk


@pytest.mark.django_db
def test_approximate_never_overrides_exact_ambiguous(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exact duplicate-ID ambiguity is not fuzzy-resolved."""
    Student.objects.create(
        connection=connection,
        provider_user_id="u-c",
        name="Alice A Clone",
        sis_user_id="00123",
    )
    Enrollment.objects.create(course=course, student=Student.objects.get(provider_user_id="u-c"))
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alicia A", "00123"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "ambiguous"
    assert packet.suggested_enrollment_id is None


@pytest.mark.django_db
def test_duplicate_names_do_not_block_unique_id_suggestion(
    packets: list[ExamPacket],
    student_a: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same-name roster duplicates are non-discriminating, not conflicting.

    Two students named "Alice A" — the name read matches both, but the
    exact ID identifies one. The duplicate name must not turn a unique
    ID match ambiguous (real corpus case: two "Alex Doe"s).
    """
    twin = Student.objects.create(
        connection=connection,
        provider_user_id="u-a-twin",
        name="Alice A",
        sis_user_id="00777",
    )
    Enrollment.objects.create(course=course, student=twin)
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "id"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk
    assert any("share this name" in r for r in packet.suggestion["reasons"])


@pytest.mark.django_db
def test_duplicate_names_without_id_stay_ambiguous(
    packets: list[ExamPacket],
    student_a: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Name-only evidence still cannot pick between same-name students."""
    twin = Student.objects.create(
        connection=connection,
        provider_user_id="u-a-twin2",
        name="Alice A",
        sis_user_id="00778",
    )
    Enrollment.objects.create(course=course, student=twin)
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "99999"])
    _run_ocr(packet)
    packet.refresh_from_db()
    # "99999" matches no roster ID; name alone is ambiguous between the twins.
    assert packet.suggestion["status"] == "ambiguous"
    assert packet.suggested_enrollment_id is None


@pytest.mark.django_db
def test_duplicate_names_can_be_broken_by_approximate_id(
    packets: list[ExamPacket],
    student_a: Student,
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same-name duplicates fall through to approximate scoring: a strong
    (non-exact) ID read still discriminates between them."""
    twin = Student.objects.create(
        connection=connection,
        provider_user_id="u-a-twin3",
        name="Alice A",
        sis_user_id="00777",
    )
    Enrollment.objects.create(course=course, student=twin)
    packet = packets[0]
    # "00128" is one digit off student_a's "00123"; far from the twin.
    _stub_ocr(monkeypatch, ["Alice A", "00128"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggestion["basis"] == "approximate"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk
    assert any("discriminated" in r for r in packet.suggestion["reasons"])


@pytest.mark.django_db
def test_template_print_noise_is_subtracted_from_reads(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Printed form text probed from the blank template is removed from
    packet reads before they are stored (real case: "Version C" bleed)."""
    packet = packets[0]
    _stub_ocr(
        monkeypatch,
        ["Version C\nAlice A", "00123"],
        # The probe is one padded union crop per page (page 0 here).
        noise_texts=["Version C\nPrinted Name\nNUID"],
    )
    _run_ocr(packet)
    packet.refresh_from_db()
    name_read = packet.identity_reads.get(kind="name")
    assert name_read.raw_text == "Alice A"
    assert packet.identity_reads.get(kind="id").raw_text == "00123"
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggested_enrollment_id == _enrollment(student_a, course).pk


@pytest.mark.django_db
def test_print_noise_probe_failure_still_runs_ocr(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed template probe degrades to unfiltered reads — it must
    never fail the OCR item itself."""
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])

    def boom(*, revision: Any) -> frozenset[str]:
        raise RuntimeError("template pdf unreadable")

    monkeypatch.setattr(services, "_probe_template_noise", boom)
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.identity_reads.get(kind="name").raw_text == "Alice A"
    assert packet.suggestion["status"] == "suggested"


def test_strip_print_noise_word_rules() -> None:
    noise = frozenset({"version", "c", "id", "name"})
    # Exact matches drop at any length; fuzzy only for len >= 4.
    assert services._strip_print_noise("Version C\nAlice A", noise) == "Alice A"
    assert services._strip_print_noise("Versiom Alice", noise) == "Alice"
    assert services._strip_print_noise("Al C", noise) == "Al"
    # Short words never fuzzy-match: "Ned" vs noise "name" stays.
    assert services._strip_print_noise("Ned", noise) == "Ned"
    # Punctuation-only and empty input pass through.
    assert services._strip_print_noise("---", noise) == "---"
    assert services._strip_print_noise("", noise) == ""
    assert services._strip_print_noise("Version C", frozenset()) == "Version C"


@pytest.mark.django_db
def test_approximate_id_match_uses_raw_text_for_confusables(
    packets: list[ExamPacket],
    connection: LmsConnection,
    course: Course,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """G→6 vs g→9 needs case: normalized_text is already case-folded,
    so approximate ID scoring must read raw_text or every G arrives
    as g and maps to 9."""
    target = Student.objects.create(
        connection=connection,
        provider_user_id="u-g6",
        name="Grace Six",
        sis_user_id="06653594",
    )
    decoy = Student.objects.create(
        connection=connection,
        provider_user_id="u-g9",
        name="Gail Nine",
        sis_user_id="09953594",
    )
    for st in (target, decoy):
        Enrollment.objects.create(course=course, student=st)
    packet = packets[0]
    # Empty name read isolates the ID evidence; "0GG53594" is how the
    # engine read 06653594 on a real scan.
    _stub_ocr(monkeypatch, ["", "0GG53594"])
    _run_ocr(packet)
    packet.refresh_from_db()
    assert packet.suggestion["status"] == "suggested"
    assert packet.suggested_enrollment_id == _enrollment(target, course).pk


# --- similarity helpers (pure, no DB) ------------------------------------


def test_id_similarity_maps_confusable_letters() -> None:
    # "0GG53594" is how the engine read 04653594 on a real scan.
    # The case-sensitive map must survive normalize_id's casefold:
    # G→6 (not g→9), so the read scores closer to the true ID than to
    # the g→9 misreading.
    assert ocr._digits("0GG53594") == "06653594"
    assert ocr.id_similarity(["0GG53594"], ["04653594"]) > 0.8
    assert ocr.id_similarity(["0GG53594"], ["04653594"]) > ocr.id_similarity(
        ["0GG53594"], ["09953594"]
    )


def test_id_similarity_preserves_leading_zero_distinction() -> None:
    # Full-form comparison keeps 00123 distinct from 123.
    assert ocr.id_similarity(["123"], ["00123"]) < ocr.id_similarity(["00123"], ["00123"])


def test_name_similarity_handles_word_order() -> None:
    assert ocr.name_similarity(["kerchal zoe"], ["Zoe Kerchal"]) > 0.8


def test_approximate_score_weights_id_over_name() -> None:
    score, id_sim, name_sim = ocr.approximate_score(
        id_texts=["00128"],
        name_texts=["zzzz qqqq"],
        roster_ids=["00123"],
        roster_name="Alice A",
    )
    assert id_sim > name_sim
    assert 0.0 < score < 1.0


# --- preview crop cache -----------------------------------------------------


def _extract_spy(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count real extract_crops invocations through the services seam."""
    calls: list[int] = []
    real = services.extract_crops

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(services, "extract_crops", spy)
    return calls


@pytest.mark.django_db
def test_packet_identity_crops_render_once_then_serve_cache(
    packets: list[ExamPacket], monkeypatch: pytest.MonkeyPatch
) -> None:
    packet = packets[0]
    calls = _extract_spy(monkeypatch)

    first = services.packet_identity_crops(packet=packet)
    second = services.packet_identity_crops(packet=packet)

    # Two regions on page 0 → one sandbox render covers both crops.
    assert len(calls) == 1
    assert len(first) == len(second) == 2
    assert {c["kind"] for c in first} == {"name", "id"}
    assert {tuple(c["rect"]) for c in first} == {
        tuple(NAME_REGION["rect"]),
        tuple(ID_REGION["rect"]),
    }
    assert all(c["png"].startswith(b"\x89PNG") for c in first)
    assert first == second


@pytest.mark.django_db
def test_ocr_run_warms_preview_crop_cache(
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)

    calls = _extract_spy(monkeypatch)
    crops = services.packet_identity_crops(packet=packet)

    assert calls == []
    assert len(crops) == 2
