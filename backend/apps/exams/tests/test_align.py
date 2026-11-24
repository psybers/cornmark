"""Scan→template alignment unit tests (align_core) + render plumbing.

Synthetic page pairs only — no database, no sandbox DB fixtures. The
"template" is a printed-form-like page (rows of text blocks plus answer
boxes); "scans" are transformed copies with known shift/rotation and
heavy margin ink, mirroring the real failure mode (students writing in
margins must not corrupt the estimate).
"""

import io
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw

from apps.exams import align_core
from apps.exams.render import extract_crops, render_page_png

W, H = 700, 900


def _printed_page() -> Image.Image:
    """Template-like page: text rows, boxed answer areas, sparse ink."""
    rng = np.random.default_rng(7)
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(80, H - 80, 52):
        x = 60
        while x < W - 140:
            wdt = int(rng.integers(14, 58))
            draw.rectangle([x, y, x + wdt, y + 13], fill=(0, 0, 0))
            x += wdt + int(rng.integers(8, 22))
    # Printed answer boxes (template ink the scan must keep aligned to).
    for by in (240, 420, 600):
        draw.rectangle([80, by, W - 80, by + 70], outline=(0, 0, 0), width=2)
    return img


def _shift(img: Image.Image, dx: float, dy: float) -> Image.Image:
    """Translate image content by (dx, dy) px, filling with white.

    PIL AFFINE samples input at output+offset, so a content shift of
    (+dx, +dy) uses c=-dx, f=-dy.
    """
    return img.transform(
        img.size,
        Image.Transform.AFFINE,
        (1.0, 0.0, -dx, 0.0, 1.0, -dy),
        resample=Image.Resampling.BICUBIC,
        fillcolor=(255, 255, 255),
    )


def _margin_ink(img: Image.Image, seed: int = 3) -> Image.Image:
    """Add heavy student-like strokes in margins and over blank areas."""
    rng = np.random.default_rng(seed)
    out = img.copy()
    draw = ImageDraw.Draw(out)
    for _ in range(250):
        x0, y0 = int(rng.integers(0, W - 30)), int(rng.integers(0, H - 30))
        draw.line(
            [(x0, y0), (x0 + int(rng.integers(8, 45)), y0 + int(rng.integers(-18, 18)))],
            fill=(0, 0, 0),
            width=2,
        )
    return out


def _recall(aligned: Image.Image, template: Image.Image) -> float:
    a = np.asarray(aligned.convert("L"), dtype=np.float32) / 255.0
    t = np.asarray(template.convert("L"), dtype=np.float32) / 255.0
    ai = a < 0.5
    ti = t < 0.5
    denom = int(ti.sum())
    return float((ai & ti).sum()) / max(1, denom)


@pytest.fixture(scope="module")
def template() -> Image.Image:
    return _printed_page()


def test_identical_page_is_identity(template: Image.Image) -> None:
    est = align_core.estimate_alignment(template, template)
    assert not est.applied
    out = align_core.apply_alignment(template, est, template.size)
    assert _recall(out, template) > 0.95


def test_translation_recovered(template: Image.Image) -> None:
    scan = _shift(template, dx=14.0, dy=-22.0)
    est = align_core.estimate_alignment(scan, template)
    assert est.applied
    assert est.angle_degrees == pytest.approx(0.0, abs=0.5)
    assert est.tx == pytest.approx(14.0, abs=8.0)
    assert est.ty == pytest.approx(-22.0, abs=8.0)
    aligned = align_core.apply_alignment(scan, est, template.size)
    assert _recall(aligned, template) > 0.9


def test_rotation_recovered(template: Image.Image) -> None:
    scan = template.rotate(-1.6, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    est = align_core.estimate_alignment(scan, template)
    assert est.applied
    assert est.angle_degrees == pytest.approx(1.6, abs=0.5)
    aligned = align_core.apply_alignment(scan, est, template.size)
    assert _recall(aligned, template) > 0.9


def test_margin_ink_does_not_corrupt_estimate(template: Image.Image) -> None:
    scan = _shift(_margin_ink(template), dx=0.0, dy=25.0)
    est = align_core.estimate_alignment(scan, template)
    assert est.applied
    aligned = align_core.apply_alignment(scan, est, template.size)
    assert _recall(aligned, template) > 0.85


def test_blank_scan_degrades_to_identity(template: Image.Image) -> None:
    blank = Image.new("RGB", (W, H), (255, 255, 255))
    est = align_core.estimate_alignment(blank, template)
    assert not est.applied


def test_all_ink_scan_degrades_to_identity(template: Image.Image) -> None:
    dark = Image.new("RGB", (W, H), (0, 0, 0))
    est = align_core.estimate_alignment(dark, template)
    assert not est.applied


def test_unrelated_page_low_confidence(template: Image.Image) -> None:
    rng = np.random.default_rng(11)
    # Dense random dots — structurally unrelated to printed text rows.
    ys, xs = rng.integers(0, H, 4000), rng.integers(0, W, 4000)
    arr = np.full((H, W, 3), 255, dtype=np.uint8)
    arr[ys, xs] = (0, 0, 0)
    other = Image.fromarray(arr)
    est = align_core.estimate_alignment(other, template)
    assert not est.applied


def test_implausible_shift_degrades_to_identity(template: Image.Image) -> None:
    """Shifts beyond MAX_SHIFT_FRACTION must not warp — alias guard.

    The template's repeated text rows make a 250 px (~28%) shift
    correlate strongly at in-bound row-period aliases (previously a
    ~42 px wrong warp was applied at recall ~0.44). The global
    correlation peak for the true lag is out of bounds, so the
    estimate must degrade to identity rather than accept the alias.
    """
    scan = _shift(template, dx=0.0, dy=250.0)
    est = align_core.estimate_alignment(scan, template)
    assert not est.applied
    # Control: a large-but-plausible shift inside the bound still
    # aligns correctly.
    near = _shift(template, dx=0.0, dy=140.0)
    est_near = align_core.estimate_alignment(near, template)
    assert est_near.applied
    assert est_near.ty == pytest.approx(140.0, abs=12.0)


def test_apply_alignment_identity_returns_scan_untouched(
    template: Image.Image,
) -> None:
    small = template.resize((350, 450))
    est = align_core.AlignmentEstimate(
        applied=False, angle_degrees=0.0, tx=0.0, ty=0.0, confidence=0.0
    )
    out = align_core.apply_alignment(small, est, template.size)
    # Identity estimates must not resample the scan — status quo bytes.
    assert out.size == small.size
    assert out is small


def test_apply_alignment_warp_returns_template_size(template: Image.Image) -> None:
    small = template.resize((350, 450))
    est = align_core.AlignmentEstimate(
        applied=True, angle_degrees=0.0, tx=4.0, ty=-6.0, confidence=0.9
    )
    out = align_core.apply_alignment(small, est, template.size)
    assert out.size == template.size


# --- render sandbox plumbing ----------------------------------------------


def _image_pdf(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=150.0)
    return buf.getvalue()


def _marker_pdf() -> tuple[bytes, list[float]]:
    """Template PDF with one solid black marker at a known rect."""
    img = _printed_page()
    draw = ImageDraw.Draw(img)
    rect = [0.30, 0.30, 0.20, 0.10]
    x, y, w, h = rect
    draw.rectangle([x * W, y * H, (x + w) * W, (y + h) * H], fill=(0, 0, 0))
    return _image_pdf(img), rect


def _crop_luminance(png: bytes) -> float:
    img = Image.open(io.BytesIO(png)).convert("L")
    hist = img.histogram()
    total = sum(hist)
    return sum(i * n for i, n in enumerate(hist)) / total


def test_extract_crops_aligns_shifted_scan() -> None:
    template_pdf, rect = _marker_pdf()
    # Rebuild the exact template image with the marker for the scan.
    img = _printed_page()
    draw = ImageDraw.Draw(img)
    x, y, w, h = rect
    draw.rectangle([x * W, y * H, (x + w) * W, (y + h) * H], fill=(0, 0, 0))
    scan_pdf = _image_pdf(_shift(img, dx=18.0, dy=30.0))

    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": rect}]
    unaligned = extract_crops(scan_pdf, page_index=0, regions=regions)
    aligned = extract_crops(scan_pdf, page_index=0, regions=regions, align_pdf=template_pdf)
    assert len(unaligned) == len(aligned) == 1
    # The marker moved with the scan; only the aligned crop catches it.
    assert _crop_luminance(aligned[0]["png"]) < _crop_luminance(unaligned[0]["png"])
    assert _crop_luminance(aligned[0]["png"]) < 100.0


def test_render_page_png_align_returns_png() -> None:
    template_pdf, _rect = _marker_pdf()
    scan_pdf = _image_pdf(_shift(_printed_page(), dx=10.0, dy=-12.0))
    png = render_page_png(scan_pdf, 0, align_pdf=template_pdf, align_page=0)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_rotation_applies_before_alignment() -> None:
    """Manual rotation_degrees and auto-align must not double-count skew.

    The scan is rotated -3°; the instructor's ``rotation_degrees=-3``
    corrects it (``img.rotate(-rotation_degrees)`` → +3°). Alignment
    must run on the already-rotated scan so it only estimates the
    residual — aligning first would let the estimator absorb the same
    skew and the manual rotation would re-apply it.
    """
    template_pdf, rect = _marker_pdf()
    img = _printed_page()
    draw = ImageDraw.Draw(img)
    x, y, w, h = rect
    draw.rectangle([x * W, y * H, (x + w) * W, (y + h) * H], fill=(0, 0, 0))
    scan = img.rotate(-3.0, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    scan_pdf = _image_pdf(scan)

    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": rect}]
    aligned = extract_crops(
        scan_pdf,
        page_index=0,
        regions=regions,
        rotation_degrees=-3.0,
        align_pdf=template_pdf,
        align_page=0,
    )
    assert len(aligned) == 1
    # Marker fills the crop when rotation+alignment compose correctly
    # (~1); the double-counted order leaves ~3° residual skew (~19).
    assert _crop_luminance(aligned[0]["png"]) < 8.0


def test_align_page_out_of_range_degrades_to_identity() -> None:
    """A template revision with fewer pages than the packet must not
    fail crop extraction — alignment degrades to the unaligned scan."""
    template_pdf, rect = _marker_pdf()
    img = _printed_page()
    draw = ImageDraw.Draw(img)
    x, y, w, h = rect
    draw.rectangle([x * W, y * H, (x + w) * W, (y + h) * H], fill=(0, 0, 0))
    scan_pdf = _image_pdf(_shift(img, dx=12.0, dy=9.0))

    regions: list[dict[str, Any]] = [{"kind": "probe", "page": 0, "rect": rect}]
    unaligned = extract_crops(scan_pdf, page_index=0, regions=regions)
    out_of_range = extract_crops(
        scan_pdf, page_index=0, regions=regions, align_pdf=template_pdf, align_page=5
    )
    assert len(out_of_range) == 1
    # Identity degrade returns the scan untouched → identical crop bytes.
    assert out_of_range[0]["png"] == unaligned[0]["png"]
