"""Local OCR adapter boundary (P03-05, ADR 0019).

All RapidOCR/onnxruntime work runs in a resource-limited subprocess
(``apps.exams.ocr_sandbox`` via ``apps.exams.ocr_core``) so CPU,
memory, and wall-clock bounds apply to inference itself. The parent
enforces ``EXAM_OCR_TIMEOUT_SECONDS`` and polls the child's RSS
against ``EXAM_OCR_MAX_MEMORY_BYTES`` — the same dual enforcement as
``apps.exams.render`` (ADR 0018/0020).

This module also owns text normalization and roster-suggestion rules:
engine confidence and roster-match evidence stay separate concepts
(PLAN.md §3). Normalization never strips leading zeros; IDs compare
exactly after whitespace/case folding, names compare
case/whitespace-insensitively as supporting evidence only.
"""

import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from django.conf import settings

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_RSS_POLL_SECONDS = 0.2

ENGINE_NAME = "rapidocr_onnxruntime"

# Reads below this engine confidence do not count as match evidence;
# they stay visible on the IdentityRead for the instructor. 0.5 is a
# conservative floor for PP-OCRv4 line scores on clean printed crops —
# real-scan calibration is recorded in docs/PROGRESS.md (ADR 0019).
OCR_CONFIDENCE_FLOOR = 0.5


class OcrError(ValueError):
    """OCR could not be completed within its resource bounds."""


def _child_rss_bytes(pid: int) -> int | None:
    try:
        out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True, timeout=5)
        return int(out.strip()) * 1024
    except (subprocess.SubprocessError, ValueError):
        return None


def _run_in_sandbox(payload: dict[str, Any]) -> dict[str, Any]:
    """Run one OCR op in the rlimited child; return its result dict."""
    timeout = settings.EXAM_OCR_TIMEOUT_SECONDS
    max_memory = settings.EXAM_OCR_MAX_MEMORY_BYTES
    cmd = [
        sys.executable,
        "-m",
        "apps.exams.ocr_sandbox",
        str(max_memory),
        str(timeout),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=_BACKEND_ROOT,
    )
    try:
        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(payload).encode())
            proc.stdin.close()
        except BrokenPipeError:
            pass  # child died before reading; the exit status decides below
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                proc.kill()
                proc.wait()
                raise OcrError(f"OCR exceeded the {timeout}-second limit.")
            rss = _child_rss_bytes(proc.pid)
            if rss is not None and rss > max_memory:
                proc.kill()
                proc.wait()
                raise OcrError("OCR exceeded the memory limit.")
            time.sleep(_RSS_POLL_SECONDS)
        stdout = proc.stdout.read() if proc.stdout is not None else b""
        if proc.stderr is not None:
            proc.stderr.read()
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
    result: object = None
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None
    if proc.returncode != 0 or not isinstance(result, dict):
        raise OcrError("OCR could not be completed.")
    if not result.get("ok"):
        raise OcrError(str(result.get("error") or "OCR could not be completed."))
    inner = result.get("result")
    return inner if isinstance(inner, dict) else {}


def engine_version() -> str:
    """Engine package version recorded on IdentityRead rows."""
    result = _run_in_sandbox({"op": "info"})
    version = result.get("engine_version")
    return str(version) if version else "unknown"


def recognize_crops(pngs: list[bytes]) -> list[dict[str, Any]]:
    """Run OCR on crop PNGs; returns per-image result dicts in order.

    Each result is ``{text, confidence, lines, error?}``; a per-image
    engine failure comes back as an error entry rather than raising —
    the caller records it on that crop's IdentityRead.
    """
    if not pngs:
        return []
    result = _run_in_sandbox(
        {
            "op": "recognize",
            "images_b64": [base64.b64encode(p).decode("ascii") for p in pngs],
        }
    )
    results = result.get("results")
    if not isinstance(results, list) or len(results) != len(pngs):
        raise OcrError("OCR returned an inconsistent result set.")
    return [r for r in results if isinstance(r, dict)]


# --- Text normalization and roster-suggestion rules ----------------------

_WS_RE = re.compile(r"\s+")


def normalize_id(text: str) -> str:
    """ID comparison form: whitespace removed, case-folded.

    Leading zeros are preserved — ``00123`` and ``123`` never merge.
    """
    return _WS_RE.sub("", text).casefold()


def normalize_name(text: str) -> str:
    """Name comparison form: case-folded, whitespace collapsed."""
    return _WS_RE.sub(" ", text.strip()).casefold()


def confidence_usable(confidence: float | None) -> bool:
    """A read is match evidence only at or above the confidence floor.

    ``None`` (engine gave no score, e.g. stub adapters in tests) is
    treated as usable — absence of a score is not low confidence.
    """
    return confidence is None or confidence >= OCR_CONFIDENCE_FLOOR
