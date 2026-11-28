"""Anonymous-grading redaction of exam marked identity regions (ADR 0066).

While ``course.anonymous_grading`` is on, every staff-facing render of
scan content that contains the marked name/ID regions must show opaque
black boxes instead of the student's handwriting: packet/batch page
PNGs, the packet PDF file (both ink variants), and the identity-crop
previews. OCR read text — the recognized name/ID strings — is blanked
on the suggestion endpoint for the same reason.
"""

import io
from decimal import Decimal
from typing import Any, cast

import numpy as np
import pypdfium2 as pdfium
import pytest
from django.test import Client
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.exams import ocr, services
from apps.exams.models import ExamPacket
from apps.jobs.models import JobItem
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

NAME_RECT: list[float] = [0.1, 0.1, 0.5, 0.08]
ID_RECT: list[float] = [0.1, 0.2, 0.5, 0.06]
NAME_REGION: dict[str, Any] = {"kind": "name", "page": 0, "rect": NAME_RECT}
ID_REGION: dict[str, Any] = {"kind": "id", "page": 0, "rect": ID_RECT}


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner-redact@example.com", password="pw")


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
    return User.objects.create_user(email="instructor-redact@example.com", password="pw")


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
def batch(private_root: Any, template: Any, instructor: User) -> Any:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    return batch


@pytest.fixture
def packets(batch: Any, instructor: User) -> list[ExamPacket]:
    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT, actor=None, course=batch.template.assignment.course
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
    )
    Enrollment.objects.create(course=course, student=st)
    return st


def _set_anonymous(course: Course, enabled: bool) -> None:
    course.anonymous_grading = enabled
    course.save(update_fields=["anonymous_grading"])


def _png_image(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("RGB")


def _is_black(px: tuple[int, int, int]) -> bool:
    return px[0] < 16 and px[1] < 16 and px[2] < 16


def _region_array(img: Image.Image, rect: list[float]) -> "np.ndarray[Any, Any]":
    """Pixels inside a normalized rect, inset to skip box-edge AA."""
    w, h = img.size
    x, y, rw, rh = rect
    inset = 0.01
    box = (
        int((x + inset) * w),
        int((y + inset) * h),
        int((x + rw - inset) * w),
        int((y + rh - inset) * h),
    )
    return np.asarray(img.crop(box))


def _region_all_black(img: Image.Image, rect: list[float]) -> bool:
    return bool(np.all(_region_array(img, rect) < 16))


def _region_has_readable(img: Image.Image, rect: list[float]) -> bool:
    return bool(np.any(_region_array(img, rect) >= 16))


# --- page renders ---------------------------------------------------------


@pytest.mark.django_db
def test_packet_page_png_redacts_identity_regions_when_anonymous(
    packets: list[ExamPacket], course: Course
) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    png = services.cached_packet_page_png(packet=packet, page=0, ink="")
    img = _png_image(png)
    assert _region_all_black(img, NAME_RECT)
    assert _region_all_black(img, ID_RECT)
    # A point outside every region stays readable (white paper).
    w, h = img.size
    assert not _is_black(cast("tuple[int, int, int]", img.getpixel((int(0.9 * w), int(0.9 * h)))))


@pytest.mark.django_db
def test_packet_page_png_readable_when_not_anonymous(
    packets: list[ExamPacket], course: Course
) -> None:
    packet = packets[0]
    png = services.cached_packet_page_png(packet=packet, page=0, ink="")
    img = _png_image(png)
    assert _region_has_readable(img, NAME_RECT)


@pytest.mark.django_db
def test_packet_page_png_enhance_variant_also_redacts(
    packets: list[ExamPacket], course: Course
) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    png = services.cached_packet_page_png(packet=packet, page=0, ink="enhance")
    img = _png_image(png)
    assert _region_all_black(img, NAME_RECT)


@pytest.mark.django_db
def test_batch_page_png_redacts_mapped_identity_regions(batch: Any, course: Course) -> None:
    _set_anonymous(course, True)
    # Batch page 0 maps to template page 0 (identity page order), which
    # carries the name/ID regions.
    png = services.cached_batch_page_png(batch=batch, page=0, ink="")
    img = _png_image(png)
    assert _region_all_black(img, NAME_RECT)


@pytest.mark.django_db
def test_batch_page_png_readable_when_not_anonymous(batch: Any) -> None:
    png = services.cached_batch_page_png(batch=batch, page=0, ink="")
    img = _png_image(png)
    assert _region_has_readable(img, NAME_RECT)


# --- identity crops --------------------------------------------------------


@pytest.mark.django_db
def test_identity_crops_are_black_when_anonymous(packets: list[ExamPacket], course: Course) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    crops = services.packet_identity_crops(packet=packet)
    assert crops, "expected identity crops for page 0"
    for crop in crops:
        img = _png_image(crop["png"])
        assert bool(np.all(np.asarray(img) == 0))


@pytest.mark.django_db
def test_identity_crops_readable_when_not_anonymous(packets: list[ExamPacket]) -> None:
    packet = packets[0]
    crops = services.packet_identity_crops(packet=packet)
    assert crops
    # At least one crop is not a solid black image.
    assert any(bool(np.any(np.asarray(_png_image(c["png"])) != 0)) for c in crops)


# --- packet PDF file variants ----------------------------------------------


@pytest.mark.django_db
def test_redacted_packet_pdf_blacks_regions(packets: list[ExamPacket], course: Course) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    data = services.packet_redacted_pdf(packet=packet)
    assert data.startswith(b"%PDF")
    # Rasterize page 0 of the produced PDF and check the name region.
    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[0]
        img = page.render(scale=1.0).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    px = cast("tuple[int, int, int]", img.getpixel((int(0.35 * w), int(0.14 * h))))
    assert _is_black(px)


@pytest.mark.django_db
def test_enhanced_packet_pdf_blacks_regions_when_anonymous(
    packets: list[ExamPacket], course: Course
) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    data = services.packet_enhanced_pdf(packet=packet)
    assert data.startswith(b"%PDF")
    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[0]
        img = page.render(scale=1.0).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    px = cast("tuple[int, int, int]", img.getpixel((int(0.35 * w), int(0.14 * h))))
    assert _is_black(px)


@pytest.mark.django_db
def test_packet_pdf_cache_keys_vary_with_anonymous_flag(
    packets: list[ExamPacket], course: Course
) -> None:
    packet = packets[0]
    revision = packet.template.current_revision
    assert revision is not None
    key_plain_off = services._packet_pdf_cache_key(
        packet=packet, revision_pk=revision.pk, variant="plain"
    )
    _set_anonymous(course, True)
    packet.refresh_from_db()
    key_plain_on = services._packet_pdf_cache_key(
        packet=packet, revision_pk=revision.pk, variant="plain"
    )
    key_enhance_on = services._packet_pdf_cache_key(
        packet=packet, revision_pk=revision.pk, variant="enhance"
    )
    assert key_plain_off != key_plain_on
    assert key_plain_on != key_enhance_on


# --- OCR suggestion endpoint ------------------------------------------------


def _stub_ocr(monkeypatch: pytest.MonkeyPatch, texts: list[str]) -> None:
    def fake_recognize(pngs: list[bytes], *, tag: str = "identity") -> list[dict[str, Any]]:
        if tag == "template-noise":
            return [{"text": "", "confidence": 0.9, "lines": []} for _ in pngs]
        assert len(pngs) == len(texts)
        return [{"text": t, "confidence": 0.9, "lines": []} for t in texts]

    monkeypatch.setattr(ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(ocr, "engine_version", lambda: "stub-1.0")


def _run_ocr(packet: ExamPacket) -> None:
    job, _ = create_job(kind=services.KIND_OCR_MATCH, actor=None, course=packet.assignment.course)
    item = JobItem.objects.get(job=job, key=str(packet.pk))
    services.ocr_match_packet(item, job)


@pytest.mark.django_db
def test_suggestion_endpoint_blanks_read_text_when_anonymous(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)

    _set_anonymous(course, True)
    base = f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
    resp = client.get(f"{base}/exam-packets/{packet.pk}/match-suggestion/")
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["reads"], "expected OCR reads"
    for read in body["reads"]:
        assert read["raw_text"] == ""
        assert read["normalized_text"] == ""
    # The aggregate suggestion still carries match evidence.
    assert body["suggestion"]["status"] == "suggested"


@pytest.mark.django_db
def test_suggestion_endpoint_keeps_read_text_when_not_anonymous(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    packet = packets[0]
    _stub_ocr(monkeypatch, ["Alice A", "00123"])
    _run_ocr(packet)

    base = f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
    resp = client.get(f"{base}/exam-packets/{packet.pk}/match-suggestion/")
    assert resp.status_code == 200, resp.content
    body = resp.json()
    texts = {r["kind"]: r["raw_text"] for r in body["reads"]}
    assert texts.get("name") == "Alice A"
    assert texts.get("id") == "00123"
