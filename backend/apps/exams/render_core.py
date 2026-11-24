"""PDFium render/crop core — runs inside the resource-limited sandbox.

No Django imports: this module is loaded by ``apps.exams.render_sandbox``
in a fresh interpreter after rlimits are applied. All inputs arrive as
plain JSON-able dicts; outputs are base64 PNG strings.
"""

import base64
import io
from typing import Any

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader, PdfWriter

from apps.exams import align_core

MAX_RENDER_PIXELS = 4_000_000
MIN_DPI = 36.0
MAX_DPI = 300.0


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
) -> Image.Image:
    """Warp a scan-page render into template coordinate space.

    Renders the referenced template page at the same DPI, estimates the
    scan→template transform (rotation + translation; identity when
    confidence is low), and returns the scan warped to the template
    pixel size. ``align_pdf_b64=None`` returns the scan unchanged.
    """
    if not align_pdf_b64:
        return scan_img
    template_pdf = pdfium.PdfDocument(base64.b64decode(align_pdf_b64))
    try:
        # A template revision can be replaced after packets were split;
        # if the referenced page no longer exists, degrade to the
        # unaligned scan (status quo) rather than failing the render.
        if align_page < 0 or align_page >= len(template_pdf):
            return scan_img
        template_img = _render_page(template_pdf, align_page, dpi)
    finally:
        template_pdf.close()
    estimate = align_core.estimate_alignment(scan_img, template_img)
    if not estimate.applied:
        # Low confidence: keep the scan exactly as rendered (status
        # quo) rather than resampling it into template space.
        return scan_img
    return align_core.apply_alignment(scan_img, estimate, template_img.size)


def render_page_png(
    pdf_bytes: bytes,
    page_index: int,
    dpi: float,
    align_pdf_b64: str | None = None,
    align_page: int = 0,
) -> str:
    """Return base64 PNG for one rendered page."""
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        img = _render_page(pdf, page_index, dpi)
    finally:
        pdf.close()
    if align_pdf_b64:
        img = _align_to_template(img, align_pdf_b64, align_page, dpi)
    return _png_b64(img)


def extract_crops(
    pdf_bytes: bytes,
    *,
    page_index: int,
    regions: list[dict[str, Any]],
    rotation_degrees: float,
    dpi: float,
    align_pdf_b64: str | None = None,
    align_page: int = 0,
) -> list[dict[str, str]]:
    """Cut normalized regions from one rendered page → [{kind, png_b64}]."""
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
    if align_pdf_b64:
        img = _align_to_template(img, align_pdf_b64, align_page, dpi)
    px_w, px_h = img.size
    crops: list[dict[str, str]] = []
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
        crops.append(
            {
                "kind": str(region.get("kind", "region")),
                "png_b64": _png_b64(img.crop(box)),
            }
        )
    return crops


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
    if op == "render":
        return {
            "png_b64": render_page_png(
                pdf_bytes,
                int(request.get("page", 0)),
                float(request.get("dpi", 150.0)),
                align_pdf_b64=align_pdf_b64 if isinstance(align_pdf_b64, str) else None,
                align_page=align_page,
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
