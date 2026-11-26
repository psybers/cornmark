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
INK_PIPELINE_VERSION = "ink-enhance-v3"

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
# A template page below this printed-pixel fraction has effectively no
# print to protect from false-positive tinting. Real form furniture
# (rules, labels, page numbers) measures well above it; clean paper and
# scanner noise stay below it.
_BLANK_TEMPLATE_MAX_PRINT_FRACTION = 0.0001
# Printed-ink exclusion radii in full-resolution px (~0.85 mm at
# 150 dpi for the outer band). Candidate ink within ``_EXCLUDE_RADIUS``
# of printed ink is ambiguous: it may be residual sub-pixel/1-2 px
# alignment error around glyph edges (print fringe) or genuine student
# ink — filled bubbles and check marks sit entirely inside this band
# because the printed ring is only ~1-2 px from the fill. Pixels within
# ``_EXCLUDE_CORE_RADIUS`` are always excluded; the outer band is
# rescued only when the local geometry proves it is enclosed student
# ink (see ``_rescue_ink``).
_EXCLUDE_RADIUS = 5
_EXCLUDE_CORE_RADIUS = 1
# Rescue tests for the ambiguous band (dist ``_EXCLUDE_CORE_RADIUS``+1
# to ``_EXCLUDE_RADIUS`` from printed ink). A band pixel is kept only
# when printed ink lies within ``_RESCUE_ENCLOSE_RADIUS`` px in EVERY
# cardinal direction — i.e. it sits inside a printed enclosure such as
# a bubble/checkbox outline or answer box, never in open writing
# space — AND its neighbourhood is mostly candidate ink (a solid fill,
# not a sparse fringe trail). ``_RESCUE_WINDOW`` is the density window
# side in px; ``_RESCUE_DENSITY`` the required fraction of candidate
# pixels inside it.
_RESCUE_ENCLOSE_RADIUS = 12
_RESCUE_WINDOW = 7
_RESCUE_DENSITY = 0.6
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
# Tighter cap for effectively blank template pages. With no printed
# reference the printed-exclusion mask is empty, so every dark pixel —
# including foreign print on a mis-paired scan page (e.g. after an
# instructor reorder) — counts as candidate ink. Dense printed pages
# measure ~0.14 candidate coverage on synthetic fixtures while heavy
# handwriting stays ~0.04; 0.08 sits between so plausible student ink
# still enhances but page-sized print fails closed.
_BLANK_TEMPLATE_MAX_INK_FRACTION = 0.08
# Dark red target (RGB). Strong ink blends toward it proportional to
# darkness; soft ink gets a partial blend for readability only.
_TARGET_RGB = np.array([115.0, 12.0, 12.0], dtype=np.float32)
_STRONG_BASE = 0.55
_STRONG_SPAN = 0.40
_SOFT_WEIGHT = 0.28
_MAX_WEIGHT = 0.92


def _gray(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L"), dtype=np.float32)


def _is_blank_gray(template_gray: np.ndarray) -> bool:
    return float((template_gray < _TEMPLATE_INK).mean()) < _BLANK_TEMPLATE_MAX_PRINT_FRACTION


def template_is_blank(template_img: Image.Image) -> bool:
    """True when the template page has effectively no printed ink.

    Ink enhancement normally requires a confident scan→template
    alignment so printed content is not tinted. A blank template has no
    meaningful print to protect, so callers may enhance without that
    alignment once the printed-pixel fraction is below the noise floor.
    """
    return _is_blank_gray(_gray(template_img))


def _coverage_limit(template_gray: np.ndarray) -> float:
    """Max tolerated candidate-ink fraction for this template page."""
    if _is_blank_gray(template_gray):
        return _BLANK_TEMPLATE_MAX_INK_FRACTION
    return _MAX_INK_FRACTION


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


def _surrounded_by_print(printed: np.ndarray, radius: int) -> npt.NDArray[np.bool_]:
    """Pixels with printed ink within ``radius`` px in every direction.

    Approximates "inside a printed enclosure" (bubble/checkbox ring,
    answer-box border, letter counter) without connected-component
    labelling: cumulative sums give, for each pixel, whether any printed
    pixel lies within ``radius`` px along each cardinal ray (rays that
    leave the page simply see a truncated window). Open paper — margins,
    gaps between text lines — always has at least one empty direction
    and is rejected. Implemented with cumsums rather than per-pixel
    distance transforms to stay inside the render sandbox's memory cap.
    """
    h, w = printed.shape
    xs = np.arange(w)
    ys = np.arange(h)
    # col_cs[:, k] = printed pixels in columns < k (0..w boundaries).
    col_cs = np.concatenate(
        [np.zeros((h, 1), dtype=np.int32), printed.cumsum(axis=1, dtype=np.int32)], axis=1
    )
    # row_cs[y, :] = printed pixels in rows < y (0..h boundaries).
    row_cs = np.concatenate(
        [np.zeros((1, w), dtype=np.int32), printed.cumsum(axis=0, dtype=np.int32)], axis=0
    )

    # Left ray: printed pixels in columns [x-radius, x-1] — a
    # half-open window count of cs[hi] - cs[lo].
    left = col_cs[:, xs] - col_cs[:, np.clip(xs - radius, 0, w)] > 0
    right = col_cs[:, np.clip(xs + radius + 1, 0, w)] - col_cs[:, xs + 1] > 0
    up = row_cs[ys, :] - row_cs[np.clip(ys - radius, 0, h), :] > 0
    down = row_cs[np.clip(ys + radius + 1, 0, h), :] - row_cs[ys + 1, :] > 0
    surrounded: npt.NDArray[np.bool_] = left & right & up & down
    return surrounded


def _local_density(mask: np.ndarray, window: int) -> np.ndarray:
    """Fraction of ``mask`` pixels inside a ``window``-px box, 0..1."""
    img = Image.fromarray((mask * 255).astype(np.uint8), mode="L")
    blurred = img.filter(ImageFilter.BoxBlur(window // 2))
    return np.asarray(blurred, dtype=np.float32) / 255.0


def _rescue_ink(
    band: np.ndarray,
    candidate: np.ndarray,
    printed: np.ndarray,
) -> npt.NDArray[np.bool_]:
    """Candidate ink inside printed enclosures within the exclude band.

    ``band`` is candidate space within ``_EXCLUDE_RADIUS`` of printed
    ink but outside ``_EXCLUDE_CORE_RADIUS``; ``candidate`` is the raw
    dark-pixel mask; ``printed`` the undilated template-ink mask. A band
    pixel is rescued only when it sits inside a printed enclosure
    (``_surrounded_by_print``) AND its neighbourhood is mostly candidate
    ink — a solid fill like a darkened bubble, not the sparse trails
    misregistered print leaves around glyph edges.
    """
    out = np.zeros(band.shape, dtype=bool)
    if not bool(band.any()):
        return out
    enclosed = _surrounded_by_print(printed, _RESCUE_ENCLOSE_RADIUS)
    dense = _local_density(candidate, _RESCUE_WINDOW) >= _RESCUE_DENSITY
    rescued: npt.NDArray[np.bool_] = band & candidate & enclosed & dense
    return rescued


def _ink_masks(
    scan_gray: np.ndarray,
    template_gray: np.ndarray,
    paper: float,
) -> tuple[npt.NDArray[np.bool_], npt.NDArray[np.bool_]]:
    """Return ``(strong_ink, printed_far)`` before despeckling.

    Strong candidate pixels are dark relative to the page's paper level.
    Those within ``_EXCLUDE_RADIUS`` of printed ink are ambiguous
    (alignment fringe vs. enclosed marks like filled bubbles); only the
    inner ``_EXCLUDE_CORE_RADIUS`` is unconditionally excluded, the outer
    band survives where ``_rescue_ink`` proves enclosed solid fill.
    ``printed_far`` is the full ``_EXCLUDE_RADIUS`` printed mask, kept
    for callers that also gate the soft tier on it.
    """
    printed = template_gray < _TEMPLATE_INK
    band_outer = _dilate(printed, _EXCLUDE_RADIUS)
    core = _dilate(printed, _EXCLUDE_CORE_RADIUS)
    candidate = scan_gray < (paper - _INK_DROP)
    band = band_outer & ~core
    rescued = _rescue_ink(band, candidate, printed)
    strong = candidate & (~band_outer | rescued)
    return strong, band_outer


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
    # glyph edges; the outer band is rescued for enclosed solid fills
    # (filled bubbles/check marks) by ``_ink_masks``. Student ink inside
    # the margin or over blank paper is outside this mask by
    # construction — that is the point.
    strong_raw, _printed_far = _ink_masks(scan_gray, template_gray, paper)
    ink = _despeckle(strong_raw, _DESPECKLE_NEIGHBORS)
    coverage = float(ink.mean())
    if coverage <= 0.0 or coverage > _coverage_limit(template_gray):
        return None

    if work_scan.size != scan_img.size:
        mask_img = Image.fromarray((ink * 255).astype(np.uint8), mode="L")
        mask_img = mask_img.resize(scan_img.size, Image.Resampling.BILINEAR)
        resized: npt.NDArray[np.float32] = np.asarray(mask_img, dtype=np.float32)
        ink = np.asarray(resized / 255.0 > 0.5, dtype=bool)
    return ink


def masked_ink_image(scan_img: Image.Image, template_img: Image.Image) -> Image.Image | None:
    """Student-ink-only render: scan pixels on the ink mask, white elsewhere.

    Unlike ``enhance_ink`` — which tints detected ink but leaves printed
    content in place — this variant removes everything the template
    explains, producing an image containing only student marks. It is
    intended as recognizer input where printed form content (box borders,
    labels, printed digits) would otherwise contaminate OCR. Returns
    ``None`` under the same trust gates as ``ink_mask``.
    """
    mask = ink_mask(scan_img, template_img)
    if mask is None:
        return None
    rgb = np.asarray(scan_img.convert("RGB"), dtype=np.uint8)
    out = np.where(mask[..., None], rgb, np.uint8(255))
    return Image.fromarray(out.astype(np.uint8), mode="RGB")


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

    strong_raw, printed = _ink_masks(scan_gray, template_gray, paper)

    darkness = np.clip((paper - scan_gray) / max(1.0, paper - 40.0), 0.0, 1.0)
    strong = _despeckle(strong_raw, _DESPECKLE_NEIGHBORS)
    coverage = float(strong.mean())
    if coverage <= 0.0 or coverage > _coverage_limit(template_gray):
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
