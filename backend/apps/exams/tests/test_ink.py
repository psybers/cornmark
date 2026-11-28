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
from apps.exams import align_core, ink_core, render_core, services
from apps.exams.models import ExamPacket, ExamTemplate, TemplateVersion
from apps.exams.render import (
    RenderError,
    extract_crops,
    render_enhanced_pdf,
    render_page_png,
)
from apps.jobs.models import Job, JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import Assignment, LmsConnection
from apps.storage import default_store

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


def test_enhance_blank_template_refuses_foreign_print() -> None:
    """A mis-paired printed scan page must not be tinted on a blank template.

    With no printed reference the exclusion mask is empty, so the
    blank-template coverage cap is the only guard against tinting
    foreign print (e.g. after an instructor page reorder).
    """
    blank = Image.new("RGB", (W, H), (255, 255, 255))
    foreign_print = _printed_page(seed=99)
    assert ink_core.enhance_ink(foreign_print, blank) is None
    # Plausible student ink on the same blank template still enhances.
    assert ink_core.enhance_ink(_handwriting(blank, count=80), blank) is not None


def test_template_is_blank() -> None:
    assert ink_core.template_is_blank(Image.new("RGB", (W, H), (255, 255, 255)))
    assert not ink_core.template_is_blank(_printed_page())

    footer = Image.new("RGB", (W, H), (255, 255, 255))
    ImageDraw.Draw(footer).line([(100, 850), (600, 850)], fill=(0, 0, 0), width=1)
    assert not ink_core.template_is_blank(footer)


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


def test_masked_ink_image_isolates_student_marks(template: Image.Image, scan: Image.Image) -> None:
    """Masked variant keeps scan ink pixels and whites out everything else."""
    masked = ink_core.masked_ink_image(scan, template)
    assert masked is not None
    assert masked.size == scan.size
    mask = ink_core.ink_mask(scan, template)
    assert mask is not None
    arr = np.asarray(masked)
    # Outside the ink mask the image is pure white — no print, no paper.
    assert (arr[~mask] == 255).all()
    # Masked pixels keep the scan's dark stroke colors.
    assert arr[mask].mean() < 200


def test_masked_ink_image_refused_when_untrusted(template: Image.Image) -> None:
    """Same trust gates as ink_mask: unrelated/dark pages return None."""
    other = _printed_page(seed=99)
    draw = ImageDraw.Draw(other)
    draw.rectangle([0, 0, W, 200], fill=(0, 0, 0))
    draw.rectangle([0, 300, W // 2, 700], fill=(0, 0, 0))
    draw.rectangle([W // 2, 500, W, H], fill=(0, 0, 0))
    assert ink_core.masked_ink_image(other, template) is None
    assert ink_core.masked_ink_image(template, template) is None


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


def test_extract_crops_ink_enhances_blank_template() -> None:
    """Blank template pages have no print to align against, but student
    ink is still safe to tint because there is no printed content to
    protect."""
    blank = Image.new("RGB", (W, H), (255, 255, 255))
    template_pdf = _image_pdf(blank)
    scan_pdf = _image_pdf(_handwriting(blank, count=80))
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


def test_extract_crops_mask_enhances_blank_template() -> None:
    """Blank template pages waive the alignment-confidence gate for the
    mask too (ADR 0049 precedent): no print exists to contaminate, and
    ink_core's tighter blank-template coverage cap still applies."""
    blank = Image.new("RGB", (W, H), (255, 255, 255))
    template_pdf = _image_pdf(blank)
    scan_pdf = _image_pdf(_handwriting(blank, count=80))
    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": [0.05, 0.05, 0.9, 0.9]}]
    crops = extract_crops(
        scan_pdf,
        page_index=0,
        regions=regions,
        align_pdf=template_pdf,
        align_page=0,
        with_mask=True,
    )
    assert len(crops) == 1
    assert crops[0]["mask_png"] is not None


def test_extract_crops_with_mask_returns_masked_variant(template: Image.Image) -> None:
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
        with_mask=True,
    )
    assert len(crops) == 1
    assert crops[0]["mask_png"] is not None
    masked = np.asarray(Image.open(io.BytesIO(crops[0]["mask_png"])).convert("RGB"))
    # Student-ink-only crop: mostly white with sparse dark marks.
    assert (masked == 255).all(axis=2).mean() > 0.8
    assert (masked < 200).any()
    # Without with_mask the dict carries no masked variant.
    plain = extract_crops(scan_pdf, page_index=0, regions=regions)
    assert plain[0]["mask_png"] is None


def test_extract_crops_mask_requires_template(template: Image.Image) -> None:
    """No align_pdf → no template reference → mask_png stays None."""
    scan_pdf = _image_pdf(_handwriting(template))
    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": [0.05, 0.05, 0.9, 0.9]}]
    crops = extract_crops(scan_pdf, page_index=0, regions=regions, with_mask=True)
    assert crops[0]["mask_png"] is None


def test_trim_to_ink_crops_to_dark_pixels() -> None:
    """Ink bbox + pad; blank images pass through unchanged."""
    img = Image.new("RGB", (100, 50), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 20, 60, 30], fill=(0, 0, 0))
    trimmed = render_core._trim_to_ink(img)
    assert trimmed.size == (29, 19)  # 21x11 ink + 4px pad each side
    # Fully blank → unchanged (blankness is judged by coverage, not here).
    blank = Image.new("RGB", (100, 50), (255, 255, 255))
    assert render_core._trim_to_ink(blank).size == (100, 50)
    # Ink touching the edge clamps the pad at the image boundary.
    edge = Image.new("RGB", (30, 30), (255, 255, 255))
    ImageDraw.Draw(edge).point((0, 0), fill=(0, 0, 0))
    assert render_core._trim_to_ink(edge).size == (5, 5)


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


def test_render_page_png_ink_enhance_blank_template() -> None:
    blank = Image.new("RGB", (W, H), (255, 255, 255))
    template_pdf = _image_pdf(blank)
    scan_pdf = _image_pdf(_handwriting(blank, count=80))
    plain = render_page_png(scan_pdf, 0, align_pdf=template_pdf, align_page=0)
    enhanced = render_page_png(scan_pdf, 0, align_pdf=template_pdf, align_page=0, ink="enhance")
    assert enhanced != plain
    img = np.asarray(Image.open(io.BytesIO(enhanced)).convert("RGB")).astype(int)
    reddish = (img[:, :, 0] > img[:, :, 1] + 40) & (img[:, :, 0] > 80)
    assert reddish.mean() > 0.0005


def test_enhance_ink_confidence_gate() -> None:
    """Low-confidence estimates still gate printed templates only."""
    estimate = align_core.AlignmentEstimate(
        applied=False, angle_degrees=0.0, tx=0.0, ty=0.0, confidence=0.0
    )
    template = _printed_page()
    assert render_core._enhance_ink(_handwriting(template), template, estimate) is None

    blank = Image.new("RGB", (W, H), (255, 255, 255))
    assert render_core._enhance_ink(_handwriting(blank, count=80), blank, estimate) is not None
    # Foreign print on the blank-template path is refused by the
    # tighter blank-template coverage cap inside ``ink_core``.
    assert render_core._enhance_ink(_printed_page(seed=99), blank, estimate) is None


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


def _multi_page_pdf(images: list[Image.Image]) -> bytes:
    buf = io.BytesIO()
    images[0].save(buf, "PDF", save_all=True, append_images=images[1:], resolution=150.0)
    return buf.getvalue()


def test_render_enhanced_pdf_multiple_pages() -> None:
    """Multi-page scans assemble incrementally into a valid PDF.

    Regression coverage for the memory-bounded path: pages are encoded
    and merged one at a time rather than held as full-res bitmaps.
    """
    pages = [_printed_page(seed=s) for s in (11, 22, 33)]
    scan_pdf = _multi_page_pdf(pages)
    out = render_enhanced_pdf(scan_pdf, page_count=3)
    assert out.startswith(b"%PDF")
    assert len(PdfReader(io.BytesIO(out)).pages) == 3
    # page_count=0 falls back to the PDF's own page count.
    out_all = render_enhanced_pdf(scan_pdf, page_count=0)
    assert len(PdfReader(io.BytesIO(out_all)).pages) == 3
    # page_count smaller than the document truncates as before.
    out_one = render_enhanced_pdf(scan_pdf, page_count=1)
    assert len(PdfReader(io.BytesIO(out_one)).pages) == 1


def test_render_enhanced_pdf_aligned_multi_page() -> None:
    """Aligned multi-page path: 3-page scan against EXAM_PDF_3PAGE."""
    from apps.lms.fixtures import EXAM_PDF_3PAGE

    scan_pdf = _scan_pdf_with_ink()
    out = render_enhanced_pdf(scan_pdf, page_count=3, align_pdf=EXAM_PDF_3PAGE)
    assert out.startswith(b"%PDF")
    assert len(PdfReader(io.BytesIO(out)).pages) == 3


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


# --- ink warm job (exams.ink_warm) ------------------------------------------


def _ink_warm_items(course: Course) -> list[JobItem]:
    job = Job.objects.get(kind=services.KIND_INK_WARM, course=course)
    return list(JobItem.objects.filter(job=job).order_by("position"))


def _enhanced_cache_files(private_root: Path) -> list[Path]:
    return list(private_root.rglob("packet-enhanced/**/*.pdf"))


@pytest.mark.django_db
def test_split_enqueues_ink_warm_job(
    packet_setup: tuple[ExamTemplate, ExamPacket],
) -> None:
    """Splitting a batch queues one warm item per unwarmed packet."""
    _tpl, packet = packet_setup
    items = _ink_warm_items(packet.assignment.course)
    assert [int(i.key) for i in items] == [packet.pk]


@pytest.mark.django_db
def test_ink_warm_renders_and_caches_enhanced_pdf(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
) -> None:
    """The warm handler writes the exact cache entry the endpoint reads."""
    _tpl, packet = packet_setup
    item = _ink_warm_items(course)[0]
    services.warm_packet_ink_pdf(item, item.job)
    cached = _enhanced_cache_files(private_root)
    assert len(cached) == 1
    # The endpoint now serves the warmed bytes — proof the warm pass
    # used the same cache key (a drift would miss and re-render).
    client.force_login(instructor)
    url = f"{_base(course, assignment)}/exam-packets/{packet.pk}/file/?ink=enhance"
    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.content == cached[0].read_bytes()


@pytest.mark.django_db
def test_ink_warm_rerun_skips_cached(
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-running the warm item serves the cache — no re-render."""
    _tpl, packet = packet_setup
    item = _ink_warm_items(packet.assignment.course)[0]
    services.warm_packet_ink_pdf(item, item.job)
    assert len(_enhanced_cache_files(private_root)) == 1
    monkeypatch.setattr(
        "apps.exams.services.render_enhanced_pdf",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-rendered")),
    )
    services.warm_packet_ink_pdf(item, item.job)  # cache hit: must not raise


def _scan_pdf_pages(count: int) -> bytes:
    """``count``-page scan of template pages, each with unique strokes.

    Pages cycle through the 3-page template but carry seed-unique
    handwriting so every packet's bytes differ — tests can tell
    packets apart by content.
    """
    pages = []
    for i in range(count):
        png = render_page_png(EXAM_PDF_3PAGE, i % 3)
        img = Image.open(io.BytesIO(png)).convert("RGB")
        draw = ImageDraw.Draw(img)
        rng = np.random.default_rng(1000 + i)
        for _ in range(20):
            x0 = int(rng.integers(20, img.width - 120))
            y0 = int(rng.integers(20, img.height - 120))
            draw.line(
                [
                    (x0, y0),
                    (x0 + int(rng.integers(30, 160)), y0 + int(rng.integers(-40, 40))),
                ],
                fill=(30, 30, 30),
                width=3,
            )
        pages.append(img)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=150.0)
    return buf.getvalue()


@pytest.mark.django_db
def test_ink_warm_packet_failure_is_isolated(
    private_root: Path,
    instructor: User,
    course: Course,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One packet's RenderError fails only its item; siblings still warm."""
    tpl, _first = packet_setup
    batch2, created = services.create_scan_batch(
        template=tpl, actor=instructor, pdf_bytes=_scan_pdf_pages(6), filename="scan2.pdf"
    )
    assert created
    job = services.enqueue_batch_split(batch2, actor=instructor)
    split_item = JobItem.objects.get(job=job, key=str(batch2.pk))
    services.split_scan_batch(split_item, job)
    packets = list(ExamPacket.objects.filter(batch=batch2).order_by("packet_index"))
    assert len(packets) == 2

    bad_packet = packets[1]
    bad_bytes = default_store.open(bad_packet.object_key).read()
    real_render = render_enhanced_pdf

    def flaky(pdf_bytes: bytes, **kwargs: Any) -> bytes:
        if pdf_bytes == bad_bytes:
            raise RenderError("synthetic render failure")
        return real_render(pdf_bytes, **kwargs)

    monkeypatch.setattr("apps.exams.services.render_enhanced_pdf", flaky)
    warm_items = _ink_warm_items(course)
    assert len(warm_items) == 3  # first packet + two new ones
    for item in warm_items:
        if int(item.key) == bad_packet.pk:
            with pytest.raises(RenderError):
                services.warm_packet_ink_pdf(item, item.job)
        else:
            services.warm_packet_ink_pdf(item, item.job)
    # The good packets' cache entries exist; the failed one does not.
    revision = tpl.current_revision
    assert revision is not None
    good_keys = {
        services._packet_pdf_cache_key(packet=p, revision_pk=revision.pk, variant="enhance")
        for p in ExamPacket.objects.exclude(pk=bad_packet.pk)
    }
    bad_key = services._packet_pdf_cache_key(
        packet=bad_packet, revision_pk=revision.pk, variant="enhance"
    )
    assert all(default_store.exists(k) for k in good_keys)
    assert not default_store.exists(bad_key)


@pytest.mark.django_db
def test_ink_warm_skips_packets_without_revision(
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
) -> None:
    """No current revision → no alignment reference → warming is skipped.

    Without ``align_pdf`` the sandbox's ``_enhance_ink`` returns ``None``
    for every page, so the "enhanced" PDF would be a plain raster
    re-encode with no student-ink signal — pointless to pre-render.
    """
    tpl, packet = packet_setup
    ExamTemplate.objects.filter(pk=tpl.pk).update(current_revision=None)
    TemplateVersion.objects.filter(template=tpl).update(current_revision=None)
    item = _ink_warm_items(packet.assignment.course)[0]
    services.warm_packet_ink_pdf(item, item.job)  # returns early, no raise
    assert _enhanced_cache_files(private_root) == []
    assert packet.pk not in services._packets_needing_ink_warm(packet.assignment.course)


# --- page render warm job (exams.page_warm) ----------------------------------
#
# Page thumbnails (batch strip + packet cards) hit the same render
# sandbox per page per ink variant; ``exams.page_warm`` pre-renders
# both variants through the same ``services.cached_*_page_png`` helpers
# the endpoints use, so warmed entries are exactly what first view reads.


def _page_warm_items(course: Course) -> list[JobItem]:
    job = Job.objects.get(kind=services.KIND_PAGE_WARM, course=course)
    return list(JobItem.objects.filter(job=job).order_by("position"))


def _page_cache_files(private_root: Path) -> list[Path]:
    return list(private_root.rglob("packet-pages/**/*.png")) + list(
        private_root.rglob("batch-pages/**/*.png")
    )


@pytest.mark.django_db
def test_split_enqueues_page_warm_job(
    packet_setup: tuple[ExamTemplate, ExamPacket],
) -> None:
    """Splitting a batch queues one warm item per unwarmed batch+packet."""
    _tpl, packet = packet_setup
    items = _page_warm_items(packet.assignment.course)
    assert {i.key for i in items} == {
        f"batch:{packet.batch_id}",
        f"packet:{packet.pk}",
    }


@pytest.mark.django_db
def test_page_warm_renders_and_caches(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The warm handler writes the exact cache entries the endpoints read."""
    _tpl, packet = packet_setup
    for item in _page_warm_items(course):
        services.warm_scan_pages(item, item.job)
    # 3-page batch + 3-page packet, plain + enhance each → 6 files/prefix.
    assert len(list(private_root.rglob("packet-pages/**/*.png"))) == 6
    assert len(list(private_root.rglob("batch-pages/**/*.png"))) == 6

    # Endpoints now serve the warmed bytes without re-rendering — a
    # key/produce drift between warm and serve would miss and raise.
    monkeypatch.setattr(
        "apps.exams.services.render_page_png",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-rendered")),
    )
    client.force_login(instructor)
    base = _base(course, assignment)
    for url in (
        f"{base}/exam-packets/{packet.pk}/pages/0/render/",
        f"{base}/exam-packets/{packet.pk}/pages/0/render/?ink=enhance",
        f"{base}/exam-batches/{packet.batch_id}/pages/0/render/",
        f"{base}/exam-batches/{packet.batch_id}/pages/0/render/?ink=enhance",
    ):
        resp = client.get(url)
        assert resp.status_code == 200, url
        assert resp.content.startswith(b"\x89PNG")


@pytest.mark.django_db
def test_page_warm_rerun_skips_cached(
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-running warm items serves the cache — no re-render."""
    _tpl, packet = packet_setup
    items = _page_warm_items(packet.assignment.course)
    for item in items:
        services.warm_scan_pages(item, item.job)
    assert len(_page_cache_files(private_root)) == 12
    monkeypatch.setattr(
        "apps.exams.services.render_page_png",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-rendered")),
    )
    for item in items:
        services.warm_scan_pages(item, item.job)  # cache hits: must not raise


@pytest.mark.django_db
def test_page_warm_failure_is_isolated(
    private_root: Path,
    instructor: User,
    course: Course,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One packet's RenderError fails only its item; siblings still warm."""
    tpl, _first = packet_setup
    batch2, created = services.create_scan_batch(
        template=tpl, actor=instructor, pdf_bytes=_scan_pdf_pages(6), filename="scan2.pdf"
    )
    assert created
    job = services.enqueue_batch_split(batch2, actor=instructor)
    split_item = JobItem.objects.get(job=job, key=str(batch2.pk))
    services.split_scan_batch(split_item, job)
    packets = list(ExamPacket.objects.filter(batch=batch2).order_by("packet_index"))
    assert len(packets) == 2

    bad_packet = packets[1]
    bad_bytes = default_store.open(bad_packet.object_key).read()
    real_render = render_page_png

    def flaky(pdf_bytes: bytes, *args: Any, **kwargs: Any) -> bytes:
        if pdf_bytes == bad_bytes:
            raise RenderError("synthetic render failure")
        return real_render(pdf_bytes, *args, **kwargs)

    monkeypatch.setattr("apps.exams.services.render_page_png", flaky)
    warm_items = _page_warm_items(course)
    # The first split's job is still active, so batch2's enqueue deduped
    # onto it and appended its missing batch/packet items — batch1 and
    # packet1 items remain because nothing ran them yet.
    assert {i.key for i in warm_items} == {
        f"batch:{_first.batch_id}",
        f"packet:{_first.pk}",
        f"batch:{batch2.pk}",
        *(f"packet:{p.pk}" for p in packets),
    }
    for item in warm_items:
        if item.key == f"packet:{bad_packet.pk}":
            with pytest.raises(RenderError):
                services.warm_scan_pages(item, item.job)
        else:
            services.warm_scan_pages(item, item.job)
    # The good packet's page entries exist; the failed packet's do not.
    good_key = services._packet_page_key(packet=packets[0], page=0, ink="")
    bad_key = services._packet_page_key(packet=bad_packet, page=0, ink="")
    assert default_store.exists(good_key)
    assert not default_store.exists(bad_key)


@pytest.mark.django_db
def test_page_warm_without_revision_warms_plain_only(
    packet_setup: tuple[ExamTemplate, ExamPacket],
    private_root: Path,
) -> None:
    """No current revision → enhance variant is meaningless → plain only.

    Packet pages still render (unaligned) and batch pages never needed
    a revision for the plain variant, so those entries are warmed; the
    enhance keys are neither produced nor counted as missing (matching
    the ``ink_warm`` skip rationale).
    """
    tpl, packet = packet_setup
    ExamTemplate.objects.filter(pk=tpl.pk).update(current_revision=None)
    TemplateVersion.objects.filter(template=tpl).update(current_revision=None)
    for item in _page_warm_items(packet.assignment.course):
        services.warm_scan_pages(item, item.job)
    # 3 pages x plain only per object → 3 files under each prefix.
    assert len(list(private_root.rglob("packet-pages/**/*.png"))) == 3
    assert len(list(private_root.rglob("batch-pages/**/*.png"))) == 3
    assert services._missing_page_warm_keys(packet.assignment.course) == []


@pytest.mark.django_db
def test_reorder_enqueues_page_warm(
    instructor: User,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page-order rewrite re-warms: batch enhance keys pin the order version."""
    _tpl, packet = packet_setup
    calls: list[Any] = []

    def _fake_enqueue(*a: Any, **k: Any) -> tuple[None, bool]:
        calls.append((a, k))
        return None, False

    monkeypatch.setattr(services, "enqueue_page_warm", _fake_enqueue)
    services.reorder_batch_pages(batch=packet.batch, actor=instructor, new_page_order=[2, 0, 1])
    assert calls


@pytest.mark.django_db
def test_revision_enqueues_page_warm(
    instructor: User,
    packet_setup: tuple[ExamTemplate, ExamPacket],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new template revision invalidates page-render keys → re-warm."""
    tpl, _packet = packet_setup
    calls: list[Any] = []

    def _fake_enqueue(*a: Any, **k: Any) -> tuple[None, bool]:
        calls.append((a, k))
        return None, False

    monkeypatch.setattr(services, "enqueue_page_warm", _fake_enqueue)
    services.create_revision(template=tpl, actor=instructor)
    assert calls
