"""PDFium render/crop core — runs inside the resource-limited sandbox.

No Django imports: this module is loaded by ``apps.exams.render_sandbox``
in a fresh interpreter after rlimits are applied. All inputs arrive as
plain JSON-able dicts; outputs are base64 PNG strings.
"""

import base64
import io
from typing import Any

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter

from apps.exams import align_core, ink_core

MAX_RENDER_PIXELS = 4_000_000
MIN_DPI = 36.0
MAX_DPI = 300.0

# Normalized bleed margin added around each redacted identity region so
# scan skew and anti-aliased stroke edges cannot leave name/ID pixels
# visible outside the black box.
REDACT_PAD = 0.02


def _redact(img: Image.Image, rects: list[Any] | None) -> Image.Image:
    """Draw opaque black boxes over normalized ``[x, y, w, h]`` rects."""
    if not rects:
        return img
    draw = ImageDraw.Draw(img)
    px_w, px_h = img.size
    for rect in rects:
        try:
            x, y, w, h = (float(v) for v in rect)
        except (TypeError, ValueError):
            continue
        x0 = max(0.0, x - REDACT_PAD)
        y0 = max(0.0, y - REDACT_PAD)
        x1 = min(1.0, x + w + REDACT_PAD)
        y1 = min(1.0, y + h + REDACT_PAD)
        if x1 <= x0 or y1 <= y0:
            continue
        draw.rectangle([x0 * px_w, y0 * px_h, x1 * px_w, y1 * px_h], fill=(0, 0, 0))
    return img


class RenderCoreError(ValueError):
    """Render request is invalid or the PDF cannot be rasterized."""


def _clamped_dpi(dpi: float) -> float:
    return min(max(dpi, MIN_DPI), MAX_DPI)


def _scale_for(width_pt: float, height_pt: float, dpi: float) -> float:
    scale = dpi / 72.0
    px_w, px_h = width_pt * scale, height_pt * scale
    if px_w * px_h > MAX_RENDER_PIXELS:
        scale *= (MAX_RENDER_PIXELS / (px_w * px_h)) ** 0.5
    return scale


def _render_page(pdf: pdfium.PdfDocument, page_index: int, dpi: float) -> Image.Image:
    if page_index < 0 or page_index >= len(pdf):
        raise RenderCoreError("Page index out of range.")
    page = pdf[page_index]
    try:
        w_pt, h_pt = page.get_size()
        scale = _scale_for(float(w_pt), float(h_pt), _clamped_dpi(dpi))
        img: Image.Image = page.render(scale=scale).to_pil()
        return img.convert("RGB")
    finally:
        page.close()


def _png_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def page_sizes(pdf_bytes: bytes) -> list[dict[str, float]]:
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        sizes = []
        for i in range(len(pdf)):
            page = pdf[i]
            w, h = page.get_size()
            sizes.append({"width_pt": round(float(w), 2), "height_pt": round(float(h), 2)})
            page.close()
        return sizes
    finally:
        pdf.close()


def _align_to_template(
    scan_img: Image.Image,
    align_pdf_b64: str | None,
    align_page: int,
    dpi: float,
) -> tuple[Image.Image, Image.Image | None, align_core.AlignmentEstimate | None]:
    """Warp a scan-page render into template coordinate space.

    Renders the referenced template page at the same DPI, estimates the
    scan→template transform (rotation + translation; identity when
    confidence is low), and returns ``(image, template_img, estimate)``
    where ``image`` is the scan warped to the template pixel size (or
    the untouched scan when the estimate is not applied / unavailable).
    ``align_pdf_b64=None`` returns ``(scan_img, None, None)``.
    """
    if not align_pdf_b64:
        return scan_img, None, None
    template_pdf = pdfium.PdfDocument(base64.b64decode(align_pdf_b64))
    try:
        # A template revision can be replaced after packets were split;
        # if the referenced page no longer exists, degrade to the
        # unaligned scan (status quo) rather than failing the render.
        if align_page < 0 or align_page >= len(template_pdf):
            return scan_img, None, None
        template_img = _render_page(template_pdf, align_page, dpi)
    finally:
        template_pdf.close()
    estimate = align_core.estimate_alignment(scan_img, template_img)
    if not estimate.applied:
        # Low confidence: keep the scan exactly as rendered (status
        # quo) rather than resampling it into template space.
        return scan_img, template_img, estimate
    return (
        align_core.apply_alignment(scan_img, estimate, template_img.size),
        template_img,
        estimate,
    )


def _enhance_ink(
    img: Image.Image,
    template_img: Image.Image | None,
    estimate: align_core.AlignmentEstimate | None,
) -> Image.Image | None:
    """Student-ink enhanced variant, or ``None`` when not trustworthy.

    Enhancement requires the alignment estimate to have cleared the
    confidence floor — below it the scan↔template difference is
    dominated by misalignment, not handwriting, and tinting would hit
    printed text. The exception is a template page with effectively no
    printed ink: assuming the scan page actually corresponds to that
    template page (packet ``page_map``/batch order), there is no print
    to protect, so ``ink_core`` may enhance without alignment once
    ``template_is_blank`` clears — under a tighter coverage cap that
    still refuses page-sized foreign print. ``ink_core`` adds its own
    sanity guards (paper level, mask coverage) and may still return
    ``None``.
    """
    if template_img is None or estimate is None:
        return None
    if estimate.confidence < align_core.MIN_CONFIDENCE and not ink_core.template_is_blank(
        template_img
    ):
        return None
    return ink_core.enhance_ink(img, template_img)


def _masked_ink(
    img: Image.Image,
    template_img: Image.Image | None,
    estimate: align_core.AlignmentEstimate | None,
) -> Image.Image | None:
    """Student-ink-only variant, or ``None`` when not trustworthy.

    Same confidence gate as ``_enhance_ink`` — including its blank-
    template waiver: below the alignment floor the scan↔template
    difference is dominated by misregistration, not handwriting, so the
    mask would be meaningless — except on effectively blank template
    pages, where there is no printed content for misregistration to
    contaminate and ``ink_core``'s tighter blank-template coverage cap
    still refuses page-sized foreign print.
    """
    if template_img is None or estimate is None:
        return None
    if estimate.confidence < align_core.MIN_CONFIDENCE and not ink_core.template_is_blank(
        template_img
    ):
        return None
    return ink_core.masked_ink_image(img, template_img)


def render_page_png(
    pdf_bytes: bytes,
    page_index: int,
    dpi: float,
    align_pdf_b64: str | None = None,
    align_page: int = 0,
    ink: str | None = None,
    redact: list[Any] | None = None,
) -> str:
    """Return base64 PNG for one rendered page.

    ``ink="enhance"`` returns the student-ink enhanced variant (dark-red
    tint on handwriting) instead of the plain render; the original is
    never replaced — callers that want both render twice or use the
    crops op which returns both variants. ``redact`` is a list of
    normalized ``[x, y, w, h]`` rects (template space, post-alignment)
    painted opaque black — anonymous-grading identity redaction.
    """
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        img = _render_page(pdf, page_index, dpi)
    finally:
        pdf.close()
    template_img = None
    estimate = None
    if align_pdf_b64:
        img, template_img, estimate = _align_to_template(img, align_pdf_b64, align_page, dpi)
    if ink == "enhance":
        enhanced = _enhance_ink(img, template_img, estimate)
        if enhanced is not None:
            img = enhanced
    img = _redact(img, redact)
    return _png_b64(img)


# Masked answer crops are trimmed to the ink bounding box so the
# recognizer sees a tight single-line image; the luma cutoff matches
# the benchmark's ink threshold and the pad keeps stroke edges.
_MASK_INK_LUMA = 200
_MASK_TRIM_PAD = 4


def _trim_to_ink(img: Image.Image) -> Image.Image:
    """Crop ``img`` to its dark-pixel bounding box plus a small margin.

    Returns ``img`` unchanged when it contains no ink (blank answers
    stay full-size; blankness is judged separately by coverage).
    """
    gray = np.asarray(img.convert("L"))
    ys, xs = np.nonzero(gray < _MASK_INK_LUMA)
    if ys.size == 0:
        return img
    h, w = gray.shape
    box = (
        max(0, int(xs.min()) - _MASK_TRIM_PAD),
        max(0, int(ys.min()) - _MASK_TRIM_PAD),
        min(w, int(xs.max()) + _MASK_TRIM_PAD + 1),
        min(h, int(ys.max()) + _MASK_TRIM_PAD + 1),
    )
    return img.crop(box)


def extract_crops(
    pdf_bytes: bytes,
    *,
    page_index: int,
    regions: list[dict[str, Any]],
    rotation_degrees: float,
    dpi: float,
    align_pdf_b64: str | None = None,
    align_page: int = 0,
    with_ink: bool = False,
    with_mask: bool = False,
    blackout: bool = False,
) -> list[dict[str, Any]]:
    """Cut normalized regions from one rendered page.

    Returns ``[{kind, png_b64}]`` in region order; with ``with_ink``
    each entry also carries ``ink_png_b64`` — the student-ink enhanced
    variant of the same crop (absent when enhancement is unavailable,
    e.g. no template reference or failed sanity checks). With
    ``with_mask`` each entry also carries ``mask_png_b64`` — the
    student-ink-only variant (scan pixels on the ink mask, white
    elsewhere, trimmed to the ink bounding box) for recognizer input
    that must exclude printed content. ``blackout`` replaces every
    crop with a solid black image of the same size — anonymous-grading
    identity redaction; ink/mask variants are omitted.
    """
    targets = [r for r in regions if int(r.get("page", -1)) == page_index]
    if not targets:
        return []
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        img = _render_page(pdf, page_index, dpi)
    finally:
        pdf.close()
    # Manual rotation is applied to the raw scan FIRST: it corrects the
    # bulk scan↔template skew (up to ±10°), and the auto-aligner then
    # estimates only the residual (≤4°) against the template. Aligning
    # before rotating would let the estimator absorb the same skew the
    # manual setting corrects, after which the manual rotation would
    # re-apply it — double-counting the rotation.
    if rotation_degrees:
        img = img.rotate(
            -rotation_degrees,
            resample=Image.Resampling.BICUBIC,
            fillcolor=(255, 255, 255),
        )
    template_img = None
    estimate = None
    if align_pdf_b64:
        img, template_img, estimate = _align_to_template(img, align_pdf_b64, align_page, dpi)
    enhanced = _enhance_ink(img, template_img, estimate) if with_ink and not blackout else None
    masked = _masked_ink(img, template_img, estimate) if with_mask and not blackout else None
    px_w, px_h = img.size
    crops: list[dict[str, Any]] = []
    for region in targets:
        x, y, w, h = (float(v) for v in region["rect"])
        box = (
            max(0, int(x * px_w)),
            max(0, int(y * px_h)),
            min(px_w, int((x + w) * px_w)),
            min(px_h, int((y + h) * px_h)),
        )
        if box[2] <= box[0] or box[3] <= box[1]:
            raise RenderCoreError("Region resolves to an empty crop.")
        crop_img = img.crop(box)
        entry: dict[str, Any] = {
            "kind": str(region.get("kind", "region")),
            "png_b64": _png_b64(
                Image.new("RGB", crop_img.size, (0, 0, 0)) if blackout else crop_img
            ),
        }
        if with_ink and not blackout:
            entry["ink_png_b64"] = _png_b64(enhanced.crop(box)) if enhanced is not None else None
        if with_mask and not blackout:
            entry["mask_png_b64"] = (
                _png_b64(_trim_to_ink(masked.crop(box))) if masked is not None else None
            )
        crops.append(entry)
    return crops


def enhanced_pdf(
    pdf_bytes: bytes,
    dpi: float,
    align_pdf_b64: str | None,
    page_count: int,
    enhance: bool = True,
    redact: list[dict[str, Any]] | None = None,
) -> str:
    """Rasterize every page into an image-only PDF.

    Each page is rendered, aligned to the same-index template page and —
    when ``enhance`` — ink-enhanced where trustworthy, then re-encoded so
    PDF viewers (e.g. the grading workspace) consume it like the
    original scan. Pages the enhancer refuses stay as the aligned plain
    render. ``redact`` carries ``{"page": int, "rect": [x, y, w, h]}``
    entries (normalized template space); matching page images get
    opaque black boxes — anonymous-grading identity redaction. With
    ``enhance=False`` every page is the aligned plain render (the
    anonymous-grading non-ink packet variant).

    Pages are encoded and merged one at a time: holding every full-res
    RGB page (plus template renders and numpy masks) at once exceeds
    the sandbox memory cap on multi-page scans, so peak memory stays
    bounded to a single page regardless of document length.
    """
    redact_by_page: dict[int, list[Any]] = {}
    for entry in redact or []:
        if not isinstance(entry, dict):
            continue
        try:
            page_no = int(entry.get("page", -1))
        except (TypeError, ValueError):
            continue
        rect = entry.get("rect")
        if isinstance(rect, list) and len(rect) == 4:
            redact_by_page.setdefault(page_no, []).append(rect)
    pdf = pdfium.PdfDocument(pdf_bytes)
    writer = PdfWriter()
    produced = 0
    try:
        n = len(pdf) if page_count <= 0 else min(len(pdf), page_count)
        for i in range(n):
            img = _render_page(pdf, i, dpi)
            aligned, template_img, estimate = _align_to_template(img, align_pdf_b64, i, dpi)
            enhanced = _enhance_ink(aligned, template_img, estimate) if enhance else None
            page = enhanced if enhanced is not None else aligned
            page = _redact(page, redact_by_page.get(i))
            buf = io.BytesIO()
            page.save(buf, format="PDF", resolution=dpi)
            reader = PdfReader(io.BytesIO(buf.getvalue()))
            writer.add_page(reader.pages[0])
            reader.stream.close()
            produced += 1
            # Drop the page bitmaps before the next iteration so only
            # one rendered page (and its masks) is live at a time.
            del img, aligned, template_img, estimate, enhanced, page
    finally:
        pdf.close()
    if produced == 0:
        raise RenderCoreError("PDF has no pages to enhance.")
    out = io.BytesIO()
    writer.write(out)
    return base64.b64encode(out.getvalue()).decode("ascii")


def extract_packets(pdf_bytes: bytes, orders: list[list[int]]) -> list[str]:
    """Extract page subsets into new PDFs; returns base64 PDF strings.

    ``orders`` is a list of page-index lists (0-based, batch PDF order);
    each entry becomes one output PDF preserving the given order —
    including blank pages.
    """
    reader = PdfReader(io.BytesIO(pdf_bytes))
    page_count = len(reader.pages)
    packets: list[str] = []
    for order in orders:
        writer = PdfWriter()
        for idx in order:
            if idx < 0 or idx >= page_count:
                raise RenderCoreError("Packet page index out of range.")
            writer.add_page(reader.pages[idx])
        buf = io.BytesIO()
        writer.write(buf)
        packets.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    return packets


def run_request(request: dict[str, Any]) -> dict[str, Any]:
    """Dispatch one sandbox request; returns the JSON-able result body."""
    pdf_b64 = request.get("pdf_b64")
    if not isinstance(pdf_b64, str):
        raise RenderCoreError("Missing pdf_b64.")
    pdf_bytes = base64.b64decode(pdf_b64)
    op = request.get("op")
    if op == "sizes":
        return {"sizes": page_sizes(pdf_bytes)}
    align_pdf_b64 = request.get("align_pdf_b64")
    align_page = int(request.get("align_page", 0))
    ink = request.get("ink")
    redact = request.get("redact")
    redact_arg = redact if isinstance(redact, list) else None
    if op == "render":
        return {
            "png_b64": render_page_png(
                pdf_bytes,
                int(request.get("page", 0)),
                float(request.get("dpi", 150.0)),
                align_pdf_b64=align_pdf_b64 if isinstance(align_pdf_b64, str) else None,
                align_page=align_page,
                ink=ink if isinstance(ink, str) else None,
                redact=redact_arg,
            )
        }
    if op == "crops":
        return {
            "crops": extract_crops(
                pdf_bytes,
                page_index=int(request.get("page", 0)),
                regions=list(request.get("regions") or []),
                rotation_degrees=float(request.get("rotation_degrees", 0.0)),
                dpi=float(request.get("dpi", 150.0)),
                align_pdf_b64=align_pdf_b64 if isinstance(align_pdf_b64, str) else None,
                align_page=align_page,
                with_ink=bool(request.get("with_ink")),
                with_mask=bool(request.get("with_mask")),
                blackout=bool(request.get("blackout")),
            )
        }
    if op == "enhanced_pdf":
        return {
            "pdf_b64": enhanced_pdf(
                pdf_bytes,
                float(request.get("dpi", 150.0)),
                align_pdf_b64=align_pdf_b64 if isinstance(align_pdf_b64, str) else None,
                page_count=int(request.get("page_count", 0)),
                enhance=bool(request.get("enhance", True)),
                redact=redact_arg,
            )
        }
    if op == "extract_packets":
        orders = request.get("orders")
        if not isinstance(orders, list):
            raise RenderCoreError("Missing orders.")
        return {
            "packets": extract_packets(pdf_bytes, [[int(i) for i in order] for order in orders])
        }
    raise RenderCoreError(f"Unknown render op: {op!r}")
