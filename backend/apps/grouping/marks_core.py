"""Mark-region detection and mark measurement for MC answer grouping.

Pure numpy/PIL — no Django imports. Loaded by
``apps.grouping.marks_sandbox`` inside the resource-limited subprocess,
mirroring ``apps.exams.ink_core``/``render_core``. Bump
``MARK_PIPELINE_VERSION`` when detection or measurement semantics
change; it is recorded as the per-answer ``engine_version``.

Two operations:

- ``detect_option_regions`` finds candidate checkbox/radio outlines
  (hollow squares or circles) inside a rendered template question
  region and returns normalized ``[x, y, w, h]`` rects in reading
  order. ``detect_option_layout`` additionally returns small label-strip
  crops beside each box for option-identifier OCR. Detection is a
  *suggestion* only — the instructor reviews, fixes, and saves the
  regions on the question's answer config.
- ``measure_marks`` scores each configured option sub-region of a
  student answer crop for the presence of a mark, using the
  student-ink enhanced variant when available (red-tint coverage)
  and otherwise the excess dark coverage over the blank template
  region (printed outlines subtract out).
"""

import base64
import io
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

# Recorded on every mark-based AnswerRecognition as engine_version.
MARK_PIPELINE_VERSION = "marks-v1"

# A sub-region is "marked" when its best ink score reaches this
# fraction of the (inset) sub-rectangle. Calibrated on synthetic
# check/X/fill marks; the labeled-scan benchmark stratum remains the
# documented caveat (ADR 0050).
MARK_SCORE_THRESHOLD = 0.06

# --- Option-region detection ----------------------------------------------
#
# Thresholds are in pixels of the rendered region image (~150 dpi page
# renders, matching ``apps.exams.render.DEFAULT_DPI``). A checkbox or
# radio bubble is a small hollow ring: dark outline, white interior,
# near-square aspect. Text glyphs fail mostly on size — option boxes
# are larger than body-text counters — and filled boxes fail the
# fill-ratio ceiling.

_DETECT_DARK_LUMA = 170.0
# ~150 dpi renders: body-text counters ('o', 'e') are ~10-14 px while a
# real checkbox/radio outline is >= ~2.5 mm (~15 px). 16 px keeps
# detection off text while retaining small printed boxes.
_DETECT_MIN_SIDE = 16
_DETECT_MAX_SIDE = 140
_DETECT_MIN_ASPECT = 0.40
_DETECT_MAX_ASPECT = 2.60
# Ring-like components: outline pixels are a modest fraction of the
# bounding box; a solid blob exceeds the ceiling.
_DETECT_MIN_FILL = 0.03
_DETECT_MAX_FILL = 0.62
# Most component pixels must sit near the bounding-box edge (the ring
# band); scattered stroke clusters do not qualify.
_DETECT_MIN_RING = 0.55
# The interior must be mostly blank — a printed filled box or a blob
# of text is not an empty option marker.
_DETECT_MAX_INTERIOR_INK = 0.30
# Hard cap on returned candidates; config validation enforces its own.
_MAX_REGIONS = 40

# --- Mark measurement ------------------------------------------------------

_MEASURE_DARK_LUMA = 128
_RED_MARGIN = 30
_RED_MAX_LUMA = 235
# Sub-rects are inset before scoring so residual alignment fringe on
# the printed outline (and marks bleeding past the box edge) do not
# dominate the coverage fraction.
_MEASURE_INSET = 0.12


def _png_image(png_bytes: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(png_bytes))
        img.load()
    except Exception:
        raise MarksCoreError("An image could not be decoded.") from None
    return img.convert("RGB")


# --- Detection --------------------------------------------------------------


def _row_runs(mask: npt.NDArray[np.bool_]) -> list[list[tuple[int, int]]]:
    """Dark-pixel runs ``[x0, x1)`` per row."""
    runs: list[list[tuple[int, int]]] = []
    for y in range(mask.shape[0]):
        row = mask[y]
        if not bool(row.any()):
            runs.append([])
            continue
        padded = np.concatenate(([False], row, [False]))
        edges = np.diff(padded.astype(np.int8))
        starts = np.flatnonzero(edges == 1)
        ends = np.flatnonzero(edges == -1)
        runs.append([(int(a), int(b)) for a, b in zip(starts, ends, strict=True)])
    return runs


class _UnionFind:
    def __init__(self, size: int) -> None:
        self._parent = list(range(size))

    def find(self, a: int) -> int:
        parent = self._parent
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[max(ra, rb)] = min(ra, rb)


def _components(mask: npt.NDArray[np.bool_]) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Label 8-connected dark regions; return ``(labels, stats)``.

    ``labels`` is an int32 image where each pixel carries its
    component's union-find root (``-1`` on paper). ``stats`` holds one
    dict per component: pixel ``area`` and pixel-space ``bbox``
    ``[x0, y0, x1, y1)``.
    """
    h, w = mask.shape
    row_runs = _row_runs(mask)
    offsets = [0]
    for runs in row_runs:
        offsets.append(offsets[-1] + len(runs))
    uf = _UnionFind(offsets[-1])
    # Union runs in adjacent rows whose x-intervals overlap or touch —
    # 8-connectivity includes corner contact, so ``px1 == cx0`` still
    # joins (a 1px diagonal stroke must not fragment into pieces).
    for y in range(1, h):
        prev, cur = row_runs[y - 1], row_runs[y]
        i = j = 0
        while i < len(prev) and j < len(cur):
            px0, px1 = prev[i]
            cx0, cx1 = cur[j]
            if px1 < cx0:
                i += 1
            elif cx1 < px0:
                j += 1
            else:
                uf.union(offsets[y - 1] + i, offsets[y] + j)
                if px1 <= cx1:
                    i += 1
                else:
                    j += 1
    labels = np.full((h, w), -1, dtype=np.int32)
    stats: dict[int, dict[str, Any]] = {}
    for y, runs in enumerate(row_runs):
        base = offsets[y]
        for k, (x0, x1) in enumerate(runs):
            root = uf.find(base + k)
            labels[y, x0:x1] = root
            stat = stats.get(root)
            if stat is None:
                stats[root] = {
                    "root": root,
                    "area": x1 - x0,
                    "bbox": [x0, y, x1, y + 1],
                }
            else:
                stat["area"] += x1 - x0
                box = stat["bbox"]
                box[0] = min(box[0], x0)
                box[1] = min(box[1], y)
                box[2] = max(box[2], x1)
                box[3] = max(box[3], y + 1)
    return labels, list(stats.values())


def _ring_band(w: int, h: int, band: int) -> npt.NDArray[np.bool_]:
    """Pixels within ``band`` px of the bounding-box edge."""
    yy, xx = np.mgrid[0:h, 0:w]
    mask: npt.NDArray[np.bool_] = (xx < band) | (xx >= w - band) | (yy < band) | (yy >= h - band)
    return mask


def detect_option_regions(img: Image.Image) -> list[list[float]]:
    """Detect candidate option boxes in a template region image.

    Returns normalized ``[x, y, w, h]`` rects (0-1 of the image, origin
    top-left) sorted in reading order — top-to-bottom lines,
    left-to-right within a line. The array order is the option order
    the config maps to ``options``.
    """
    gray = np.asarray(img.convert("L"), dtype=np.float32)
    dark = gray < _DETECT_DARK_LUMA
    if not bool(dark.any()):
        return []
    labels, stats = _components(dark)
    h_img, w_img = gray.shape
    candidates: list[dict[str, Any]] = []
    for stat in stats:
        x0, y0, x1, y1 = stat["bbox"]
        w, h = x1 - x0, y1 - y0
        if min(w, h) < _DETECT_MIN_SIDE or max(w, h) > _DETECT_MAX_SIDE:
            continue
        aspect = w / h
        if not (_DETECT_MIN_ASPECT <= aspect <= _DETECT_MAX_ASPECT):
            continue
        fill = stat["area"] / (w * h)
        if not (_DETECT_MIN_FILL <= fill <= _DETECT_MAX_FILL):
            continue
        # Locate this component inside its bbox for ring/interior tests.
        comp = labels[y0:y1, x0:x1] == int(stat["root"])
        n = int(comp.sum())
        if n == 0:
            continue
        band = max(2, int(0.30 * min(w, h)))
        ring_frac = float((comp & _ring_band(w, h, band)).sum()) / n
        if ring_frac < _DETECT_MIN_RING:
            continue
        # Interior ink: dark pixels well inside the bbox (any component —
        # a printed fill or text blob disqualifies the candidate).
        inset = max(2, int(0.25 * min(w, h)))
        inner = dark[y0 + inset : y1 - inset, x0 + inset : x1 - inset]
        if inner.size == 0 or float(inner.mean()) > _DETECT_MAX_INTERIOR_INK:
            continue
        candidates.append(
            {
                "rect": [
                    round(x0 / w_img, 6),
                    round(y0 / h_img, 6),
                    round(w / w_img, 6),
                    round(h / h_img, 6),
                ],
                "cx": (x0 + x1) / 2,
                "cy": (y0 + y1) / 2,
                "h": h,
            }
        )
    ordered = _reading_order(candidates)
    return [c["rect"] for c in ordered[:_MAX_REGIONS]]


# --- Option-label crop extraction --------------------------------------------
#
# OCR runs on small strips immediately to the right of each detected box,
# not on the whole question region: the strip starts after the printed
# outline, so the checkbox cannot contaminate the recognized text, and
# the crop ends before the next same-row option box when one exists.
# Labels printed elsewhere (inside/left of the box, above/below) are not
# recovered — detection remains a suggestion the instructor can edit.


def _pixel_rects(regions: list[list[float]], width: int, height: int) -> list[list[int]]:
    """Normalized ``[x, y, w, h]`` rects → pixel ``[x0, y0, x1, y1]``."""
    rects: list[list[int]] = []
    for entry in regions:
        if not isinstance(entry, list) or len(entry) != 4:
            continue
        try:
            x, y, w, h = (float(v) for v in entry)
        except (TypeError, ValueError):
            continue
        x0 = max(0, min(width - 1, round(x * width)))
        y0 = max(0, min(height - 1, round(y * height)))
        x1 = max(x0 + 1, min(width, round((x + w) * width)))
        y1 = max(y0 + 1, min(height, round((y + h) * height)))
        rects.append([x0, y0, x1, y1])
    return rects


def _label_crop_pngs(img: Image.Image, regions: list[list[float]]) -> list[str | None]:
    """Base64 PNG label strips aligned with ``regions`` (``None`` = no crop).

    Each strip covers the text line beside one option box: vertically
    padded around the box and horizontally bounded by the next
    same-row option box (or a fixed width when there is none).
    """
    width, height = img.size
    rects = _pixel_rects(regions, width, height)
    if not rects:
        return []
    # Word-style labels ("untainted") need real width — a narrow strip
    # clips the last glyph and OCR returns a truncated identifier.
    max_label_width = max(96, min(round(width * 0.40), 480))
    crops: list[str | None] = []
    for index, (x0, y0, x1, y1) in enumerate(rects):
        box_w = max(1, x1 - x0)
        box_h = max(1, y1 - y0)
        center_y = (y0 + y1) / 2
        next_left = width
        for other_index, (ox0, oy0, _ox1, oy1) in enumerate(rects):
            if other_index == index or ox0 < x1 - 1:
                continue
            other_h = max(1, oy1 - oy0)
            other_cy = (oy0 + oy1) / 2
            if abs(other_cy - center_y) <= max(box_h, other_h) * 1.25:
                next_left = min(next_left, ox0)
        start_x = min(width, x1 + max(2, round(box_w * 0.12)))
        right_limit = next_left - max(2, round(box_w * 0.08)) if next_left < width else width
        end_x = min(width, right_limit, start_x + max_label_width)
        if end_x <= start_x + 4:
            crops.append(None)
            continue
        pad_y = max(2, round(box_h * 0.40))
        crop_box = (start_x, max(0, y0 - pad_y), end_x, min(height, y1 + pad_y))
        buf = io.BytesIO()
        img.crop(crop_box).save(buf, "PNG")
        crops.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    return crops


def detect_option_layout(img: Image.Image) -> dict[str, Any]:
    """Detect option boxes plus per-option label-strip crops.

    Returns ``{"regions": [[x, y, w, h], ...], "label_crops": [b64|None]}``
    with both lists aligned in reading order. The crops are template
    content only — never student data.
    """
    regions = detect_option_regions(img)
    return {"regions": regions, "label_crops": _label_crop_pngs(img, regions)}


def _reading_order(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort candidates into reading order: lines top-down, items left-right."""
    if not candidates:
        return []
    heights = sorted(c["h"] for c in candidates)
    median_h = heights[len(heights) // 2]
    line_tol = max(6.0, 0.8 * median_h)
    lines: list[dict[str, Any]] = []
    for cand in sorted(candidates, key=lambda c: c["cy"]):
        if lines and abs(cand["cy"] - lines[-1]["cy"]) <= line_tol:
            line = lines[-1]
            n = len(line["items"])
            line["cy"] = (line["cy"] * n + cand["cy"]) / (n + 1)
            line["items"].append(cand)
        else:
            lines.append({"cy": cand["cy"], "items": [cand]})
    ordered: list[dict[str, Any]] = []
    for line in sorted(lines, key=lambda line: line["cy"]):
        ordered.extend(sorted(line["items"], key=lambda c: c["cx"]))
    return ordered


# --- Mark measurement ---------------------------------------------------------


def _sub_rect(w_img: int, h_img: int, rect: list[float]) -> tuple[int, int, int, int]:
    """Normalized ``[x, y, w, h]`` → inset pixel box ``(x0, y0, x1, y1)``."""
    x, y, w, h = (float(v) for v in rect)
    x0 = round(x * w_img)
    y0 = round(y * h_img)
    x1 = round((x + w) * w_img)
    y1 = round((y + h) * h_img)
    inset_x = max(1, round(w_img * w * _MEASURE_INSET))
    inset_y = max(1, round(h_img * h * _MEASURE_INSET))
    x0 = min(max(0, x0 + inset_x), max(0, x1 - 1))
    y0 = min(max(0, y0 + inset_y), max(0, y1 - 1))
    x1 = min(w_img, max(x0 + 1, x1 - inset_x))
    y1 = min(h_img, max(y0 + 1, y1 - inset_y))
    return x0, y0, x1, y1


def _luma(img: Image.Image) -> npt.NDArray[np.float32]:
    return np.asarray(img.convert("L"), dtype=np.float32)


def _red_mask(img: Image.Image) -> npt.NDArray[np.bool_]:
    """Student-ink tint signature (same rule as ``ocr_core._coverage``)."""
    rgb = np.asarray(img, dtype=np.int16)
    r = rgb[..., 0]
    g = rgb[..., 1]
    b = rgb[..., 2]
    return (r - g > _RED_MARGIN) & (r - b > _RED_MARGIN) & (r < _RED_MAX_LUMA)


def measure_marks(
    *,
    student_png: bytes,
    ink_png: bytes | None,
    template_png: bytes,
    rects: list[list[float]],
) -> dict[str, Any]:
    """Score each option sub-region of one student answer crop.

    ``student_png``/``ink_png`` are the answer-region crop and its
    student-ink enhanced variant (``None`` when enhancement was
    unavailable); ``template_png`` is the same region rendered from the
    blank template. All are normalized to the template's pixel size —
    the pipeline renders student crops aligned to template geometry, so
    sizes normally already match.

    Returns ``{"scores": [{"red", "excess", "score"}, ...]}`` aligned
    with ``rects``. ``red`` is ink-tint coverage of the inset sub-rect;
    ``excess`` is student dark coverage minus the template's (printed
    outline) coverage, floored at zero; ``score`` is their max.
    """
    student = _png_image(student_png)
    template = _png_image(template_png)
    ink = _png_image(ink_png) if ink_png else None
    if student.size != template.size:
        student = student.resize(template.size, Image.Resampling.BILINEAR)
    if ink is not None and ink.size != template.size:
        ink = ink.resize(template.size, Image.Resampling.BILINEAR)
    tw, th = template.size
    template_gray = _luma(template)
    student_gray = _luma(student)
    ink_mask = _red_mask(ink) if ink is not None else None
    scores: list[dict[str, float]] = []
    for rect in rects:
        x0, y0, x1, y1 = _sub_rect(tw, th, list(rect))
        tpl_dark = float((template_gray[y0:y1, x0:x1] < _MEASURE_DARK_LUMA).mean())
        stu_dark = float((student_gray[y0:y1, x0:x1] < _MEASURE_DARK_LUMA).mean())
        excess = max(0.0, stu_dark - tpl_dark)
        red = float(ink_mask[y0:y1, x0:x1].mean()) if ink_mask is not None else 0.0
        scores.append(
            {
                "red": round(red, 6),
                "excess": round(excess, 6),
                "score": round(max(red, excess), 6),
            }
        )
    return {"scores": scores}


def marked_indices(scores: list[float]) -> list[int]:
    """Indices whose score reaches ``MARK_SCORE_THRESHOLD``."""
    return [i for i, s in enumerate(scores) if s >= MARK_SCORE_THRESHOLD]


# --- Sandbox request dispatch -----------------------------------------------

MAX_IMAGES_PER_REQUEST = 8
MAX_REGIONS_PER_REQUEST = 200


class MarksCoreError(ValueError):
    """Mark-analysis request is invalid or an image cannot be decoded."""


def _decode(b64: str, field: str) -> bytes:
    import base64

    try:
        return base64.b64decode(b64)
    except Exception:
        raise MarksCoreError(f"Invalid base64 for {field}.") from None


def run_request(request: dict[str, Any]) -> dict[str, Any]:
    """Dispatch one sandbox request; returns the JSON-able result body."""
    op = request.get("op")
    if op == "detect":
        image_b64 = request.get("image_b64")
        if not isinstance(image_b64, str):
            raise MarksCoreError("Missing image_b64.")
        img = _png_image(_decode(image_b64, "image_b64"))
        return {"regions": detect_option_regions(img)}
    if op == "detect_options":
        image_b64 = request.get("image_b64")
        if not isinstance(image_b64, str):
            raise MarksCoreError("Missing image_b64.")
        img = _png_image(_decode(image_b64, "image_b64"))
        return detect_option_layout(img)
    if op == "measure":
        student_b64 = request.get("student_b64")
        template_b64 = request.get("template_b64")
        ink_b64 = request.get("ink_b64")
        rects = request.get("rects")
        if not isinstance(student_b64, str) or not isinstance(template_b64, str):
            raise MarksCoreError("Missing student/template image.")
        if not isinstance(rects, list) or not rects:
            raise MarksCoreError("Missing rects.")
        if len(rects) > MAX_REGIONS_PER_REQUEST:
            raise MarksCoreError("Too many option regions.")
        clean_rects: list[list[float]] = []
        for entry in rects:
            if not isinstance(entry, list) or len(entry) != 4:
                raise MarksCoreError("Each region rect must be [x, y, w, h].")
            try:
                clean_rects.append([float(v) for v in entry])
            except (TypeError, ValueError):
                raise MarksCoreError("Region rect values must be numeric.") from None
        if ink_b64 is not None and not isinstance(ink_b64, str):
            raise MarksCoreError("Invalid ink_b64.")
        return measure_marks(
            student_png=_decode(student_b64, "student_b64"),
            ink_png=_decode(ink_b64, "ink_b64") if isinstance(ink_b64, str) else None,
            template_png=_decode(template_b64, "template_b64"),
            rects=clean_rects,
        )
    raise MarksCoreError(f"Unknown marks op: {op!r}")
