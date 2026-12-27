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
from apps.exams.models import ExamPacket, ExamTemplate, ScanBatch, TemplateVersion
from apps.jobs.models import JobItem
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


# --- fail-closed when no current revision ------------------------------------


def _clear_revisions(template: Any) -> None:
    ExamTemplate.objects.filter(pk=template.pk).update(current_revision=None)
    TemplateVersion.objects.filter(template=template).update(current_revision=None)


@pytest.mark.django_db
def test_packet_page_png_fail_closed_without_revision(
    packets: list[ExamPacket], course: Course, template: Any
) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    _clear_revisions(template)
    packet = ExamPacket.objects.select_related(
        "version__current_revision",
        "batch__version__current_revision",
        "template__current_revision",
        "assignment__course",
    ).get(pk=packet.pk)
    png = services.cached_packet_page_png(packet=packet, page=0, ink="")
    img = _png_image(png)
    # No trustworthy marked regions → the whole page is blacked out.
    assert bool(np.all(np.asarray(img) < 16))


@pytest.mark.django_db
def test_batch_page_png_fail_closed_without_revision(
    batch: Any, course: Course, template: Any
) -> None:
    _set_anonymous(course, True)
    _clear_revisions(template)
    batch = ScanBatch.objects.select_related(
        "template__current_revision", "version__current_revision", "template__assignment__course"
    ).get(pk=batch.pk)
    png = services.cached_batch_page_png(batch=batch, page=0, ink="")
    img = _png_image(png)
    assert bool(np.all(np.asarray(img) < 16))


@pytest.mark.django_db
def test_redacted_packet_pdf_fail_closed_without_revision(
    packets: list[ExamPacket], course: Course, template: Any
) -> None:
    packet = packets[0]
    _set_anonymous(course, True)
    _clear_revisions(template)
    packet = ExamPacket.objects.select_related(
        "version__current_revision",
        "batch__version__current_revision",
        "template__current_revision",
        "assignment__course",
    ).get(pk=packet.pk)
    data = services.packet_redacted_pdf(packet=packet)
    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[0].render(scale=1.0).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    px = cast("tuple[int, int, int]", img.getpixel((int(0.5 * w), int(0.5 * h))))
    assert _is_black(px)


# --- batch page-order remap ----------------------------------------------------


@pytest.mark.django_db
def test_batch_page_align_uses_page_order_under_anonymous(batch: Any, course: Course) -> None:
    """A permuted page_order must move redaction to the right template page."""
    _set_anonymous(course, True)
    # Swap batch pages 0 and 1: batch page 1 now sits at order position 0,
    # which maps onto template page 0 — the page carrying the regions.
    batch.page_order = [1, 0, 2, 4, 3, 5]
    batch.save(update_fields=["page_order"])
    _revision_pk, align_page, needed = services._batch_page_align(batch, 1, "", anon=True)
    assert needed and align_page == 0
    _revision_pk, align_page, needed = services._batch_page_align(batch, 0, "", anon=True)
    assert needed and align_page == 1
    # Without anonymous grading a plain render never aligns.
    _revision_pk, _align_page, needed = services._batch_page_align(batch, 1, "", anon=False)
    assert not needed


@pytest.mark.django_db
def test_batch_page_align_ignored_page_fails_closed_under_anonymous(
    batch: Any, course: Course
) -> None:
    """An ignored source page has no template-page mapping; anonymous
    rendering must treat it as unmapped and fail closed rather than risk
    identity exposure."""
    _set_anonymous(course, True)
    batch.ignored_pages = [1]
    batch.save(update_fields=["ignored_pages"])
    _revision_pk, _align_page, needed = services._batch_page_align(batch, 1, "", anon=True)
    assert not needed
    _revision_pk, align_page, needed = services._batch_page_align(batch, 0, "", anon=True)
    assert needed and align_page == 0


# --- submission-file download (grading workspace default PDF) ------------------


def _exam_submission_file(
    packet: ExamPacket, assignment: Assignment, student: Student
) -> SubmissionFile:
    """Mirror matching._create_version_and_file's SubmissionFile row."""
    enrollment = Enrollment.objects.get(course=assignment.course, student=student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=packet,
        provider_submission_id=f"exam-packet-{packet.pk}-v1",
    )
    return SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id=f"exam-packet-{packet.pk}",
        filename=f"packet-{packet.batch_id}-{packet.packet_index}.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        object_key=packet.object_key,
        sha256=packet.sha256,
        page_count=len(packet.page_map),
        status=SubmissionFile.Status.IMPORTED,
    )


def _file_url(course: Course, submission_file: SubmissionFile) -> str:
    return f"/api/v1/courses/{course.pk}/submission-files/{submission_file.pk}/"


@pytest.mark.django_db
def test_submission_file_download_redacts_exam_packet_when_anonymous(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _set_anonymous(course, True)
    resp = client.get(_file_url(course, submission_file))
    assert resp.status_code == 200, resp.content
    data = b"".join(cast("Any", resp).streaming_content)
    assert data.startswith(b"%PDF")
    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[0].render(scale=1.0).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    px = cast("tuple[int, int, int]", img.getpixel((int(0.35 * w), int(0.14 * h))))
    assert _is_black(px)


@pytest.mark.django_db
def test_submission_file_download_raw_when_not_anonymous(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    packet = packets[0]
    submission_file = _exam_submission_file(packet, assignment, student_a)
    resp = client.get(_file_url(course, submission_file))
    assert resp.status_code == 200, resp.content
    data = b"".join(cast("Any", resp).streaming_content)
    assert data == default_store.open(packet.object_key).read()


@pytest.mark.django_db
def test_submission_file_download_404_when_packet_link_lost(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    student_a: Student,
) -> None:
    """SET_NULL exam_packet + anonymous grading → no safe variant → 404.

    A reordered-then-deleted packet orphans the SubmissionFile's raw
    scan bytes; serving them would leak identity, so the endpoint must
    fail closed rather than fall back to the stored object.
    """
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    enrollment = Enrollment.objects.get(course=course, student=student_a)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=None,
        provider_submission_id="orphaned-packet-file",
    )
    object_key = "orphaned-scan.pdf"
    default_store.put(object_key, EXAM_PDF_3PAGE)
    submission_file = SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id="orphaned-packet-file",
        filename="orphaned.pdf",
        content_type="application/pdf",
        size_bytes=len(EXAM_PDF_3PAGE),
        object_key=object_key,
        sha256="0" * 64,
        page_count=3,
        status=SubmissionFile.Status.IMPORTED,
    )
    _set_anonymous(course, True)
    assert client.get(_file_url(course, submission_file)).status_code == 404
    # With the toggle off the stored bytes are served as before.
    _set_anonymous(course, False)
    resp = client.get(_file_url(course, submission_file))
    assert resp.status_code == 200
    assert b"".join(cast("Any", resp).streaming_content) == EXAM_PDF_3PAGE


# --- staff page-text endpoint (A11Y-01, ADR 0066 non-pixel channel) ------------


def _page_text_url(course: Course, submission_file: SubmissionFile) -> str:
    return f"/api/v1/courses/{course.pk}/submission-files/{submission_file.pk}/page-text/"


def _complete_page_texts(submission_file: SubmissionFile) -> None:
    """Pre-populate a completed extraction so the endpoint serves stored
    text without dispatching the OCR pipeline — redaction is serve-time
    logic independent of how the text was recovered."""
    page_count = submission_file.page_count or 1
    SubmissionFile.objects.filter(pk=submission_file.pk).update(
        page_texts=[
            {"page": i + 1, "text": f"Recovered text of page {i + 1}", "source": "ocr"}
            for i in range(page_count)
        ],
        page_text_status=SubmissionFile.PageTextStatus.COMPLETE,
    )


def _staff_get(
    client: Client, course: Course, instructor: User, submission_file: SubmissionFile
) -> Any:
    CourseMember.objects.get_or_create(
        course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    client.force_login(instructor)
    resp = client.get(_page_text_url(course, submission_file))
    assert resp.status_code == 200, resp.content
    return resp.json()


@pytest.mark.django_db
def test_staff_page_text_redacts_identity_pages_when_anonymous(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
) -> None:
    """The template marks name/ID regions on page 0, so packet page 1's
    full-page extracted text — which would contain the handwritten
    identity — is blanked; other pages serve intact."""
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _complete_page_texts(submission_file)
    _set_anonymous(course, True)
    body = _staff_get(client, course, instructor, submission_file)
    by_page = {p["page"]: p for p in body["pages"]}
    assert by_page[1]["text"] == ""
    assert by_page[1]["source"] == "redacted"
    assert by_page[2]["text"] == "Recovered text of page 2"
    assert by_page[2]["source"] == "ocr"


@pytest.mark.django_db
def test_staff_page_text_intact_when_not_anonymous(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
) -> None:
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _complete_page_texts(submission_file)
    body = _staff_get(client, course, instructor, submission_file)
    assert all(p["source"] == "ocr" for p in body["pages"])
    assert body["pages"][0]["text"] == "Recovered text of page 1"


@pytest.mark.django_db
def test_staff_page_text_fail_closed_when_packet_link_lost(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    student_a: Student,
) -> None:
    """exam_packet is SET_NULL: with the packet gone there is no
    trustworthy region mapping, so every page redacts — the scan text
    may contain identity on any page."""
    enrollment = Enrollment.objects.get(course=course, student=student_a)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=None,
        provider_submission_id="orphaned-packet-text",
    )
    object_key = "orphaned-scan-text.pdf"
    default_store.put(object_key, EXAM_PDF_3PAGE)
    submission_file = SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id="orphaned-packet-text",
        filename="orphaned.pdf",
        content_type="application/pdf",
        size_bytes=len(EXAM_PDF_3PAGE),
        object_key=object_key,
        sha256="0" * 64,
        page_count=3,
        status=SubmissionFile.Status.IMPORTED,
    )
    _complete_page_texts(submission_file)
    _set_anonymous(course, True)
    body = _staff_get(client, course, instructor, submission_file)
    assert body["pages"], "expected redacted page entries, not an empty list"
    assert all(p["source"] == "redacted" and p["text"] == "" for p in body["pages"])


@pytest.mark.django_db
def test_staff_page_text_fail_closed_without_revision(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    template: Any,
) -> None:
    """No current template revision → no trustworthy marked regions →
    fail closed, same as the pixel renders."""
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _complete_page_texts(submission_file)
    _set_anonymous(course, True)
    _clear_revisions(template)
    body = _staff_get(client, course, instructor, submission_file)
    assert all(p["source"] == "redacted" and p["text"] == "" for p in body["pages"])


# --- malformed identity-region data fails closed (A11Y-01 review) ------------


def _set_regions(template: Any, regions: list[dict[str, Any]]) -> None:
    """Rewrite the current revision's regions JSON in place (test-only
    shortcut — production revisions are immutable, but corruption
    tolerance is exactly what is under test)."""
    version = TemplateVersion.objects.get(template=template)
    revision = version.current_revision
    assert revision is not None
    revision.regions = regions
    revision.save(update_fields=["regions"])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "malformed",
    [
        {"kind": "name", "rect": NAME_RECT},  # page key missing entirely
        {"kind": "name", "page": "0", "rect": NAME_RECT},  # string page
        {"kind": "name", "page": True, "rect": NAME_RECT},  # bool is an int subclass
        {"kind": "name", "page": 0.0, "rect": NAME_RECT},  # float page
        {"kind": "name", "page": 99, "rect": NAME_RECT},  # out of range
        {"kind": "name", "page": -1, "rect": NAME_RECT},  # negative page
    ],
)
def test_staff_page_text_fail_closed_malformed_region_page(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    template: Any,
    malformed: dict[str, Any],
) -> None:
    """Missing/non-integer/out-of-range identity-region pages previously
    fell through the int() coercion: a missing key became page 0 after
    +1, which never matches a 1-based page — so NO page was redacted and
    identity text leaked. Malformed data must redact everything."""
    _set_regions(template, [malformed])
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _complete_page_texts(submission_file)
    _set_anonymous(course, True)
    body = _staff_get(client, course, instructor, submission_file)
    assert body["pages"], "expected redacted page entries, not an empty list"
    assert all(p["source"] == "redacted" and p["text"] == "" for p in body["pages"])


@pytest.mark.django_db
def test_staff_page_text_wellformed_regions_still_redact_only_identity_pages(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
) -> None:
    """Control for the malformed-data tests: the well-formed fixture
    regions redact exactly the identity page and nothing else."""
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _complete_page_texts(submission_file)
    _set_anonymous(course, True)
    body = _staff_get(client, course, instructor, submission_file)
    by_page = {p["page"]: p for p in body["pages"]}
    assert by_page[1]["source"] == "redacted"
    assert by_page[2]["source"] == "ocr"
    assert by_page[3]["source"] == "ocr"


# --- packet rewrite invalidates extraction (A11Y-01 review blocker) ----------


@pytest.mark.django_db
def test_packet_rewrite_invalidates_completed_page_text(
    private_root: Any,
    instructor: User,
    assignment: Assignment,
    batch: Any,
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: Any,
) -> None:
    """Regression: a page-order correction rewrites packet bytes and
    re-points active submission files at them. The completed extraction
    described the OLD page order, so it must be dropped — serving it
    misaligned text with pages, and when the identity page moved its
    OCR text would surface on an unredacted page (ADR 0066)."""
    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    _complete_page_texts(submission_file)
    old_sha = submission_file.sha256
    # Move scan page 3 into packet 0's first position (boundary cross).
    services.reorder_batch_pages(batch=batch, actor=instructor, new_page_order=[3, 1, 2, 0, 4, 5])
    submission_file.refresh_from_db()
    assert submission_file.sha256 != old_sha, "file should be re-pointed at rewritten bytes"
    assert submission_file.page_texts == [], "stale extraction must be dropped"
    assert submission_file.page_text_status == SubmissionFile.PageTextStatus.NONE
    assert submission_file.page_text_dispatched_at is None
    # Re-extraction re-arms through the lazy path: the next document
    # read dispatches and (eager task) completes with text extracted
    # from the NEW bytes — never the stale pre-reorder content.
    sentinel = [
        {"page": i + 1, "text": f"fresh post-reorder page {i + 1}", "source": "embedded"}
        for i in range(3)
    ]
    monkeypatch.setattr("apps.lms.page_text.extract_page_texts", lambda data: sentinel)
    from apps.lms.page_text import page_text_document

    document = page_text_document(submission_file)
    assert document["status"] == SubmissionFile.PageTextStatus.COMPLETE
    assert [p["text"] for p in document["pages"]] == [s["text"] for s in sentinel]


@pytest.mark.django_db
def test_extract_and_store_drops_stale_write_when_packet_rewritten_midflight(
    private_root: Any,
    instructor: User,
    assignment: Assignment,
    batch: Any,
    packets: list[ExamPacket],
    student_a: Student,
    monkeypatch: Any,
) -> None:
    """Race regression: extraction reads the source bytes, then the
    packet is rewritten BEFORE the extraction write lands. The write
    must be provenance-conditional and dropped — otherwise text from
    the old page order persists against the new bytes."""
    from apps.lms import page_text as page_text_module

    submission_file = _exam_submission_file(packets[0], assignment, student_a)
    assert submission_file.page_text_status == SubmissionFile.PageTextStatus.NONE

    real_extract = page_text_module.extract_page_texts

    def extract_then_reorder(data: bytes) -> list[dict[str, Any]]:
        # The reorder lands mid-extraction: file row re-pointed and
        # extraction state reset before the write below completes.
        services.reorder_batch_pages(
            batch=batch, actor=instructor, new_page_order=[3, 1, 2, 0, 4, 5]
        )
        return [
            {"page": i + 1, "text": f"stale pre-reorder page {i + 1}", "source": "ocr"}
            for i in range(3)
        ]

    monkeypatch.setattr(page_text_module, "extract_page_texts", extract_then_reorder)
    page_text_module.extract_and_store(submission_file.pk)
    submission_file.refresh_from_db()
    assert submission_file.page_texts == [], "stale mid-flight write must be dropped"
    assert submission_file.page_text_status == SubmissionFile.PageTextStatus.NONE
    # And a subsequent extraction (no reorder this time) completes
    # normally — provenance matches again.
    monkeypatch.setattr(page_text_module, "extract_page_texts", real_extract)
    sentinel = [{"page": 1, "text": "post-reorder text", "source": "embedded"}]
    monkeypatch.setattr(page_text_module, "extract_page_texts", lambda data: sentinel)
    page_text_module.extract_and_store(submission_file.pk)
    submission_file.refresh_from_db()
    assert submission_file.page_text_status == SubmissionFile.PageTextStatus.COMPLETE
    assert submission_file.page_texts == sentinel
