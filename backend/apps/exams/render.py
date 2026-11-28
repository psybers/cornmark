"""Server-side PDF page rendering and identity-crop extraction (P03-02).

All pypdfium2/Pillow work runs in a resource-limited subprocess
(``apps.exams.render_sandbox`` via ``apps.exams.render_core``) so CPU,
memory, and wall-clock bounds apply to rasterization itself — PLAN.md
§4 requires PDF processing under resource limits, and Celery prefork
workers are daemonic (no ``multiprocessing`` children). The parent
enforces ``EXAM_RENDER_TIMEOUT_SECONDS`` and polls the child's RSS
against ``EXAM_RENDER_MAX_MEMORY_BYTES``; the child applies
``RLIMIT_CPU`` plus best-effort ``RLIMIT_AS``/``RLIMIT_DATA`` (the same
dual enforcement as ``apps.lms.pdf``, ADR 0018/0020).

Rotation/alignment correction is applied around the page center before
cropping so instructor-marked normalized regions stay valid.
"""

import base64
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings

from apps.core.proc import (
    SandboxMemoryError,
    SandboxTimeoutError,
    run_sandboxed,
)

# ``python -m apps.exams.render_sandbox`` resolves ``apps`` from the
# backend root regardless of the worker's cwd.
_BACKEND_ROOT = Path(__file__).resolve().parents[2]
# Backwards-compatible public constants; the authoritative caps live in
# render_core inside the sandbox.
DEFAULT_DPI = 150.0
MAX_DPI = 300.0


class RenderError(ValueError):
    """PDF could not be rendered or a requested page/region is invalid."""


@dataclass(frozen=True)
class PageSize:
    width_pt: float
    height_pt: float


def _run_in_sandbox(payload: dict[str, Any]) -> dict[str, Any]:
    """Run one render op in the rlimited child; return its result dict."""
    timeout = settings.EXAM_RENDER_TIMEOUT_SECONDS
    max_memory = settings.EXAM_RENDER_MAX_MEMORY_BYTES
    cmd = [
        sys.executable,
        "-m",
        "apps.exams.render_sandbox",
        str(max_memory),
        str(timeout),
    ]
    try:
        stdout, _stderr, returncode = run_sandboxed(
            cmd,
            json.dumps(payload).encode(),
            timeout=timeout,
            max_rss_bytes=max_memory,
            cwd=_BACKEND_ROOT,
        )
    except SandboxTimeoutError:
        raise RenderError(f"PDF rendering exceeded the {timeout}-second limit.") from None
    except SandboxMemoryError:
        raise RenderError("PDF rendering exceeded the memory limit.") from None
    lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
    result: object = None
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None
    if returncode != 0 or not isinstance(result, dict):
        raise RenderError("PDF could not be rendered.")
    if not result.get("ok"):
        raise RenderError(str(result.get("error") or "PDF could not be rendered."))
    inner = result.get("result")
    return inner if isinstance(inner, dict) else {}


def _payload(pdf_bytes: bytes, **fields: Any) -> dict[str, Any]:
    return {
        "pdf_b64": base64.b64encode(pdf_bytes).decode("ascii"),
        **fields,
    }


def page_sizes(pdf_bytes: bytes) -> list[PageSize]:
    """Return each page's MediaBox size in PDF points."""
    result = _run_in_sandbox(_payload(pdf_bytes, op="sizes"))
    sizes = result.get("sizes")
    if not isinstance(sizes, list):
        raise RenderError("PDF page geometry could not be determined.")
    return [
        PageSize(width_pt=float(s["width_pt"]), height_pt=float(s["height_pt"]))
        for s in sizes
        if isinstance(s, dict)
    ]


def render_page_png(
    pdf_bytes: bytes,
    page_index: int,
    *,
    dpi: float = DEFAULT_DPI,
    align_pdf: bytes | None = None,
    align_page: int = 0,
    ink: str | None = None,
    redact: list[list[float]] | None = None,
) -> bytes:
    """Render one page to PNG bytes (0-based index).

    ``align_pdf``/``align_page`` optionally reference a template PDF
    page: the rendered scan page is warped into the template's
    coordinate space (rotation + translation estimated inside the
    sandbox, identity when confidence is low) so normalized regions
    and overlays land correctly. Pass the template PDF for packet
    scans; omit for template/batch renders.

    ``ink="enhance"`` returns the student-ink enhanced variant (hand-
    writing tinted dark red) of the same render; the plain variant is
    unchanged and never replaced. ``redact`` lists normalized
    ``[x, y, w, h]`` rects painted opaque black after alignment —
    anonymous-grading identity redaction.
    """
    result = _run_in_sandbox(
        _payload(
            pdf_bytes,
            op="render",
            page=page_index,
            dpi=dpi,
            align_pdf_b64=(
                base64.b64encode(align_pdf).decode("ascii") if align_pdf is not None else None
            ),
            align_page=align_page,
            ink=ink,
            redact=redact,
        )
    )
    png_b64 = result.get("png_b64")
    if not isinstance(png_b64, str):
        raise RenderError("PDF page could not be rendered.")
    return base64.b64decode(png_b64)


def extract_crops(
    pdf_bytes: bytes,
    *,
    page_index: int,
    regions: list[dict[str, Any]],
    rotation_degrees: float = 0.0,
    dpi: float = DEFAULT_DPI,
    align_pdf: bytes | None = None,
    align_page: int = 0,
    with_ink: bool = False,
    with_mask: bool = False,
    blackout: bool = False,
) -> list[dict[str, Any]]:
    """Render ``page_index`` once and cut each normalized region on it.

    ``regions`` entries carry ``kind`` and ``rect`` ``[x, y, w, h]`` in
    normalized top-left coordinates. ``rotation_degrees`` is applied
    around the page center before alignment and cropping (manual skew
    correction first; the aligner then estimates only the residual).
    ``align_pdf``/``align_page``
    optionally reference a template PDF page to deskew/align the
    (already manually rotated) scan render into template space
    (identity transform on low confidence). ``with_ink`` additionally
    returns an ``ink_png`` student-ink enhanced variant per crop
    (``None`` when enhancement is unavailable). ``with_mask``
    additionally returns a ``mask_png`` student-ink-only variant —
    scan pixels on the ink mask over white, trimmed to the ink
    bounding box — for recognizer input that must exclude printed
    template content. ``blackout`` replaces every crop with a solid
    black image of the same size (anonymous-grading identity
    redaction). Returns ``{kind, png, ink_png, mask_png}`` dicts in
    region order.
    """
    if not regions:
        return []
    result = _run_in_sandbox(
        _payload(
            pdf_bytes,
            op="crops",
            page=page_index,
            regions=regions,
            rotation_degrees=rotation_degrees,
            dpi=dpi,
            align_pdf_b64=(
                base64.b64encode(align_pdf).decode("ascii") if align_pdf is not None else None
            ),
            align_page=align_page,
            with_ink=with_ink,
            with_mask=with_mask,
            blackout=blackout,
        )
    )
    crops = result.get("crops")
    if not isinstance(crops, list):
        raise RenderError("PDF crops could not be extracted.")
    out: list[dict[str, Any]] = []
    for c in crops:
        if not isinstance(c, dict) or not c.get("png_b64"):
            continue
        ink_png_b64 = c.get("ink_png_b64")
        mask_png_b64 = c.get("mask_png_b64")
        out.append(
            {
                "kind": str(c.get("kind", "region")),
                "png": base64.b64decode(str(c["png_b64"])),
                "ink_png": (
                    base64.b64decode(str(ink_png_b64))
                    if isinstance(ink_png_b64, str) and ink_png_b64
                    else None
                ),
                "mask_png": (
                    base64.b64decode(str(mask_png_b64))
                    if isinstance(mask_png_b64, str) and mask_png_b64
                    else None
                ),
            }
        )
    return out


def render_enhanced_pdf(
    pdf_bytes: bytes,
    *,
    page_count: int,
    align_pdf: bytes | None = None,
    dpi: float = DEFAULT_DPI,
    enhance: bool = True,
    redact: list[dict[str, Any]] | None = None,
) -> bytes:
    """Rasterize every page into an image-only PDF.

    Returns an image-only PDF (one page per input page, same order) so
    PDF viewers render the dark-red handwriting tint exactly like the
    per-page PNG variant. ``align_pdf`` is the template PDF used as the
    ink-mask reference (packet scans); pass ``None`` to enhance without
    a template (all pages stay plain). ``enhance=False`` skips the
    ink-mask pass entirely (aligned plain render). ``redact`` carries
    ``{"page": int, "rect": [x, y, w, h]}`` entries painted opaque
    black — anonymous-grading identity redaction.
    """
    result = _run_in_sandbox(
        _payload(
            pdf_bytes,
            op="enhanced_pdf",
            dpi=dpi,
            align_pdf_b64=(
                base64.b64encode(align_pdf).decode("ascii") if align_pdf is not None else None
            ),
            page_count=page_count,
            enhance=enhance,
            redact=redact,
        )
    )
    pdf_b64 = result.get("pdf_b64")
    if not isinstance(pdf_b64, str):
        raise RenderError("Enhanced PDF could not be rendered.")
    return base64.b64decode(pdf_b64)


def extract_packet_pdfs(pdf_bytes: bytes, orders: list[list[int]]) -> list[bytes]:
    """Split ``pdf_bytes`` into per-order PDFs inside the sandbox.

    Each entry of ``orders`` is an ordered list of 0-based source page
    indices; returns the packet PDFs in the same order. Used for batch
    splitting (P03-03) and page-order correction.
    """
    result = _run_in_sandbox(_payload(pdf_bytes, op="extract_packets", orders=orders))
    packets = result.get("packets")
    if not isinstance(packets, list):
        raise RenderError("PDF packets could not be extracted.")
    return [base64.b64decode(str(p)) for p in packets]


def template_page_dimensions(pdf_bytes: bytes) -> list[dict[str, float]]:
    """Page dimensions in points for template storage/validation."""
    return [{"width_pt": s.width_pt, "height_pt": s.height_pt} for s in page_sizes(pdf_bytes)]
