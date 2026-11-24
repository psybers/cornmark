"""Student-ink enhancement for aligned scan pages (numpy/PIL only).

Scanned exam packets mix printed template content with hand-written
student work. Once a scan page is aligned to its template page
(``align_core``), the difference between the two renders isolates ink
the print cannot explain — handwriting, pencil marks, margin notes —
including ink far outside any marked region.

``enhance_ink`` returns a variant image where detected student ink is
tinted dark red and faint marks are darkened for readability; printed
content and paper are left unchanged. It is deliberately conservative:
a false positive tints printed text red, which is worse than missing
faint pencil, so candidate ink must be clearly darker than the local
paper level AND outside a dilated printed-ink mask (the dilation
absorbs residual sub-pixel/1-2 px alignment error around glyph edges).
Any implausible result (mask covering too much of the page, an
inverted/dark scan) returns ``None`` and callers serve the original.

This module runs inside the render sandbox (``apps.exams.render_core``);
there are no Django imports. Bump ``INK_PIPELINE_VERSION`` when the
algorithm changes — it is mixed into every enhanced-artifact cache key.
"""

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageFilter

# Pipeline version mixed into enhanced crop/page cache keys.
INK_PIPELINE_VERSION = "ink-enhance-v1"

# Grayscale (0-255) thresholds. The scan's paper level is estimated per
# page (92nd percentile) so lighting gradients and gray scans adapt;
# these are drops below that level, not absolute cutoffs.
_PAPER_PERCENTILE = 92.0
# Strong ink: this far below the paper level counts as candidate ink.
_INK_DROP = 42.0
# Soft tier: lighter marks (pencil) get a weaker tint, never red.
_SOFT_DROP = 20.0
# Template pixels darker than this are printed ink. Template renders
# are clean vector output, so a fixed threshold is safe (scan-side
# thresholds stay adaptive because scans carry noise/lighting).
_TEMPLATE_INK = 190.0
# Printed-ink mask dilation radius in full-resolution px (~0.85 mm at
# 150 dpi). Covers residual warp error around glyph edges so misaligned
# print does not leak into the student-ink mask.
_EXCLUDE_RADIUS = 5
# Minimum 3x3 neighbour count (including the pixel itself) for a mask
# pixel to survive despeckling. Isolated single-pixel scan noise is
# removed; thin handwriting strokes survive because every stroke pixel
# has neighbours along the stroke — a Min/MaxFilter "open" would erase
# 2-3 px pencil lines entirely.
_DESPECKLE_NEIGHBORS = 2
# A mask covering more than this fraction of the page means the
# alignment/difference failed (e.g. wrong page, heavy blur) — refuse
# to tint rather than red the whole sheet.
_MAX_INK_FRACTION = 0.30
# Dark red target (RGB). Strong ink blends toward it proportional to
# darkness; soft ink gets a partial blend for readability only.
_TARGET_RGB = np.array([115.0, 12.0, 12.0], dtype=np.float32)
_STRONG_BASE = 0.55
_STRONG_SPAN = 0.40
_SOFT_WEIGHT = 0.28
_MAX_WEIGHT = 0.92


def _gray(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L"), dtype=np.float32)


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """Binary dilation via PIL MaxFilter (uint8 0/255 round-trip)."""
    if radius <= 0:
        return mask
    img = Image.fromarray((mask * 255).astype(np.uint8), mode="L")
    size = 2 * radius + 1
    dilated = img.filter(ImageFilter.MaxFilter(size))
    return np.asarray(dilated, dtype=bool)


def _despeckle(mask: np.ndarray, min_neighbors: int) -> np.ndarray:
    """Drop mask pixels with too few 3x3 neighbours (salt-and-pepper noise).

    Unlike a morphological opening this preserves thin strokes: a line
    pixel always has neighbours along the line, while an isolated noise
    pixel has none.
    """
    m = mask.astype(np.uint8)
    padded = np.pad(m, 1)
    h, w = m.shape
    count = np.zeros((h, w), dtype=np.uint16)
    for dy in range(3):
        for dx in range(3):
            count += padded[dy : dy + h, dx : dx + w]
    return mask & (count >= min_neighbors)


def ink_mask(scan_img: Image.Image, template_img: Image.Image) -> npt.NDArray[np.bool_] | None:
    """Boolean student-ink mask in ``scan_img`` pixel coordinates.

    ``scan_img`` and ``template_img`` are RGB renders; the scan is
    resized to the template size for the comparison (uniform scale —
    same assumption as ``align_core``) and the mask is resized back to
    the scan's own pixels. Returns ``None`` when the page pair is not
    trustworthy enough to enhance (dark/inverted scan or implausible
    mask coverage).
    """
    ink: npt.NDArray[np.bool_]
    if scan_img.size != template_img.size:
        work_scan = scan_img.resize(template_img.size, Image.Resampling.BILINEAR)
    else:
        work_scan = scan_img
    scan_gray = _gray(work_scan)
    template_gray = _gray(template_img)
    if scan_gray.shape != template_gray.shape:
        return None

    paper = float(np.percentile(scan_gray, _PAPER_PERCENTILE))
    # A mostly-dark scan (inverted/underexposed) has no usable paper
    # reference — refuse rather than tint everything.
    if paper < 200.0:
        return None

    # Printed ink, dilated to absorb residual alignment error around
    # glyph edges. Student ink inside the margin or over blank paper is
    # outside this mask by construction — that is the point.
    printed = _dilate(template_gray < _TEMPLATE_INK, _EXCLUDE_RADIUS)

    candidate = scan_gray < (paper - _INK_DROP)
    ink = candidate & ~printed
    ink = _despeckle(ink, _DESPECKLE_NEIGHBORS)
    coverage = float(ink.mean())
    if coverage <= 0.0 or coverage > _MAX_INK_FRACTION:
        return None

    if work_scan.size != scan_img.size:
        mask_img = Image.fromarray((ink * 255).astype(np.uint8), mode="L")
        mask_img = mask_img.resize(scan_img.size, Image.Resampling.BILINEAR)
        resized: npt.NDArray[np.float32] = np.asarray(mask_img, dtype=np.float32)
        ink = np.asarray(resized / 255.0 > 0.5, dtype=bool)
    return ink


def enhance_ink(scan_img: Image.Image, template_img: Image.Image) -> Image.Image | None:
    """Return an ink-enhanced variant of ``scan_img``, or ``None``.

    Mask pixels are blended toward dark red proportional to how far
    below the paper level they sit (dark handwriting → strong red;
    faint pencil → mild darkening). A weaker soft tier darkens light
    marks that never reach the strong threshold. Everything else —
    printed content, paper, lighting — is pixel-identical to the input.
    """
    if scan_img.size != template_img.size:
        work_scan = scan_img.resize(template_img.size, Image.Resampling.BILINEAR)
    else:
        work_scan = scan_img
    scan_gray = _gray(work_scan)
    template_gray = _gray(template_img)
    if scan_gray.shape != template_gray.shape:
        return None

    paper = float(np.percentile(scan_gray, _PAPER_PERCENTILE))
    if paper < 200.0:
        return None

    printed = _dilate(template_gray < _TEMPLATE_INK, _EXCLUDE_RADIUS)

    darkness = np.clip((paper - scan_gray) / max(1.0, paper - 40.0), 0.0, 1.0)
    strong = (scan_gray < (paper - _INK_DROP)) & ~printed
    strong = _despeckle(strong, _DESPECKLE_NEIGHBORS)
    coverage = float(strong.mean())
    if coverage <= 0.0 or coverage > _MAX_INK_FRACTION:
        return None

    soft = (scan_gray < (paper - _SOFT_DROP)) & ~printed & ~strong

    weight = np.zeros(scan_gray.shape, dtype=np.float32)
    weight[soft] = _SOFT_WEIGHT * darkness[soft]
    weight[strong] = np.maximum(
        weight[strong],
        np.minimum(_MAX_WEIGHT, _STRONG_BASE + _STRONG_SPAN * darkness[strong]),
    )

    out = np.asarray(work_scan, dtype=np.float32)
    tinted = out * (1.0 - weight[..., None]) + _TARGET_RGB * weight[..., None]
    enhanced = Image.fromarray(np.clip(tinted, 0, 255).astype(np.uint8), mode="RGB")

    if enhanced.size != scan_img.size:
        enhanced = enhanced.resize(scan_img.size, Image.Resampling.BILINEAR)
    return enhanced
