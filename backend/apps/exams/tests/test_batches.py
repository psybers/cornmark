"""P03-03 scan batch upload, packet splitting, dedup, and page-order tests."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.exams import matching, ocr, services
from apps.exams.models import (
    BatchStatus,
    ExamPacket,
    ExamTemplate,
    IdentityRead,
    PacketStatus,
    ScanBatch,
)
from apps.jobs.models import Job, JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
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
from config.exceptions import ConflictError

# 6-page scan = two 3-page packets; 5-page scan is non-divisible.
SCAN_6PAGE = build_pdf([PdfPage(f"Scan p{i}", (f"packet page {i}",)) for i in range(6)])
SCAN_5PAGE = build_pdf([PdfPage(f"Scan p{i}") for i in range(5)])


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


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
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def template(private_root: Path, assignment: Assignment, instructor: User) -> ExamTemplate:
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    rev = tpl.current_revision
    assert rev is not None
    services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}],
    )
    tpl.refresh_from_db()
    return tpl


@pytest.fixture
def batch(private_root: Path, template: ExamTemplate, instructor: User) -> ScanBatch:
    b, created = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_6PAGE, filename="scan.pdf"
    )
    assert created
    return b


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _url(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/exam-batches/"


def _run_split(batch: ScanBatch) -> JobItem:
    """Create (or reuse) the split job and run the batch's item."""
    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT,
        actor=None,
        course=batch.template.assignment.course,
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    item.refresh_from_db()
    return item


# --- API: batch list upload constraints ----------------------------------


@pytest.mark.django_db
def test_batch_list_exposes_server_upload_limits(
    client: Client,
    settings: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    settings.LMS_MAX_FILE_BYTES = 123456
    settings.LMS_MAX_FILE_PAGES = 42
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)

    resp = client.get(_url(course, assignment))

    assert resp.status_code == 200
    body = resp.json()
    assert body["results"] == []
    assert body["max_file_bytes"] == 123456
    assert body["max_file_pages"] == 42


# --- service: batch creation --------------------------------------------


@pytest.mark.django_db
def test_create_batch_stores_and_queues(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    batch, created = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_6PAGE
    )
    assert created
    assert batch.status == BatchStatus.QUEUED
    assert batch.page_count == 6
    assert default_store.open(batch.object_key).read() == SCAN_6PAGE
    assert len(batch.sha256) == 64


@pytest.mark.django_db
def test_create_batch_holds_non_divisible_scan_for_page_correction(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    batch, created = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=SCAN_5PAGE
    )
    assert created
    assert batch.status == BatchStatus.QUEUED
    assert batch.page_correction_hold is True
    assert batch.packet_size == 3
    assert not batch.version_hold
    assert ScanBatch.objects.count() == 1


@pytest.mark.django_db
def test_create_batch_dedupes_by_sha256(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    b1, c1 = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    b2, c2 = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    assert c1 and not c2
    assert b1.pk == b2.pk
    assert ScanBatch.objects.count() == 1


@pytest.mark.django_db
def test_create_batch_requires_template_revision(
    private_root: Path, assignment: Assignment, instructor: User
) -> None:
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    # revision exists (page_count 3) — sanity; the divisible scan is accepted
    b, _ = services.create_scan_batch(template=tpl, actor=instructor, pdf_bytes=SCAN_6PAGE)
    assert b.page_count == 6


# --- split handler --------------------------------------------------------


@pytest.mark.django_db
def test_split_creates_fixed_size_packets_with_provenance(
    private_root: Path, batch: ScanBatch
) -> None:
    item = _run_split(batch)
    assert item.status != JobItem.Status.FAILED
    batch.refresh_from_db()
    assert batch.status == BatchStatus.READY
    packets = list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))
    assert len(packets) == 2
    assert packets[0].page_map == [0, 1, 2]
    assert packets[1].page_map == [3, 4, 5]
    # Packet PDFs are real PDFs with the right page counts.
    import io

    from pypdf import PdfReader

    for p, expected_pages in zip(packets, (3, 3), strict=True):
        data = default_store.open(p.object_key).read()
        assert len(PdfReader(io.BytesIO(data)).pages) == expected_pages
        assert p.sha256


@pytest.mark.django_db
def test_split_is_idempotent_on_rerun(private_root: Path, batch: ScanBatch) -> None:
    _run_split(batch)
    # Simulate redelivery: reset batch to QUEUED and re-run.
    ScanBatch.objects.filter(pk=batch.pk).update(status=BatchStatus.QUEUED)
    batch.refresh_from_db()
    _run_split(batch)
    assert ExamPacket.objects.filter(batch=batch).count() == 2


@pytest.mark.django_db
def test_split_auto_enqueues_ocr(private_root: Path, batch: ScanBatch) -> None:
    """A successful split queues OCR for its new candidate packets."""
    _run_split(batch)
    job = Job.objects.get(kind=services.KIND_OCR_MATCH)
    keys = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    packet_ids = {
        str(pk) for pk in ExamPacket.objects.filter(batch=batch).values_list("pk", flat=True)
    }
    assert keys == packet_ids
    # A re-split reuses the active OCR job instead of duplicating it.
    ScanBatch.objects.filter(pk=batch.pk).update(status=BatchStatus.QUEUED)
    batch.refresh_from_db()
    _run_split(batch)
    assert Job.objects.filter(kind=services.KIND_OCR_MATCH).count() == 1


@pytest.mark.django_db
def test_split_auto_enqueues_ink_warm(private_root: Path, batch: ScanBatch) -> None:
    """A successful split queues enhanced-PDF warming for its packets."""
    _run_split(batch)
    job = Job.objects.get(kind=services.KIND_INK_WARM)
    keys = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    packet_ids = {
        str(pk) for pk in ExamPacket.objects.filter(batch=batch).values_list("pk", flat=True)
    }
    assert keys == packet_ids
    # A re-split reuses the active warm job instead of duplicating it.
    ScanBatch.objects.filter(pk=batch.pk).update(status=BatchStatus.QUEUED)
    batch.refresh_from_db()
    _run_split(batch)
    assert Job.objects.filter(kind=services.KIND_INK_WARM).count() == 1


@pytest.mark.django_db
def test_split_preserves_blank_pages(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    # 6-page scan with a blank-content page inside the second packet;
    # page objects are copied verbatim so the blank page is preserved.
    scan = build_pdf(
        [
            PdfPage("A"),
            PdfPage("B"),
            PdfPage("C"),
            PdfPage(""),  # blank page inside packet 2
            PdfPage("E"),
            PdfPage("F"),
        ]
    )
    b, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=scan)
    _run_split(b)
    packets = list(ExamPacket.objects.filter(batch=b).order_by("packet_index"))
    assert packets[1].page_map == [3, 4, 5]
    # The extracted packet still has 3 page objects (blank preserved).
    import io

    from pypdf import PdfReader

    data = default_store.open(packets[1].object_key).read()
    assert len(PdfReader(io.BytesIO(data)).pages) == 3


@pytest.mark.django_db
def test_split_failure_marks_batch_failed(
    private_root: Path, batch: ScanBatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "apps.exams.services.extract_packet_pdfs",
        lambda *a, **k: (_ for _ in ()).throw(RenderErr("boom")),
    )
    # The handler marks the batch FAILED then re-raises so the job item
    # records the failure (same pattern as lms.sync handlers).
    with pytest.raises(Exception, match="boom"):
        _run_split(batch)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert "boom" in batch.error


class RenderErr(Exception):
    pass


@pytest.mark.django_db
def test_enqueue_appends_item_when_job_active(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    b1, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    job1 = services.enqueue_batch_split(b1, actor=instructor)
    b2, _ = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=build_pdf([PdfPage(f"q{i}") for i in range(6)]),
    )
    job2 = services.enqueue_batch_split(b2, actor=instructor)
    # Same course → deduped to one active job covering both batches.
    assert job1.pk == job2.pk
    keys = set(JobItem.objects.filter(job=job1).values_list("key", flat=True))
    assert {str(b1.pk), str(b2.pk)} <= keys


# --- page-order correction -----------------------------------------------


@pytest.mark.django_db
def test_reorder_packet_pages_rebuilds_pdf(private_root: Path, batch: ScanBatch) -> None:
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    new_map = [2, 0, 1]
    services.reorder_packet_pages(packet=packet, actor=None, new_page_map=new_map)
    packet.refresh_from_db()
    assert packet.page_map == new_map
    assert packet.page_order_version == 2
    assert len(packet.page_map_history) == 1
    assert packet.page_map_history[0]["page_map"] == [0, 1, 2]
    # Regenerated PDF has pages in the new order: source page 2 first.
    import io

    from pypdf import PdfReader

    data = default_store.open(packet.object_key).read()
    reader = PdfReader(io.BytesIO(data))
    text = reader.pages[0].extract_text()
    assert "packet page 2" in text


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_map",
    [[0, 1], [0, 1, 9], [0, 1, 1], "notalist"],
)
def test_reorder_rejects_non_permutation(
    private_root: Path, batch: ScanBatch, bad_map: Any
) -> None:
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    with pytest.raises(services.TemplateError):
        services.reorder_packet_pages(packet=packet, actor=None, new_page_map=bad_map)


# --- API ------------------------------------------------------------------


@pytest.mark.django_db
def test_api_batch_upload_and_detail(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    upload = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp = client.post(_url(course, assignment), {"file": upload})
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["status"] == "queued"
    assert body["page_count"] == 6
    batch_id = body["id"]
    assert body["job_id"] is not None

    # Dedup: same bytes → 200, same batch.
    upload2 = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp2 = client.post(_url(course, assignment), {"file": upload2})
    assert resp2.status_code == 200
    assert resp2.json()["id"] == batch_id

    # Non-divisible → accepted but held for explicit page correction,
    # with no split job until staff save a complete-packet layout.
    bad = SimpleUploadedFile("bad.pdf", SCAN_5PAGE, content_type="application/pdf")
    resp3 = client.post(_url(course, assignment), {"file": bad})
    assert resp3.status_code == 201, resp3.content
    assert resp3.json()["page_correction_hold"] is True
    assert resp3.json()["job_id"] is None

    # Detail shows packets after the job ran (run it in-process).
    batch = ScanBatch.objects.get(pk=batch_id)
    _run_split(batch)
    resp4 = client.get(f"{_url(course, assignment)}{batch_id}/")
    assert resp4.status_code == 200
    detail = resp4.json()
    assert detail["status"] == "ready"
    assert len(detail["packets"]) == 2
    assert detail["packets"][0]["page_map"] == [0, 1, 2]


@pytest.mark.django_db
def test_api_page_order_put(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    batch: ScanBatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=1)
    url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-packets/{packet.pk}/page-order/"
    )
    resp = client.put(url, data={"page_map": [5, 3, 4]}, content_type="application/json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["page_map"] == [5, 3, 4]
    assert resp.json()["page_order_version"] == 2

    # Non-permutation → 400.
    resp2 = client.put(url, data={"page_map": [0, 1, 2]}, content_type="application/json")
    assert resp2.status_code == 400


@pytest.mark.django_db
def test_api_ta_can_upload_list_detail_and_reorder_scan_batch(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    ta = User.objects.create_user(email="ta2@example.com", password="pw")
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    upload = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp = client.post(_url(course, assignment), {"file": upload})
    assert resp.status_code == 201, resp.content
    batch_id = resp.json()["id"]
    assert client.get(_url(course, assignment)).status_code == 200

    batch = ScanBatch.objects.get(pk=batch_id)
    _run_split(batch)
    detail_url = f"{_url(course, assignment)}{batch_id}/"
    detail = client.get(detail_url)
    assert detail.status_code == 200
    packet_id = detail.json()["packets"][0]["id"]

    packet_url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-packets/{packet_id}/page-order/"
    )
    reordered = client.put(
        packet_url, data={"page_map": [2, 0, 1]}, content_type="application/json"
    )
    assert reordered.status_code == 200, reordered.content
    assert reordered.json()["page_map"] == [2, 0, 1]

    batch_order_url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-batches/{batch_id}/page-order/"
    )
    batch_reordered = client.put(
        batch_order_url,
        data={"page_order": [0, 1, 2, 3, 4, 5]},
        content_type="application/json",
    )
    # Reordering to the current order is a valid no-op permutation.
    assert batch_reordered.status_code == 200, batch_reordered.content

    render_url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-batches/{batch_id}/pages/0/render/"
    )
    render = client.get(render_url)
    assert render.status_code == 200
    assert render.content.startswith(b"\x89PNG")


# --- batch page-order / boundary correction -------------------------------


@pytest.mark.django_db
def test_reorder_batch_pages_moves_page_across_boundary(
    private_root: Path, batch: ScanBatch
) -> None:
    """Boundary fix: swap source pages 2 and 3 across the packet boundary."""
    _run_split(batch)
    # Original chunks: {0,1,2} | {3,4,5}. New order puts source page 3
    # into packet 0 and source page 2 into packet 1 — the boundary moved.
    new_order = [0, 1, 3, 2, 4, 5]
    services.reorder_batch_pages(batch=batch, actor=None, new_page_order=new_order)
    batch.refresh_from_db()
    assert batch.page_order == new_order
    assert batch.page_order_version == 2
    assert batch.page_order_history[0]["page_order"] == [0, 1, 2, 3, 4, 5]

    packets = list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))
    assert packets[0].page_map == [0, 1, 3]
    assert packets[1].page_map == [2, 4, 5]
    # Fixed size preserved: both packets still have exactly 3 pages.
    assert all(len(p.page_map) == 3 for p in packets)

    # Regenerated PDFs reflect the new membership: packet 0's third page
    # is source page 3 ("packet page 3"), packet 1's first is source 2.
    import io

    from pypdf import PdfReader

    p0 = PdfReader(io.BytesIO(default_store.open(packets[0].object_key).read()))
    assert "packet page 3" in p0.pages[2].extract_text()
    p1 = PdfReader(io.BytesIO(default_store.open(packets[1].object_key).read()))
    assert "packet page 2" in p1.pages[0].extract_text()
    # Both packets got history entries; batch history recorded the change.
    assert packets[0].page_map_history[0]["page_map"] == [0, 1, 2]
    assert packets[1].page_map_history[0]["page_map"] == [3, 4, 5]


@pytest.mark.django_db
def test_reorder_batch_pages_rejects_non_permutation(private_root: Path, batch: ScanBatch) -> None:
    _run_split(batch)
    for bad in ([0, 1, 2, 3, 4], [0, 1, 2, 3, 4, 4], "x", [0, 1, 2, 3, 4, "5"]):
        with pytest.raises(services.TemplateError):
            services.reorder_batch_pages(batch=batch, actor=None, new_page_order=bad)


@pytest.mark.django_db
def test_reorder_batch_pages_requires_ready(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    b, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    with pytest.raises(services.TemplateError, match="ready"):
        services.reorder_batch_pages(batch=b, actor=None, new_page_order=[0, 1, 2, 3, 4, 5])


@pytest.mark.django_db
def test_packet_reorder_still_constrained_to_own_pages(
    private_root: Path, batch: ScanBatch
) -> None:
    """In-packet reorder keeps membership; it cannot borrow a neighbor's page."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    # Borrowing source page 3 from packet 1 is rejected.
    with pytest.raises(services.TemplateError):
        services.reorder_packet_pages(packet=packet, actor=None, new_page_map=[0, 1, 3])
    # In-packet permutation still works and only rewrites that packet.
    services.reorder_packet_pages(packet=packet, actor=None, new_page_map=[2, 0, 1])
    packet.refresh_from_db()
    assert packet.page_map == [2, 0, 1]
    other = ExamPacket.objects.get(batch=batch, packet_index=1)
    assert other.page_map == [3, 4, 5]
    assert other.page_order_version == 1  # untouched


@pytest.mark.django_db
def test_api_batch_page_order_boundary_correction(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    batch: ScanBatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    _run_split(batch)
    url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-batches/{batch.pk}/page-order/"
    )
    resp = client.put(
        url,
        data={"page_order": [0, 1, 3, 2, 4, 5]},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["page_order"] == [0, 1, 3, 2, 4, 5]
    assert body["page_order_version"] == 2
    maps = {p["packet_index"]: p["page_map"] for p in body["packets"]}
    assert maps[0] == [0, 1, 3]
    assert maps[1] == [2, 4, 5]

    # Non-permutation → 400.
    resp2 = client.put(url, data={"page_order": [0, 1, 2]}, content_type="application/json")
    assert resp2.status_code == 400


@pytest.mark.django_db
def test_api_batch_layout_accepts_ignored_pages_and_expected_version(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    batch: ScanBatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    _run_split(batch)
    url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/exam-batches/{batch.pk}/page-order/"
    )
    resp = client.put(
        url,
        data={
            "page_order": [0, 1, 2, 3, 4, 5],
            "ignored_pages": [0, 1, 2],
            "expected_page_order_version": 1,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["ignored_pages"] == [0, 1, 2]
    assert body["ignored_page_count"] == 3
    assert body["page_correction_hold"] is False
    assert len(body["packets"]) == 1
    assert body["packets"][0]["page_map"] == [3, 4, 5]

    stale = client.put(
        url,
        data={
            "page_order": [0, 1, 2, 3, 4, 5],
            "ignored_pages": [0, 1, 2],
            "expected_page_order_version": 1,
        },
        content_type="application/json",
    )
    assert stale.status_code == 409


@pytest.mark.django_db
def test_correction_hold_layout_save_enqueues_valid_split(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    """A 5-page scan held at upload becomes splittable only after staff
    explicitly ignore enough source pages to leave one complete packet."""
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_5PAGE)
    assert batch.page_correction_hold

    services.reorder_batch_pages(
        batch=batch,
        actor=instructor,
        new_page_order=[0, 1, 2, 3, 4],
        ignored_pages=[1, 4],
        expected_page_order_version=1,
    )

    batch.refresh_from_db()
    assert batch.page_correction_hold is False
    assert batch.status == BatchStatus.QUEUED
    assert batch.ignored_pages == [1, 4]
    assert batch.effective_page_order() == [0, 2, 3]
    assert batch.page_order_version == 2
    assert batch.page_order_history[-1]["ignored_pages"] == []
    assert JobItem.objects.filter(job__kind=services.KIND_BATCH_SPLIT, key=str(batch.pk)).exists()

    _run_split(batch)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.READY
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    assert packet.page_map == [0, 2, 3]
    assert ExamPacket.objects.filter(batch=batch).count() == 1


@pytest.mark.django_db
def test_correction_hold_rejects_layout_that_still_has_incomplete_pages(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_5PAGE)
    with pytest.raises(services.TemplateError, match="positive multiple"):
        services.reorder_batch_pages(
            batch=batch,
            actor=instructor,
            new_page_order=[0, 1, 2, 3, 4],
            ignored_pages=[4],
            expected_page_order_version=1,
        )
    batch.refresh_from_db()
    assert batch.page_correction_hold is True
    assert batch.page_order_version == 1
    assert batch.ignored_pages == []
    assert not JobItem.objects.filter(
        job__kind=services.KIND_BATCH_SPLIT, key=str(batch.pk)
    ).exists()


@pytest.mark.django_db
def test_ready_batch_ignored_pages_re_split_and_remove_surplus_candidates(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    """Ignoring a whole packet's worth of source pages shrinks the batch:
    the remaining fixed packet is rewritten and the surplus candidate row
    is removed instead of lingering as a fake unmatched packet."""
    _run_split(batch)
    assert ExamPacket.objects.filter(batch=batch).count() == 2

    services.reorder_batch_pages(
        batch=batch,
        actor=instructor,
        new_page_order=[0, 1, 2, 3, 4, 5],
        ignored_pages=[0, 1, 2],
        expected_page_order_version=1,
    )

    batch.refresh_from_db()
    assert batch.ignored_pages == [0, 1, 2]
    assert batch.effective_page_order() == [3, 4, 5]
    packets = list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))
    assert len(packets) == 1
    assert packets[0].packet_index == 0
    assert packets[0].page_map == [3, 4, 5]
    assert packets[0].page_map_history[-1]["page_map"] == [0, 1, 2]
    assert batch.page_order_history[-1]["ignored_pages"] == []


@pytest.mark.django_db
def test_ready_batch_re_split_keeps_confirmed_surplus_packet(
    private_root: Path,
    batch: ScanBatch,
    connection: LmsConnection,
    course: Course,
    instructor: User,
) -> None:
    """A shrinking re-split must not delete confirmed learner work."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=1)
    student = Student.objects.create(
        connection=connection, provider_user_id="u-surplus", name="Alex Doe"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)

    with pytest.raises(services.TemplateError, match="removes packets"):
        services.reorder_batch_pages(
            batch=batch,
            actor=instructor,
            new_page_order=[0, 1, 2, 3, 4, 5],
            ignored_pages=[0, 1, 2],
            expected_page_order_version=1,
        )

    assert ExamPacket.objects.filter(batch=batch).count() == 2
    batch.refresh_from_db()
    assert batch.ignored_pages == []
    assert batch.page_order_version == 1


@pytest.mark.django_db
def test_batch_layout_save_rejects_stale_expected_version(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    _run_split(batch)
    with pytest.raises(ConflictError):
        services.reorder_batch_pages(
            batch=batch,
            actor=instructor,
            new_page_order=[0, 1, 2, 3, 4, 5],
            ignored_pages=[],
            expected_page_order_version=99,
        )


@pytest.mark.django_db(transaction=True)
def test_batch_layout_independent_connection_race_has_one_winner(
    private_root: Path, batch: ScanBatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two staged layout saves racing on independent PostgreSQL
    connections cannot both commit: the row-locked page-order CAS leaves
    exactly one winner and one conflict instead of interleaving history."""
    import threading

    from django.db import connections

    _run_split(batch)
    monkeypatch.setattr(services, "enqueue_ocr", lambda *args, **kwargs: None)
    monkeypatch.setattr(services, "enqueue_ink_warm", lambda *args, **kwargs: None)
    monkeypatch.setattr(services, "enqueue_page_warm", lambda *args, **kwargs: None)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def worker(order: list[int]) -> None:
        try:
            barrier.wait(timeout=10)
            thread_batch = ScanBatch.objects.get(pk=batch.pk)
            services.reorder_batch_pages(
                batch=thread_batch,
                actor=None,
                new_page_order=order,
                ignored_pages=[],
                expected_page_order_version=1,
            )
            outcomes.append("ok")
        except ConflictError:
            outcomes.append("conflict")
        except BaseException as exc:  # report thread failures, don't swallow
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=([1, 0, 2, 3, 4, 5],)),
        threading.Thread(target=worker, args=([0, 2, 1, 3, 4, 5],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert all(not thread.is_alive() for thread in threads), "layout save threads deadlocked"
    assert errors == []
    assert sorted(outcomes) == ["conflict", "ok"]
    batch.refresh_from_db()
    assert batch.page_order_version == 2
    assert len(batch.page_order_history) == 1


@pytest.mark.django_db
def test_packet_reorder_preserves_ignored_page_interleaving(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    """The legacy in-packet convenience edits only the effective included
    sequence while ignored source pages keep their full-order positions."""
    _run_split(batch)
    services.reorder_batch_pages(
        batch=batch,
        actor=instructor,
        new_page_order=[0, 1, 2, 3, 4, 5],
        ignored_pages=[0, 4, 5],
    )
    batch.refresh_from_db()
    assert batch.effective_page_order() == [1, 2, 3]
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    assert packet.page_map == [1, 2, 3]

    services.reorder_packet_pages(packet=packet, actor=instructor, new_page_map=[3, 1, 2])

    batch.refresh_from_db()
    packet.refresh_from_db()
    assert packet.page_map == [3, 1, 2]
    assert batch.effective_page_order() == [3, 1, 2]
    assert batch.page_order == [0, 3, 1, 2, 4, 5]
    assert batch.ignored_pages == [0, 4, 5]


def _add_identity_read(packet: ExamPacket) -> IdentityRead:
    return IdentityRead.objects.create(
        packet=packet,
        ordinal=0,
        kind="name",
        page=0,
        template_revision=services.packet_current_revision(packet),
        raw_text="Alex Doe",
        normalized_text="alex doe",
        confidence=0.9,
        engine=ocr.ENGINE_NAME,
        engine_version="test",
    )


@pytest.mark.django_db
def test_reorder_confirmed_packet_refreshes_file_and_revision(
    private_root: Path,
    batch: ScanBatch,
    connection: LmsConnection,
    course: Course,
    assignment: Assignment,
    instructor: User,
) -> None:
    """Corrected packet bytes must reach grading: the active submission
    file re-points at the new object, review snapshots invalidate via
    grading_revision, stale OCR evidence is dropped, and the match CAS
    revision bumps so an in-flight confirm conflicts."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    student = Student.objects.create(connection=connection, provider_user_id="u-x", name="Alex Doe")
    enrollment = Enrollment.objects.create(course=course, student=student)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    packet.refresh_from_db()
    version = SubmissionVersion.objects.get(exam_packet=packet, superseded=False)
    submission_file = SubmissionFile.objects.get(version=version)
    old_key = submission_file.object_key
    assert submission_file.sha256 == packet.sha256
    _add_identity_read(packet)
    packet.suggestion = {"status": "suggested"}
    packet.save(update_fields=["suggestion"])
    assignment.refresh_from_db()
    old_revision = assignment.grading_revision
    old_match_version = packet.match_version

    services.reorder_packet_pages(packet=packet, actor=instructor, new_page_map=[2, 0, 1])

    packet.refresh_from_db()
    submission_file.refresh_from_db()
    assert submission_file.object_key == packet.object_key != old_key
    assert submission_file.sha256 == packet.sha256
    assert submission_file.size_bytes == packet.size_bytes
    assert submission_file.page_count == len(packet.page_map)
    assert packet.match_version == old_match_version + 1
    assert packet.match_history[-1]["action"] == "page_reorder"
    assert packet.suggestion == {}
    assert packet.suggested_enrollment is None
    assert not packet.identity_reads.exists()
    assignment.refresh_from_db()
    assert assignment.grading_revision == old_revision + 1
    # The untouched neighbor keeps its version and evidence state.
    other = ExamPacket.objects.get(batch=batch, packet_index=1)
    assert other.page_order_version == 1
    assert other.match_version == 1


@pytest.mark.django_db
def test_reorder_candidate_packet_re_pends_ocr(
    private_root: Path,
    batch: ScanBatch,
    assignment: Assignment,
    instructor: User,
) -> None:
    """A candidate packet whose bytes changed loses its reads and is
    queued for fresh OCR; grading_revision is untouched (nothing
    confirmed)."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    _add_identity_read(packet)
    packet.suggestion = {"status": "suggested"}
    packet.save(update_fields=["suggestion"])
    assert packet.pk not in services._packets_needing_ocr(assignment.course, assignment=assignment)
    # Clear queued OCR items so the re-enqueue is observable.
    JobItem.objects.filter(job__kind=services.KIND_OCR_MATCH).delete()
    assignment.refresh_from_db()
    old_revision = assignment.grading_revision

    services.reorder_packet_pages(packet=packet, actor=instructor, new_page_map=[2, 0, 1])

    packet.refresh_from_db()
    assert not packet.identity_reads.exists()
    assert packet.suggestion == {}
    assert packet.match_version == 2
    assert packet.pk in services._packets_needing_ocr(assignment.course, assignment=assignment)
    keys = set(
        JobItem.objects.filter(job__kind=services.KIND_OCR_MATCH).values_list("key", flat=True)
    )
    assert str(packet.pk) in keys
    assignment.refresh_from_db()
    assert assignment.grading_revision == old_revision


@pytest.mark.django_db
def test_reorder_with_stale_batch_conflicts(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    """A reorder computed against a pre-commit batch state must conflict
    (409) rather than silently revert the committed reorder and drop its
    page_order_history entry."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    _ = packet.batch  # cache the pre-reorder batch row on the instance
    services.reorder_batch_pages(batch=batch, actor=instructor, new_page_order=[1, 0, 3, 2, 4, 5])
    batch.refresh_from_db()
    assert batch.page_order_version == 2
    with pytest.raises(ConflictError):
        services.reorder_packet_pages(packet=packet, actor=instructor, new_page_map=[2, 0, 1])


@pytest.mark.django_db
def test_unconfirm_after_rewrite_re_pends_ocr(
    private_root: Path,
    batch: ScanBatch,
    connection: LmsConnection,
    course: Course,
    assignment: Assignment,
    instructor: User,
) -> None:
    """A confirmed packet rewritten by a page-order correction loses its
    IdentityReads; unconfirming must re-pend OCR or the candidate would
    sit unresolved with no evidence and no queued work."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    student = Student.objects.create(connection=connection, provider_user_id="u-y", name="Alex Doe")
    enrollment = Enrollment.objects.create(course=course, student=student)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    _add_identity_read(packet)
    services.reorder_packet_pages(packet=packet, actor=instructor, new_page_map=[2, 0, 1])
    packet.refresh_from_db()
    assert not packet.identity_reads.exists()
    JobItem.objects.filter(job__kind=services.KIND_OCR_MATCH).delete()

    matching.unconfirm_packet(packet=packet, actor=instructor)

    packet.refresh_from_db()
    assert packet.status == PacketStatus.CANDIDATE
    keys = set(
        JobItem.objects.filter(job__kind=services.KIND_OCR_MATCH).values_list("key", flat=True)
    )
    assert str(packet.pk) in keys


@pytest.mark.django_db
def test_split_uses_revision_pinned_at_upload(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    """A template revision change while queued must not alter packet size."""
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    assert batch.packet_size == 3
    pinned_revision = batch.split_revision_id
    # Instructor replaces the blank PDF with a 2-page template → new
    # current revision has page_count 2 while the batch is still queued.
    two_page = build_pdf([PdfPage("t1"), PdfPage("t2")])
    tpl = ExamTemplate.objects.get(pk=template.pk)
    services.create_revision(template=tpl, actor=instructor, pdf_bytes=two_page)
    tpl.refresh_from_db()
    assert tpl.current_revision is not None
    assert tpl.current_revision.page_count == 2
    # Split must still use the pinned size 3 → two 3-page packets.
    _run_split(batch)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.READY
    packets = list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))
    assert [p.page_map for p in packets] == [[0, 1, 2], [3, 4, 5]]
    assert batch.split_revision_id == pinned_revision


@pytest.mark.django_db
def test_api_reupload_resumes_cancelled_queued_batch(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    """A batch stranded QUEUED by job cancellation resumes on re-upload."""
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    upload = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp = client.post(_url(course, assignment), {"file": upload})
    assert resp.status_code == 201
    batch_id = resp.json()["id"]
    job_id = resp.json()["job_id"]

    # Simulate cancellation: job terminal, batch left QUEUED (the
    # handler's JobAborted path), item never processed.
    Job.objects.filter(pk=job_id).update(status=Job.Status.CANCELLED)
    ScanBatch.objects.filter(pk=batch_id).update(status=BatchStatus.QUEUED)

    # Re-upload identical bytes → dedup hit (200), but a fresh job item
    # is enqueued so the batch can resume.
    upload2 = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp2 = client.post(_url(course, assignment), {"file": upload2})
    assert resp2.status_code == 200
    body = resp2.json()
    assert body["id"] == batch_id
    assert body["job_id"] != job_id
    item = JobItem.objects.get(job_id=body["job_id"], key=str(batch_id))
    assert item.status == JobItem.Status.PENDING


@pytest.mark.django_db
def test_api_reupload_does_not_duplicate_item_on_active_job(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    """Re-upload while the split job is still active must not error or
    duplicate the batch's job item."""
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    scan2 = build_pdf([PdfPage(f"other p{i}") for i in range(6)])
    for data in (SCAN_6PAGE, scan2):
        upload = SimpleUploadedFile("scan.pdf", data, content_type="application/pdf")
        resp = client.post(_url(course, assignment), {"file": upload})
        assert resp.status_code in (200, 201)
    assert ScanBatch.objects.count() == 2
    job_id = resp.json()["job_id"]
    # The second (different-bytes) upload appended an item to the
    # still-active job; total_items must reflect both items, not just
    # the resolver's original set.
    job = Job.objects.get(pk=job_id)
    assert job.total_items == 2
    assert JobItem.objects.filter(job_id=job_id).count() == 2


@pytest.mark.django_db
def test_api_reupload_retries_failed_batch_after_job_terminal(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A FAILED batch retried by re-upload gets a job item even though
    the item-key resolver only returns QUEUED batches."""
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    upload = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp = client.post(_url(course, assignment), {"file": upload})
    assert resp.status_code == 201
    batch_id = resp.json()["id"]
    old_job_id = resp.json()["job_id"]

    # Fail the split and terminate the job (the normal post-failure state).
    monkeypatch.setattr(
        "apps.exams.services.extract_packet_pdfs",
        lambda *a, **k: (_ for _ in ()).throw(RenderErr("boom")),
    )
    batch = ScanBatch.objects.get(pk=batch_id)
    with pytest.raises(Exception, match="boom"):
        _run_split(batch)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    Job.objects.filter(pk=old_job_id).update(status=Job.Status.FAILED)
    JobItem.objects.filter(job_id=old_job_id, key=str(batch_id)).update(
        status=JobItem.Status.FAILED
    )

    # Re-upload identical bytes → dedup hit, but a NEW job must contain
    # an item for this FAILED batch (the resolver alone would not).
    monkeypatch.undo()
    upload2 = SimpleUploadedFile("scan.pdf", SCAN_6PAGE, content_type="application/pdf")
    resp2 = client.post(_url(course, assignment), {"file": upload2})
    assert resp2.status_code == 200
    body = resp2.json()
    assert body["id"] == batch_id
    assert body["job_id"] != old_job_id
    item = JobItem.objects.get(job_id=body["job_id"], key=str(batch_id))
    assert item.status == JobItem.Status.PENDING
    # The ensured item is counted: this batch was FAILED, so the
    # resolver contributed zero items and total_items must be exactly 1.
    assert Job.objects.get(pk=body["job_id"]).total_items == 1

    # And the retried item actually splits the batch to READY.
    _run_split(ScanBatch.objects.get(pk=batch_id))
    assert ScanBatch.objects.get(pk=batch_id).status == BatchStatus.READY


# --- batch deletion ---------------------------------------------------------


@pytest.mark.django_db
def test_delete_scan_batch_removes_rows_and_private_files(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    _run_split(batch)
    batch.refresh_from_db()
    keys = [batch.object_key] + [p.object_key for p in batch.packets.all()]
    assert all(default_store.exists(k) for k in keys)

    services.delete_scan_batch(batch=batch, actor=instructor)

    assert not ScanBatch.objects.filter(pk=batch.pk).exists()
    assert not ExamPacket.objects.filter(batch_id=batch.pk).exists()
    assert all(not default_store.exists(k) for k in keys)


@pytest.mark.django_db
def test_delete_scan_batch_allows_queued(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    b, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    assert b.status == BatchStatus.QUEUED
    services.delete_scan_batch(batch=b, actor=instructor)
    assert not ScanBatch.objects.filter(pk=b.pk).exists()


@pytest.mark.django_db
def test_delete_scan_batch_rejects_processing(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    ScanBatch.objects.filter(pk=batch.pk).update(status=BatchStatus.PROCESSING)
    batch.refresh_from_db()
    with pytest.raises(services.TemplateError, match="processing"):
        services.delete_scan_batch(batch=batch, actor=instructor)
    assert ScanBatch.objects.filter(pk=batch.pk).exists()


@pytest.mark.django_db
def test_delete_scan_batch_rejects_confirmed_packets(
    private_root: Path, batch: ScanBatch, instructor: User
) -> None:
    _run_split(batch)
    ExamPacket.objects.filter(batch=batch).update(status=PacketStatus.CONFIRMED)
    with pytest.raises(services.TemplateError, match="confirmed"):
        services.delete_scan_batch(batch=batch, actor=instructor)
    assert ScanBatch.objects.filter(pk=batch.pk).exists()


@pytest.mark.django_db
def test_delete_scan_batch_rejects_submission_versions(
    private_root: Path,
    batch: ScanBatch,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    """A version referencing a packet blocks deletion even if the packet
    status was later moved off CONFIRMED."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    student = Student.objects.create(
        connection=connection, provider_user_id="s-del", name="Del Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(
        assignment=batch.template.assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=packet,
        provider_submission_id="packet-1",
    )
    with pytest.raises(services.TemplateError, match="confirmed"):
        services.delete_scan_batch(batch=batch, actor=instructor)
    assert ScanBatch.objects.filter(pk=batch.pk).exists()


@pytest.mark.django_db
def test_delete_scan_batch_allows_unconfirmed_packets(
    private_root: Path,
    batch: ScanBatch,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    """Unconfirming supersedes the packet's version, so the batch can be
    deleted afterwards — the superseded version remains as audit history
    with its packet link cleared."""
    _run_split(batch)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    student = Student.objects.create(
        connection=connection, provider_user_id="s-un", name="Un Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    matching.unconfirm_packet(packet=packet, actor=instructor)

    services.delete_scan_batch(batch=batch, actor=instructor)

    assert not ScanBatch.objects.filter(pk=batch.pk).exists()
    version = SubmissionVersion.objects.get(provider_submission_id__startswith="exam-packet-")
    assert version.exam_packet_id is None
    assert version.superseded is True


@pytest.mark.django_db
def test_api_batch_delete(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    batch: ScanBatch,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    _run_split(batch)
    url = f"{_url(course, assignment)}{batch.pk}/"
    resp = client.delete(url)
    assert resp.status_code == 204, resp.content
    assert client.get(url).status_code == 404
    assert not ExamPacket.objects.filter(batch_id=batch.pk).exists()


@pytest.mark.django_db
def test_api_batch_delete_allowed_for_ta(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    batch: ScanBatch,
) -> None:
    ta = User.objects.create_user(email="ta-del@example.com", password="pw")
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    url = f"{_url(course, assignment)}{batch.pk}/"
    assert client.delete(url).status_code == 204
    assert not ScanBatch.objects.filter(pk=batch.pk).exists()
