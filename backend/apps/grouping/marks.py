"""Mark-region analysis boundary (ADR 0049).

All numpy/PIL mark work — option-box detection on the blank template
region and per-option mark measurement on student answer crops — runs
in a resource-limited subprocess (``apps.grouping.marks_sandbox`` via
``apps.grouping.marks_core``) so CPU, memory, and wall-clock bounds
apply, mirroring ``apps.exams.render``/``apps.exams.ocr``.
"""

import base64
import json
import sys
from pathlib import Path
from typing import Any

from django.conf import settings

from apps.core.proc import (
    SandboxMemoryError,
    SandboxTimeoutError,
    run_sandboxed,
)
from apps.grouping import marks_core

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class MarksError(ValueError):
    """Mark analysis could not be completed within its resource bounds."""


def _run_in_sandbox(payload: dict[str, Any]) -> dict[str, Any]:
    """Run one marks op in the rlimited child; return its result dict."""
    timeout = settings.GROUPING_MARKS_TIMEOUT_SECONDS
    max_memory = settings.GROUPING_MARKS_MAX_MEMORY_BYTES
    cmd = [
        sys.executable,
        "-m",
        "apps.grouping.marks_sandbox",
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
        raise MarksError(f"Mark analysis exceeded the {timeout}-second limit.") from None
    except SandboxMemoryError:
        raise MarksError("Mark analysis exceeded the memory limit.") from None
    lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
    result: object = None
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None
    if returncode != 0 or not isinstance(result, dict):
        raise MarksError("Mark analysis could not be completed.")
    if not result.get("ok"):
        raise MarksError(str(result.get("error") or "Mark analysis could not be completed."))
    inner = result.get("result")
    return inner if isinstance(inner, dict) else {}


def detect_regions(region_png: bytes) -> list[list[float]]:
    """Detect candidate option-box rects in a template region PNG.

    Returns normalized ``[x, y, w, h]`` rects (0-1 of the image) in
    reading order — the order the question's ``options`` list maps to.
    """
    result = _run_in_sandbox(
        {"op": "detect", "image_b64": base64.b64encode(region_png).decode("ascii")}
    )
    regions = result.get("regions")
    if not isinstance(regions, list):
        raise MarksError("Detection returned an inconsistent result.")
    rects: list[list[float]] = []
    for entry in regions:
        if isinstance(entry, list) and len(entry) == 4:
            try:
                rects.append([float(v) for v in entry])
            except (TypeError, ValueError):
                continue
    return rects


def measure_marks(
    *,
    student_png: bytes,
    ink_png: bytes | None,
    template_png: bytes,
    rects: list[list[float]],
) -> dict[str, Any]:
    """Score each option sub-region of one student answer crop.

    Returns ``{"scores": [{"red", "excess", "score"}, ...]}`` aligned
    with ``rects`` — see ``marks_core.measure_marks``.
    """
    payload: dict[str, Any] = {
        "op": "measure",
        "student_b64": base64.b64encode(student_png).decode("ascii"),
        "template_b64": base64.b64encode(template_png).decode("ascii"),
        "rects": rects,
    }
    if ink_png:
        payload["ink_b64"] = base64.b64encode(ink_png).decode("ascii")
    result = _run_in_sandbox(payload)
    scores = result.get("scores")
    if not isinstance(scores, list):
        raise MarksError("Mark measurement returned an inconsistent result.")
    return {"scores": [s for s in scores if isinstance(s, dict)]}


def marked_indices(scores: list[float]) -> list[int]:
    """Indices whose mark score reaches the threshold (marks_core rule)."""
    return marks_core.marked_indices(scores)
