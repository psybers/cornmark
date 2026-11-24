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

from PIL import Image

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


def _recognize_one(png_bytes: bytes) -> dict[str, Any]:
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    result = _get_engine()(img)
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


def recognize(images_b64: list[str]) -> list[dict[str, Any]]:
    """Run OCR on each PNG; per-image failures become error entries."""
    if len(images_b64) > MAX_CROPS_PER_REQUEST:
        raise OcrCoreError(f"Too many crops in one OCR request (max {MAX_CROPS_PER_REQUEST}).")
    results: list[dict[str, Any]] = []
    for b64 in images_b64:
        try:
            png_bytes = base64.b64decode(b64)
            results.append(_recognize_one(png_bytes))
        except Exception as exc:
            # Per-crop failure is data, not a crash: the read records the
            # error and the packet's other crops still produce evidence.
            results.append(
                {"text": "", "confidence": None, "lines": [], "error": type(exc).__name__}
            )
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
        return {"results": recognize(images)}
    raise OcrCoreError(f"Unknown OCR op: {op!r}")
