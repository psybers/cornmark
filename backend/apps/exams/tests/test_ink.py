"""Student-ink enhancement tests: ink_core mask, render plumbing, API.

Synthetic page pairs only for the unit tests — a "template" page of
printed rows/boxes plus a "scan" with added handwriting strokes,
lighting gradient, and noise, mirroring the real failure modes
(margin ink must be caught; print and gradients must not be tinted).
"""

import io
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from PIL import Image, ImageDraw
from pypdf import PdfReader

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.exams import ink_core, services
from apps.exams.models import ExamPacket, ExamTemplate
from apps.exams.render import (
    extract_crops,
    render_enhanced_pdf,
    render_page_png,
)
from apps.jobs.models import JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import Assignment, LmsConnection

W, H = 700, 900


def _printed_page(seed: int = 7) -> Image.Image:
    """Template-like page: text rows, boxed answer areas, sparse ink."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(80, H - 80, 52):
        x = 60
        while x < W - 140:
            wdt = int(rng.integers(14, 58))
            draw.rectangle([x, y, x + wdt, y + 13], fill=(0, 0, 0))
            x += wdt + int(rng.integers(8, 22))
    for by in (240, 420, 600):
        draw.rectangle([80, by, W - 80, by + 70], outline=(0, 0, 0), width=2)
    return img


def _handwriting(img: Image.Image, seed: int = 5, count: int = 120) -> Image.Image:
    """Dark pen-like strokes across blank areas, boxes, and margins."""
    rng = np.random.default_rng(seed)
    out = img.copy()
    draw = ImageDraw.Draw(out)
    for _ in range(count):
        x0, y0 = int(rng.integers(0, W - 40)), int(rng.integers(0, H - 40))
        draw.line(
            [
                (x0, y0),
                (x0 + int(rng.integers(10, 50)), y0 + int(rng.integers(-15, 15))),
            ],
            fill=(25, 25, 25),
            width=2,
        )
    return out


def _gradient(img: Image.Image, amount: float = 25.0) -> Image.Image:
    """Smooth left-to-right lighting falloff (brighter on the left)."""
    arr = np.asarray(img).astype(np.float32)
    grad = np.linspace(0.0, amount, img.width, dtype=np.float32)[None, :, None]
    return Image.fromarray(np.clip(arr - grad, 0, 255).astype(np.uint8))


@pytest.fixture(scope="module")
def template() -> Image.Image:
    return _printed_page()


@pytest.fixture(scope="module")
def scan(template: Image.Image) -> Image.Image:
    return _gradient(_handwriting(template))


# --- ink_core unit tests ---------------------------------------------------


def test_mask_covers_strokes_and_margin_ink(template: Image.Image, scan: Image.Image) -> None:
    mask = ink_core.ink_mask(scan, template)
    assert mask is not None
    assert mask.sum() > 500
    # Fraction stays small — print must not be swept into the mask.
    assert mask.mean() < ink_core._MAX_INK_FRACTION


def test_enhance_tints_ink_and_preserves_print(template: Image.Image, scan: Image.Image) -> None:
    enhanced = ink_core.enhance_ink(scan, template)
    assert enhanced is not None
    assert enhanced.size == scan.size
    diff = np.abs(np.asarray(scan).astype(np.int16) - np.asarray(enhanced).astype(np.int16)).sum(
        axis=2
    )
    changed = diff > 30
    assert changed.sum() > 200
    # Changed pixels lean red (R channel dominates G/B).
    px = np.asarray(enhanced)[changed]
    assert (px[:, 0].astype(int) > px[:, 1].astype(int) + 30).mean() > 0.8
    # Most of the page is untouched: many clean white pixels are
    # byte-identical, and changed pixels stay a small fraction.
    scan_arr = np.asarray(scan)
    unchanged_white = ((diff == 0) & (scan_arr.min(axis=2) > 200)).sum()
    assert unchanged_white > 100_000
    assert changed.mean() < ink_core._MAX_INK_FRACTION


def test_gradient_and_noise_alone_produce_no_enhancement(
    template: Image.Image,
) -> None:
    noisy = _gradient(template, amount=20.0)
    rng = np.random.default_rng(3)
    arr = np.asarray(noisy).astype(np.int16)
    salt = rng.random(arr.shape[:2]) < 0.0005
    arr[salt] = 0
    noisy = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    assert ink_core.enhance_ink(noisy, template) is None


def test_pure_template_scan_has_no_student_ink(template: Image.Image) -> None:
    degraded = _gradient(template, amount=15.0)
    assert ink_core.enhance_ink(degraded, template) is None


def test_unrelated_page_refused(template: Image.Image) -> None:
    """A different printed page must not be tinted — coverage guard."""
    other = _printed_page(seed=99)
    draw = ImageDraw.Draw(other)
    # Large dark regions make scan↔template difference coverage blow
    # past the guard — this must be refused, not tinted.
    draw.rectangle([0, 0, W, 200], fill=(0, 0, 0))
    draw.rectangle([0, 300, W // 2, 700], fill=(0, 0, 0))
    draw.rectangle([W // 2, 500, W, H], fill=(0, 0, 0))
    assert ink_core.enhance_ink(other, template) is None


def test_dark_inverted_scan_refused(template: Image.Image) -> None:
    dark = Image.new("RGB", (W, H), (30, 30, 30))
    assert ink_core.enhance_ink(dark, template) is None


def _bubble_page() -> tuple[Image.Image, Image.Image]:
    """Template with printed bubble rings; scan fills one bubble solid.

    Mirrors the real Exam-1 MC layout: ~18 px printed rings whose
    interiors are template paper. A filled bubble's dark interior sits
    entirely within a few px of the printed ring — inside the printed
    exclusion band — so it must be rescued by the enclosure/density
    tests rather than the plain dilation mask.
    """
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(80, 200, 40):
        draw.rectangle([60, y, 320, y + 12], fill=(0, 0, 0))
    centers = [(200 + i * 90, 320) for i in range(4)]
    for cx, cy in centers:
        draw.ellipse([cx - 9, cy - 9, cx + 9, cy + 9], outline=(0, 0, 0), width=2)
    scan = img.copy()
    sd = ImageDraw.Draw(scan)
    # Student fills the second bubble nearly edge-to-edge.
    sd.ellipse(
        [centers[1][0] - 8, centers[1][1] - 8, centers[1][0] + 8, centers[1][1] + 8],
        fill=(20, 20, 20),
    )
    return img, scan


def test_filled_bubble_inside_print_band_is_ink() -> None:
    """Dark fill enclosed by a printed ring survives the exclude band."""
    template, scan = _bubble_page()
    mask = ink_core.ink_mask(scan, template)
    assert mask is not None
    # The filled interior must be in the mask...
    x0, y0 = 200 + 90 - 8, 320 - 8
    interior = mask[y0 : y0 + 16, x0 : x0 + 16]
    assert interior.sum() > 30
    # ...while the unfilled bubbles contribute essentially nothing.
    for i in (0, 2, 3):
        cx = 200 + i * 90
        empty = mask[320 - 8 : 320 + 8, cx - 8 : cx + 8]
        assert empty.sum() < 10


def test_enhance_tints_filled_bubble() -> None:
    template, scan = _bubble_page()
    enhanced = ink_core.enhance_ink(scan, template)
    assert enhanced is not None
    cx, cy = 200 + 90, 320
    region = np.asarray(enhanced)[cy - 6 : cy + 6, cx - 6 : cx + 6]
    px = region.reshape(-1, 3).astype(int)
    reddish = ((px[:, 0] > px[:, 1] + 30) & (px[:, 0] > 80)).mean()
    assert reddish > 0.3


def test_shifted_print_still_refused() -> None:
    """A 1 px scan↔template shift leaves only fringe — no rescue."""
    template, _scan = _bubble_page()
    shifted = template.copy()
    shifted.paste(template.crop((1, 0, W, H)), (0, 0))
    shifted.paste(template.crop((0, 0, 1, H)), (W - 1, 0))
    assert ink_core.enhance_ink(shifted, template) is None


# --- render sandbox plumbing ----------------------------------------------


def _image_pdf(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=150.0)
    return buf.getvalue()


def test_extract_crops_with_ink_returns_both_variants(template: Image.Image) -> None:
    scan_img = _handwriting(template)
    template_pdf = _image_pdf(template)
    scan_pdf = _image_pdf(scan_img)
    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": [0.05, 0.05, 0.9, 0.9]}]
    crops = extract_crops(
        scan_pdf,
        page_index=0,
        regions=regions,
        align_pdf=template_pdf,
        align_page=0,
        with_ink=True,
    )
    assert len(crops) == 1
    assert crops[0]["ink_png"] is not None
    assert crops[0]["ink_png"] != crops[0]["png"]
    # Without with_ink the dict carries no ink variant.
    plain = extract_crops(scan_pdf, page_index=0, regions=regions)
    assert plain[0]["ink_png"] is None


def test_extract_crops_ink_requires_template(template: Image.Image) -> None:
    """No align_pdf → no template reference → ink_png stays None."""
    scan_pdf = _image_pdf(_handwriting(template))
    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": [0.05, 0.05, 0.9, 0.9]}]
    crops = extract_crops(scan_pdf, page_index=0, regions=regions, with_ink=True)
    assert crops[0]["ink_png"] is None


def test_render_page_png_ink_enhance(template: Image.Image) -> None:
    template_pdf = _image_pdf(template)
    scan_pdf = _image_pdf(_handwriting(template))
    plain = render_page_png(scan_pdf, 0, align_pdf=template_pdf, align_page=0)
    enhanced = render_page_png(scan_pdf, 0, align_pdf=template_pdf, align_page=0, ink="enhance")
    assert enhanced.startswith(b"\x89PNG")
    assert enhanced != plain
    # ink="enhance" without a template reference falls back to plain.
    fallback = render_page_png(scan_pdf, 0, ink="enhance")
    plain_noalign = render_page_png(scan_pdf, 0)
    assert fallback == plain_noalign


def test_render_enhanced_pdf(template: Image.Image) -> None:
    template_pdf = _image_pdf(template)
    scan_pdf = _image_pdf(_handwriting(template))
    out = render_enhanced_pdf(scan_pdf, page_count=1, align_pdf=template_pdf)
    assert out.startswith(b"%PDF")
    # One-page image PDF; pypdf can still read it back.
    assert len(PdfReader(io.BytesIO(out)).pages) == 1
    # No template reference → still a valid (plain) PDF.
    plain = render_enhanced_pdf(scan_pdf, page_count=1)
    assert plain.startswith(b"%PDF")


# --- API: fixtures ---------------------------------------------------------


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


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _scan_pdf_with_ink() -> bytes:
    """3-page 'scan' = template page renders + handwriting on page 0.

    Page images come from the real template PDF so scan↔template
    alignment is essentially exact and the only difference is the
    added strokes — the ideal case for ink enhancement.
    """
    pages = []
    for i in range(3):
        png = render_page_png(EXAM_PDF_3PAGE, i)
        img = Image.open(io.BytesIO(png)).convert("RGB")
        if i == 0:
            draw = ImageDraw.Draw(img)
            rng = np.random.default_rng(11)
            for _ in range(60):
                x0 = int(rng.integers(20, img.width - 120))
                y0 = int(rng.integers(20, img.height - 120))
                draw.line(
                    [
                        (x0, y0),
                        (
                            x0 + int(rng.integers(30, 160)),
                            y0 + int(rng.integers(-40, 40)),
                        ),
                    ],
                    fill=(30, 30, 30),
                    width=3,
                )
        pages.append(img)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=150.0)
    return buf.getvalue()


@pytest.fixture
def packet_setup(
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
) -> tuple[ExamTemplate, ExamPacket]:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[
            {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]},
            {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]},
        ],
    )
    tpl.refresh_from_db()
    scan_pdf = _scan_pdf_with_ink()
    batch, created = services.create_scan_batch(
        template=tpl, actor=instructor, pdf_bytes=scan_pdf, filename="scan.pdf"
    )
    assert created
    job, _ = create_job(kind=services.KIND_BATCH_SPLIT, actor=None, course=course)
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    packet = ExamPacket.objects.get(batch=batch, packet_index=0)
    return tpl, packet


def _base(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"


def _reddish_fraction(png: bytes) -> float:
    img = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    reddish = (img[:, :, 0] > img[:, :, 1] + 40) & (img[:, :, 0] > 80)
    return float(reddish.mean())


@pytest.mark.django_db
def test_packet_page_render_ink_param(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
) -> None:
    _tpl, packet = packet_setup
    client.force_login(instructor)
    url = f"{_base(course, assignment)}/exam-packets/{packet.pk}/pages/0/render/"

    plain = client.get(url)
    assert plain.status_code == 200
    assert plain["Content-Type"] == "image/png"

    enhanced = client.get(url + "?ink=enhance")
    assert enhanced.status_code == 200
    assert enhanced.content != plain.content
    assert _reddish_fraction(enhanced.content) > 0.0005

    # Cached: a second request serves the stored bytes without re-render.
    again = client.get(url + "?ink=enhance")
    assert again.content == enhanced.content
    page_cache = list(private_root.rglob("packet-pages/**/*.png"))
    assert page_cache, "expected content-addressed page render cache entries"

    bad = client.get(url + "?ink=bogus")
    assert bad.status_code == 400


@pytest.mark.django_db
def test_batch_page_render_ink_param(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
) -> None:
    _tpl, packet = packet_setup
    client.force_login(instructor)
    batch_id = packet.batch_id
    url = f"{_base(course, assignment)}/exam-batches/{batch_id}/pages/0/render/"
    plain = client.get(url)
    assert plain.status_code == 200
    enhanced = client.get(url + "?ink=enhance")
    assert enhanced.status_code == 200
    assert _reddish_fraction(enhanced.content) > 0.0005


@pytest.mark.django_db
def test_packet_crops_ink_param(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
) -> None:
    import base64 as _b64

    _tpl, packet = packet_setup
    client.force_login(instructor)
    url = f"{_base(course, assignment)}/exam-packets/{packet.pk}/crops/"

    plain = client.get(url)
    assert plain.status_code == 200
    plain_crops = plain.json()["crops"]
    assert len(plain_crops) == 2

    enhanced = client.get(url + "?ink=enhance")
    assert enhanced.status_code == 200
    enhanced_crops = enhanced.json()["crops"]
    assert len(enhanced_crops) == 2
    # Both variants are cached under packet-crops/ (plain + enhanced
    # keys coexist; exact tint coverage is unit-tested above).
    crop_keys = list(private_root.rglob("packet-crops/**/*.png"))
    assert len(crop_keys) >= 4
    # Served bytes are valid PNGs in both modes.
    for crop in enhanced_crops:
        assert _b64.b64decode(crop["image"]).startswith(b"\x89PNG")

    bad = client.get(url + "?ink=bogus")
    assert bad.status_code == 400


@pytest.mark.django_db
def test_packet_file_ink_enhance_pdf(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
) -> None:
    """?ink=enhance on the packet file endpoint serves an enhanced PDF."""
    _tpl, packet = packet_setup
    client.force_login(instructor)
    url = f"{_base(course, assignment)}/exam-packets/{packet.pk}/file/"

    plain = client.get(url)
    assert plain.status_code == 200
    assert plain["Content-Type"] == "application/pdf"
    assert plain.content.startswith(b"%PDF")

    enhanced = client.get(url + "?ink=enhance")
    assert enhanced.status_code == 200
    assert enhanced["Content-Type"] == "application/pdf"
    assert enhanced.content.startswith(b"%PDF")
    assert enhanced.content != plain.content
    # Same page count as the original packet.
    assert len(PdfReader(io.BytesIO(enhanced.content)).pages) == len(packet.page_map)

    bad = client.get(url + "?ink=bogus")
    assert bad.status_code == 400


@pytest.mark.django_db
def test_crop_preview_ink_both(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
) -> None:
    tpl, _packet = packet_setup
    client.force_login(instructor)
    rev = tpl.current_revision
    assert rev is not None
    url = f"{_base(course, assignment)}/exam-template/revisions/{rev.pk}/preview-crops/"
    scan_pdf = _scan_pdf_with_ink()
    upload = SimpleUploadedFile("scan.pdf", scan_pdf, content_type="application/pdf")
    resp = client.post(
        url,
        data={"file": upload, "page": "0", "ink": "both"},
    )
    assert resp.status_code == 200, resp.content
    crops = resp.json()["crops"]
    assert len(crops) == 2
    for crop in crops:
        assert crop["image"].startswith("data:image/png;base64,")
        if "image_enhanced" in crop:
            assert crop["image_enhanced"].startswith("data:image/png;base64,")

    bad = client.post(
        url,
        data={
            "file": SimpleUploadedFile("scan.pdf", scan_pdf, content_type="application/pdf"),
            "ink": "bogus",
        },
    )
    assert bad.status_code == 400


@pytest.mark.django_db
def test_workspace_packet_fields(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
) -> None:
    """Grading workspace exposes packet_id/page_count for the toggle."""
    from apps.lms.models import Enrollment, Student, Submission, SubmissionVersion

    _tpl, packet = packet_setup
    client.force_login(instructor)
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://ink")
    student = Student.objects.create(connection=conn, provider_user_id="u1", name="Sam")
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(
        assignment=assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    version = SubmissionVersion.objects.create(
        submission=sub,
        attempt=1,
        source_type="uploaded_exam",
        exam_packet=packet,
        provider_submission_id="p-ink",
    )
    url = f"{_base(course, assignment)}/grading/versions/{version.pk}/workspace/"
    resp = client.get(url)
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["packet_id"] == packet.pk
    assert body["packet_page_count"] == len(packet.page_map)
