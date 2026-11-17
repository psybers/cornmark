"""Server-side PDF page rendering and identity-crop extraction (P03-02).

Uses pypdfium2 (PDFium, BSD-3) per ADR 0020. Rendering is bounded: a
hard pixel cap keeps memory predictable. Rotation/alignment correction
is applied around the page center before cropping so instructor-marked
normalized regions stay valid.
"""

import io
from dataclasses import dataclass
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

# Bound rendered pixels so a huge MediaBox can't exhaust worker memory.
MAX_RENDER_PIXELS = 4_000_000
DEFAULT_DPI = 150.0
MAX_DPI = 300.0
MIN_DPI = 36.0


class RenderError(ValueError):
    """PDF could not be rendered or a requested page/region is invalid."""


@dataclass(frozen=True)
class PageSize:
    width_pt: float
    height_pt: float


def page_sizes(pdf_bytes: bytes) -> list[PageSize]:
    """Return each page's MediaBox size in PDF points."""
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        sizes = []
        for i in range(len(pdf)):
            page = pdf[i]
            w, h = page.get_size()
            sizes.append(PageSize(width_pt=float(w), height_pt=float(h)))
            page.close()
        return sizes
    finally:
        pdf.close()


def _clamped_dpi(dpi: float) -> float:
    return min(max(dpi, MIN_DPI), MAX_DPI)


def _scale_for(width_pt: float, height_pt: float, dpi: float) -> float:
    scale = dpi / 72.0
    px_w, px_h = width_pt * scale, height_pt * scale
    if px_w * px_h > MAX_RENDER_PIXELS:
        scale *= (MAX_RENDER_PIXELS / (px_w * px_h)) ** 0.5
    return scale


def _render_page(pdf_bytes: bytes, page_index: int, dpi: float) -> Image.Image:
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        if page_index < 0 or page_index >= len(pdf):
            raise RenderError("Page index out of range.")
        page = pdf[page_index]
        try:
            w_pt, h_pt = page.get_size()
            scale = _scale_for(float(w_pt), float(h_pt), _clamped_dpi(dpi))
            img: Image.Image = page.render(scale=scale).to_pil()
            return img.convert("RGB")
        finally:
            page.close()
    finally:
        pdf.close()


def render_page_png(pdf_bytes: bytes, page_index: int, *, dpi: float = DEFAULT_DPI) -> bytes:
    """Render one page to PNG bytes (0-based index)."""
    img = _render_page(pdf_bytes, page_index, dpi)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def extract_crops(
    pdf_bytes: bytes,
    *,
    page_index: int,
    regions: list[dict[str, Any]],
    rotation_degrees: float = 0.0,
    dpi: float = DEFAULT_DPI,
) -> list[tuple[str, bytes]]:
    """Render ``page_index`` once and cut each normalized region on it.

    ``regions`` entries carry ``kind`` and ``rect`` ``[x, y, w, h]`` in
    normalized top-left coordinates. ``rotation_degrees`` is applied
    around the page center before cropping. Returns ``(kind, png_bytes)``
    pairs in region order.
    """
    targets = [r for r in regions if int(r.get("page", -1)) == page_index]
    if not targets:
        return []
    img = _render_page(pdf_bytes, page_index, dpi)
    if rotation_degrees:
        img = img.rotate(
            -rotation_degrees,
            resample=Image.Resampling.BICUBIC,
            fillcolor=(255, 255, 255),
        )
    px_w, px_h = img.size
    crops: list[tuple[str, bytes]] = []
    for region in targets:
        x, y, w, h = (float(v) for v in region["rect"])
        box = (
            max(0, int(x * px_w)),
            max(0, int(y * px_h)),
            min(px_w, int((x + w) * px_w)),
            min(px_h, int((y + h) * px_h)),
        )
        if box[2] <= box[0] or box[3] <= box[1]:
            raise RenderError("Region resolves to an empty crop.")
        crop = img.crop(box)
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        crops.append((str(region.get("kind", "region")), buf.getvalue()))
    return crops


def template_page_dimensions(pdf_bytes: bytes) -> list[dict[str, Any]]:
    """Page dimensions in points for template storage/validation."""
    return [
        {"width_pt": round(s.width_pt, 2), "height_pt": round(s.height_pt, 2)}
        for s in page_sizes(pdf_bytes)
    ]
