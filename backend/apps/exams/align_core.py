"""Scanned-page → template-page alignment estimation (numpy/PIL only).

Scanned exam packets are not perfectly aligned to the blank template:
pages drift (mostly vertically), skew slightly, and students write in
the margins. Cutting identity/question regions at raw template
coordinates therefore misses the student's actual marks.

This module estimates a minimal transform — small rotation plus
translation, no scale — between a rendered scan page and the rendered
template page, then warps the scan into template coordinate space so
normalized region rects land correctly. It runs inside the render
sandbox (``apps.exams.render_core``); there are no Django imports.

Method: both pages are rasterized at the same DPI and compared as
edge-structure masks at reduced resolution (gradient magnitude above
an Otsu threshold). Edge masks — not raw ink — are used deliberately:
large dark regions (heavy handwriting blobs, shaded boxes, black
borders) have almost no interior structure, so they cannot blanket-
cover template ink positions and fake a match the way binary ink
masks can. A coarse rotation search rotates the scan mask over
±``MAX_SKEW_DEGREES`` and scores each candidate by the peak normalized
cross-correlation (via FFT) against the template mask. The score is
template-structure recall — the fraction of printed template edges
coincident with scan edges — so extra student handwriting and margin
marks cannot create false overlap; they only dilute the score
slightly. If the best score falls below ``MIN_CONFIDENCE`` the
estimate is rejected and callers keep the identity transform (status
quo) rather than risk a bad warp.

Scale is deliberately not estimated: packet scans are prints of the
same form at the same page size, so the scan render is resized to the
template render size before comparison (uniform scale only).
"""

from dataclasses import dataclass

import numpy as np
from PIL import Image

# Longest-side working resolution for estimation. Large enough that
# printed text rows survive downsampling, small enough that ~20 FFT
# correlations stay well inside the sandbox CPU budget.
WORK_MAX_DIM = 640
# Conservative skew search bound: real scanner/print skew is a few
# tenths of a degree; ±4° covers phone-photo rescans without letting
# the search latch onto handwriting structure.
MAX_SKEW_DEGREES = 4.0
SKEW_STEP_DEGREES = 0.4
# Below this estimated rotation the warp snaps to zero — most scans
# need translation only, and skipping sub-threshold rotation avoids
# resampling blur for no measurable gain.
MIN_APPLIED_ANGLE_DEGREES = 0.4
# Minimum template-ink recall for the estimate to be trusted. Real
# aligned scans score far higher; blank/wrong-page scans score near
# zero and degrade to identity.
MIN_CONFIDENCE = 0.40
# Template ink below this many working pixels means there is nothing
# reliable to align against.
MIN_TEMPLATE_INK_PIXELS = 40
# Ink-density sanity bounds (fraction of working pixels). A real exam
# page is mostly white; a blank page has ~no ink and an inverted or
# corrupted scan is nearly all ink — both would correlate spuriously,
# so they degrade to identity.
MIN_INK_FRACTION = 0.002
MAX_INK_FRACTION = 0.6
# Estimated shifts smaller than this (full-resolution px) are treated
# as zero so already-aligned scans are returned untouched.
MIN_SHIFT_PIXELS = 3.0
# The correlation peak lag must lie within this fraction of each page
# dimension. Real scan drift is ~1% of the page; 20% is generous while
# still rejecting wrap-around/repetitive-structure aliases that could
# produce a worse-than-identity warp.
MAX_SHIFT_FRACTION = 0.2
# A non-identity transform is only applied when the best recall beats
# the zero-rotation/zero-lag (identity) recall by this margin. Noise
# or periodic structure can produce a slightly-higher peak at a spurious
# lag on an already-aligned page; without the margin that would warp a
# good scan for no gain.
MIN_SCORE_GAIN = 0.02


@dataclass(frozen=True)
class AlignmentEstimate:
    """Transform from scan-page pixels to template-page pixels.

    ``angle_degrees`` is the PIL ``Image.rotate`` angle (counter-
    clockwise positive) to apply to the scan render; ``tx``/``ty`` are
    the full-resolution pixel offsets to translate the rotated scan by
    so it overlays the template render. ``applied`` is False when the
    estimate failed confidence or deadzone checks — callers must then
    use the unmodified scan image.
    """

    applied: bool
    angle_degrees: float
    tx: float
    ty: float
    confidence: float


def _identity(confidence: float = 0.0) -> AlignmentEstimate:
    return AlignmentEstimate(
        applied=False, angle_degrees=0.0, tx=0.0, ty=0.0, confidence=confidence
    )


def _structure_mask(img: Image.Image, work_size: tuple[int, int]) -> np.ndarray:
    """Downscaled edge-structure mask (float32 0/1) for one page render.

    Gradient magnitude above an Otsu threshold: printed glyphs, rules,
    and handwriting strokes all produce edges, while uniform ink blobs
    (heavy shading, filled boxes) contribute only their boundary — so
    dense student marks cannot fake template coverage.
    """
    gray = img.convert("L").resize(work_size, Image.Resampling.BILINEAR)
    arr = np.asarray(gray, dtype=np.float32) / 255.0
    gy, gx = np.gradient(arr)
    mag = np.hypot(gx, gy)
    # Otsu on the magnitude histogram adapts to scan contrast/noise.
    hist, _edges = np.histogram(mag, bins=128, range=(0.0, float(mag.max()) or 1.0))
    weight = hist.astype(np.float64)
    total = weight.sum()
    if total <= 0:
        return np.zeros(arr.shape, dtype=np.float32)
    centers = (_edges[:-1] + _edges[1:]) / 2.0
    sum_all = float((weight * centers).sum())
    sum_b = 0.0
    weight_b = 0.0
    best_var = -1.0
    best_t = float(centers[-1])
    for i in range(128):
        weight_b += weight[i]
        if weight_b == 0 or weight_b == total:
            continue
        sum_b += weight[i] * centers[i]
        mean_b = sum_b / weight_b
        mean_f = (sum_all - sum_b) / (total - weight_b)
        var_between = weight_b * (total - weight_b) * (mean_b - mean_f) ** 2
        if var_between > best_var:
            best_var = var_between
            best_t = float(centers[i])
    return np.asarray((mag > best_t), dtype=np.float32)


def _best_overlap(scan_mask: np.ndarray, template_mask: np.ndarray) -> tuple[float, int, int]:
    """Peak cross-correlation of two structure masks.

    Returns ``(peak_overlap, ky, kx)`` where the peak means
    ``scan_mask[p] ≈ template_mask[p - (ky, kx)]`` — i.e. the scan's
    structure sits ``(ky, kx)`` pixels down/right of the template's.
    FFT cross-correlation via ``ifft2(fft2(a) * conj(fft2(b)))`` peaks
    at exactly that lag (verified empirically). The GLOBAL argmax lag
    must lie within ``MAX_SHIFT_FRACTION`` of each dimension: real scan
    drift is ~1% of the page, so a dominant peak beyond that is either
    a wrap-around artifact or a repetitive-structure alias, and
    re-searching only in-bounds lags would let a weaker alias win
    instead of degrading to identity. Out-of-bounds peaks return
    ``-inf`` so the angle never wins the estimate.
    """
    corr = np.fft.ifft2(np.fft.fft2(scan_mask) * np.conj(np.fft.fft2(template_mask))).real
    h, w = corr.shape
    ky, kx = np.unravel_index(int(np.argmax(corr)), corr.shape)
    # Wrap negative lags into signed pixel offsets.
    if ky > h // 2:
        ky -= h
    if kx > w // 2:
        kx -= w
    if abs(ky) > int(MAX_SHIFT_FRACTION * h) or abs(kx) > int(MAX_SHIFT_FRACTION * w):
        return float("-inf"), int(ky), int(kx)
    return float(corr.max()), int(ky), int(kx)


def _rotate_mask(mask: np.ndarray, angle_degrees: float) -> np.ndarray:
    """Rotate a structure mask about the image center like PIL does."""
    h, w = mask.shape
    img = Image.fromarray((mask * 255).astype(np.uint8), mode="L")
    rotated = img.rotate(
        angle_degrees,
        resample=Image.Resampling.BICUBIC,
        center=(w / 2.0, h / 2.0),
        fillcolor=0,
    )
    return np.asarray(rotated, dtype=np.float32) / 255.0


def estimate_alignment(scan_img: Image.Image, template_img: Image.Image) -> AlignmentEstimate:
    """Estimate the scan→template transform for one page pair.

    ``scan_img``/``template_img`` are RGB renders at the same DPI; the
    scan is resized to the template's pixel size first (uniform scale
    assumption — scans are prints of the same form). Returns an
    ``AlignmentEstimate``; ``applied=False`` means callers should use
    the scan image unchanged.
    """
    if scan_img.size != template_img.size:
        scan_img = scan_img.resize(template_img.size, Image.Resampling.BICUBIC)
    full_w, full_h = template_img.size
    scale = min(1.0, WORK_MAX_DIM / max(full_w, full_h))
    work_w = max(16, round(full_w * scale))
    work_h = max(16, round(full_h * scale))

    template_mask = _structure_mask(template_img, (work_w, work_h))
    work_pixels = float(work_w * work_h)
    template_sum = float(template_mask.sum())
    if not (MIN_TEMPLATE_INK_PIXELS <= template_sum <= MAX_INK_FRACTION * work_pixels):
        return _identity()
    scan_mask = _structure_mask(scan_img, (work_w, work_h))
    scan_sum = float(scan_mask.sum())
    if not (MIN_INK_FRACTION * work_pixels <= scan_sum <= MAX_INK_FRACTION * work_pixels):
        return _identity()

    angles = np.arange(-MAX_SKEW_DEGREES, MAX_SKEW_DEGREES + 1e-9, SKEW_STEP_DEGREES)
    best_score = -1.0
    best_angle = 0.0
    best_ky = 0
    best_kx = 0
    for angle in angles:
        rotated = _rotate_mask(scan_mask, float(angle)) if angle != 0.0 else scan_mask
        peak, ky, kx = _best_overlap(rotated, template_mask)
        # Template-structure recall: fraction of printed template edges
        # that coincide with scan edges at the best shift. Extra scan
        # structure (handwriting, margins) cannot inflate this beyond
        # ~1, and uniform ink blobs contribute almost no edges.
        score = peak / template_sum
        if score > best_score:
            best_score = score
            best_angle = float(angle)
            best_ky, best_kx = ky, kx

    confidence = best_score
    if confidence < MIN_CONFIDENCE:
        return _identity(confidence)

    # Snap sub-threshold rotation to zero; reuse the zero-angle
    # candidate's translation rather than the rotated estimate.
    if abs(best_angle) < MIN_APPLIED_ANGLE_DEGREES:
        _peak, ky0, kx0 = _best_overlap(scan_mask, template_mask)
        angle_apply = 0.0
        ky, kx = ky0, kx0
    else:
        angle_apply = best_angle
        ky, kx = best_ky, best_kx

    # Convert working-resolution lags to full-resolution template px.
    inv_scale = 1.0 / scale
    tx = kx * inv_scale
    ty = ky * inv_scale
    if abs(tx) < MIN_SHIFT_PIXELS:
        tx = 0.0
    if abs(ty) < MIN_SHIFT_PIXELS:
        ty = 0.0
    if angle_apply == 0.0 and tx == 0.0 and ty == 0.0:
        return _identity(confidence)

    # Only warp when the estimate meaningfully beats doing nothing:
    # the winning recall must clear the zero-rotation/zero-lag
    # (identity) recall by MIN_SCORE_GAIN, so periodic structure or
    # noise cannot push an already-aligned scan onto a spurious lag.
    identity_score = float((scan_mask * template_mask).sum()) / template_sum
    if best_score < identity_score + MIN_SCORE_GAIN:
        return _identity(confidence)

    return AlignmentEstimate(
        applied=True,
        angle_degrees=angle_apply,
        tx=tx,
        ty=ty,
        confidence=confidence,
    )


def apply_alignment(
    scan_img: Image.Image, estimate: AlignmentEstimate, out_size: tuple[int, int]
) -> Image.Image:
    """Warp ``scan_img`` into template space per ``estimate``.

    ``out_size`` is the template render's pixel size; the returned image
    is exactly that size so normalized region rects map identically.
    Returns ``scan_img`` completely unchanged when ``estimate.applied``
    is False.
    """
    if not estimate.applied:
        return scan_img
    if scan_img.size != out_size:
        scan_img = scan_img.resize(out_size, Image.Resampling.BICUBIC)
    w, h = out_size
    rotated = (
        scan_img.rotate(
            estimate.angle_degrees,
            resample=Image.Resampling.BICUBIC,
            center=(w / 2.0, h / 2.0),
            fillcolor=(255, 255, 255),
        )
        if estimate.angle_degrees != 0.0
        else scan_img
    )
    # PIL AFFINE maps output coords to input coords; the +tx/+ty offset
    # samples the rotated scan shifted by the estimated lag so template
    # coordinates land on the printed content.
    aligned = rotated.transform(
        out_size,
        Image.Transform.AFFINE,
        (1.0, 0.0, estimate.tx, 0.0, 1.0, estimate.ty),
        resample=Image.Resampling.BICUBIC,
        fillcolor=(255, 255, 255),
    )
    return aligned
