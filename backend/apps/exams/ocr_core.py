"""OCR core — runs inside the resource-limited sandbox (P03-05, ADR 0019).

No Django imports: loaded by ``apps.exams.ocr_sandbox`` in a fresh
interpreter after rlimits are applied. Input is a list of base64 PNG
crops; output is per-image ``{text, confidence, lines}`` dicts. The
RapidOCR engine is imported lazily inside ``_get_engine`` so the
sandbox's rlimits are in place before the ONNX runtime maps models.
"""

import base64
import io
from typing import Any

from PIL import Image, ImageChops

MAX_CROPS_PER_REQUEST = 40


class OcrCoreError(ValueError):
    """OCR request is invalid or the engine failed."""


_engine: Any = None


def _get_engine() -> Any:
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR

        _engine = RapidOCR()
    return _engine


def engine_version() -> str:
    """Engine package version recorded on every IdentityRead."""
    import importlib.metadata

    try:
        return importlib.metadata.version("rapidocr")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _recognize_one(png_bytes: bytes, *, line_only: bool = False) -> dict[str, Any]:
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    # line_only skips detection and orientation classification and feeds
    # the whole crop to the recognizer: the detector fails on tiny
    # sparse handwriting — the Phase 11 benchmark showed masked+rec-only
    # roughly doubles short-answer coverage and triples recall
    # (benchmarks/answer-grouping).
    result = _get_engine()(img, use_det=False, use_cls=False) if line_only else _get_engine()(img)
    txts = getattr(result, "txts", None) or ()
    scores = getattr(result, "scores", None) or ()
    lines: list[dict[str, Any]] = []
    for i, raw_text in enumerate(txts):
        text = str(raw_text).strip()
        if not text:
            continue
        score = scores[i] if i < len(scores) else None
        lines.append(
            {
                "text": text,
                "confidence": round(float(score), 4) if score is not None else None,
            }
        )
    text = "\n".join(line["text"] for line in lines)
    scored = [line["confidence"] for line in lines if line["confidence"] is not None]
    confidence = round(sum(scored) / len(scored), 4) if scored else None
    return {"text": text, "confidence": confidence, "lines": lines}


RECOGNIZE_MODES = ("full", "line")


def recognize(images_b64: list[str], mode: str = "full") -> list[dict[str, Any]]:
    """Run OCR on each PNG; per-image failures become error entries.

    ``mode="line"`` skips detection/classification and recognizes each
    image as a single text line — for short-answer crops where the
    detector is the failure point.
    """
    if mode not in RECOGNIZE_MODES:
        raise OcrCoreError(f"Unknown recognize mode: {mode!r}")
    if len(images_b64) > MAX_CROPS_PER_REQUEST:
        raise OcrCoreError(f"Too many crops in one OCR request (max {MAX_CROPS_PER_REQUEST}).")
    line_only = mode == "line"
    results: list[dict[str, Any]] = []
    for b64 in images_b64:
        try:
            png_bytes = base64.b64decode(b64)
            results.append(_recognize_one(png_bytes, line_only=line_only))
        except Exception as exc:
            # Per-crop failure is data, not a crash: the read records the
            # error and the packet's other crops still produce evidence.
            results.append(
                {"text": "", "confidence": None, "lines": [], "error": type(exc).__name__}
            )
    return results


# --- Crop ink assessment (answer-grouping blank detection, P12-01) -------
#
# ``assess`` is engine-free: it measures pixel statistics so the caller
# can decide whether a crop contains a response at all. Two metrics are
# returned per image:
#
# - ``dark_coverage``: fraction of pixels whose luminance is below
#   ``_DARK_LUMA`` — a generic "marks present" signal on plain crops.
# - ``red_coverage``: fraction of pixels matching the student-ink tint
#   signature (``ink_core`` tints detected handwriting dark red while
#   leaving printed content untouched). On ink-enhanced crops this
#   isolates student marks from printed form text.
_DARK_LUMA = 128
_RED_MARGIN = 30
_RED_MAX_LUMA = 235


def _coverage(img: Image.Image) -> dict[str, float]:
    rgb = img.convert("RGB")
    total = max(1, rgb.width * rgb.height)
    gray = rgb.convert("L")
    hist = gray.histogram()
    dark = sum(hist[:_DARK_LUMA]) / total
    r_ch, g_ch, b_ch = rgb.split()
    # Red-ish = R exceeds both G and B by the margin, and the pixel is
    # not near-white (paper shows through as bright).
    rg = ImageChops.subtract(r_ch, g_ch).point(lambda v: 255 if v > _RED_MARGIN else 0)
    rb = ImageChops.subtract(r_ch, b_ch).point(lambda v: 255 if v > _RED_MARGIN else 0)
    rr = r_ch.point(lambda v: 255 if v < _RED_MAX_LUMA else 0)
    mask = ImageChops.multiply(ImageChops.multiply(rg, rb), rr)
    red_hist = mask.histogram()
    return {
        "dark_coverage": round(dark, 6),
        "red_coverage": round(red_hist[255] / total, 6),
    }


def assess(images_b64: list[str]) -> list[dict[str, Any]]:
    """Pixel statistics per PNG; per-image failures become error entries."""
    if len(images_b64) > MAX_CROPS_PER_REQUEST:
        raise OcrCoreError(f"Too many crops in one OCR request (max {MAX_CROPS_PER_REQUEST}).")
    results: list[dict[str, Any]] = []
    for b64 in images_b64:
        try:
            png_bytes = base64.b64decode(b64)
            img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            results.append(_coverage(img))
        except Exception as exc:
            results.append({"error": type(exc).__name__})
    return results


def run_request(request: dict[str, Any]) -> dict[str, Any]:
    """Dispatch one sandbox request; returns the JSON-able result body."""
    op = request.get("op")
    if op == "info":
        return {"engine": "rapidocr", "engine_version": engine_version()}
    if op == "recognize":
        images = request.get("images_b64")
        if not isinstance(images, list) or not all(isinstance(i, str) for i in images):
            raise OcrCoreError("Missing images_b64 list.")
        mode = request.get("mode", "full")
        return {"results": recognize(images, mode if isinstance(mode, str) else "")}
    if op == "assess":
        images = request.get("images_b64")
        if not isinstance(images, list) or not all(isinstance(i, str) for i in images):
            raise OcrCoreError("Missing images_b64 list.")
        return {"results": assess(images)}
    raise OcrCoreError(f"Unknown OCR op: {op!r}")
