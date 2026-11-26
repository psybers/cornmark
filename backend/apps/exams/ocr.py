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
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from django.conf import settings

from apps.core.proc import (
    SandboxMemoryError,
    SandboxTimeoutError,
    run_sandboxed,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]

ENGINE_NAME = "rapidocr"

# Reads below this engine confidence do not count as match evidence;
# they stay visible on the IdentityRead for the instructor. 0.5 is a
# conservative floor carried over from PP-OCRv4 line scores —
# real-scan calibration is recorded in docs/PROGRESS.md (ADR 0019/0037).
OCR_CONFIDENCE_FLOOR = 0.5


class OcrError(ValueError):
    """OCR could not be completed within its resource bounds."""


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
    try:
        stdout, _stderr, returncode = run_sandboxed(
            cmd,
            json.dumps(payload).encode(),
            timeout=timeout,
            max_rss_bytes=max_memory,
            cwd=_BACKEND_ROOT,
        )
    except SandboxTimeoutError:
        raise OcrError(f"OCR exceeded the {timeout}-second limit.") from None
    except SandboxMemoryError:
        raise OcrError("OCR exceeded the memory limit.") from None
    lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
    result: object = None
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None
    if returncode != 0 or not isinstance(result, dict):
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


def recognize_crops(
    pngs: list[bytes], *, tag: str = "identity", mode: str = "full"
) -> list[dict[str, Any]]:
    """Run OCR on crop PNGs; returns per-image result dicts in order.

    Each result is ``{text, confidence, lines, error?}``; a per-image
    engine failure comes back as an error entry rather than raising —
    the caller records it on that crop's IdentityRead. ``tag`` labels
    the call's purpose in the sandbox payload (ignored by the engine;
    tests use it to distinguish probe calls from packet reads).
    ``mode="line"`` skips detection/classification and recognizes each
    image as a single text line — for short-answer crops where the
    detector is the failure point.
    """
    if not pngs:
        return []
    result = _run_in_sandbox(
        {
            "op": "recognize",
            "tag": tag,
            "mode": mode,
            "images_b64": [base64.b64encode(p).decode("ascii") for p in pngs],
        }
    )
    results = result.get("results")
    if not isinstance(results, list) or len(results) != len(pngs):
        raise OcrError("OCR returned an inconsistent result set.")
    return [r for r in results if isinstance(r, dict)]


def assess_crops(pngs: list[bytes]) -> list[dict[str, Any]]:
    """Pixel-statistics assessment for crop PNGs (no engine run).

    Returns per-image ``{dark_coverage, red_coverage}`` dicts in order;
    a per-image failure comes back as an ``{"error": ...}`` entry. Used
    by answer grouping for blank detection — blank is a coverage
    judgment, never inferred from recognition failure (contract §3).
    """
    if not pngs:
        return []
    result = _run_in_sandbox(
        {
            "op": "assess",
            "images_b64": [base64.b64encode(p).decode("ascii") for p in pngs],
        }
    )
    results = result.get("results")
    if not isinstance(results, list) or len(results) != len(pngs):
        raise OcrError("Crop assessment returned an inconsistent result set.")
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


# --- Approximate roster matching ------------------------------------------
#
# Exact normalized ID/name matches are decided in
# ``apps.exams.matching.compute_packet_suggestion``; these helpers score
# *approximate* similarity for packets with no exact evidence. Scores
# are ranking signals for an instructor-facing suggestion only — they
# never confirm a packet (PLAN.md §3, ADR 0019/0023).

# A candidate must reach this combined score and beat the runner-up by
# APPROX_MARGIN_MIN to be suggested. Calibrated on the 72-page real-scan
# evaluation (docs/PROGRESS.md P03-05); revisit with more fixture sets.
APPROX_SCORE_MIN = 0.72
APPROX_MARGIN_MIN = 0.12
_ID_WEIGHT = 0.6
_NAME_WEIGHT = 0.4


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


# Letters OCR commonly substitutes for digits on handwritten IDs
# (observed on real scans: 9→g, 1→l, 0→o/Q, 5→s, 2→z, 7→t, 6→b/G, 8→B, 1→/).
# Case matters: lowercase ``g`` reads as 9 while capital ``G`` reads
# as 6, so the map is case-sensitive (no casefold here). Applied only
# to the digit-comparison variant in ``id_similarity`` — the full
# normalized form is still compared verbatim first.
_DIGIT_CONFUSABLES = str.maketrans(
    {
        "o": "0",
        "O": "0",
        "l": "1",
        "L": "1",
        "i": "1",
        "I": "1",
        "|": "1",
        "/": "1",
        "g": "9",
        "G": "6",
        "q": "9",
        "Q": "0",
        "s": "5",
        "S": "5",
        "b": "6",
        "B": "8",
        "z": "2",
        "Z": "2",
        "t": "7",
        "T": "7",
    }
)


def _digits(text: str) -> str:
    """Digit-only form with confusable letters mapped to digits."""
    return "".join(ch for ch in text.translate(_DIGIT_CONFUSABLES) if ch.isdigit())


def _token_f1(a: str, b: str) -> float:
    """Token-overlap F1 — robust to word-order and partial reads."""
    ta, tb = a.split(), b.split()
    if not ta or not tb:
        return 0.0
    inter = sum((Counter(ta) & Counter(tb)).values())
    if not inter:
        return 0.0
    precision = inter / len(ta)
    recall = inter / len(tb)
    return 2 * precision * recall / (precision + recall)


def id_similarity(ocr_texts: list[str], roster_ids: list[str]) -> float:
    """Best similarity between OCR ID-region text and roster IDs.

    ``ocr_texts`` must be RAW engine text, not normalized_text — the
    digit-only variant relies on case (``G``→6 vs ``g``→9) and
    ``normalize_id`` case-folds it away. Compares the full normalized
    form (case-folded, whitespace-free — leading zeros preserved) and,
    as a secondary signal, the digit-only form with confusable letters
    mapped to digits (``g``→9, ``l``→1, ``o``→0, …) so letter
    contamination (e.g. a stray "NUID" prefix or ``9`` read as ``g``)
    does not dominate. Returns 0.0 when either side is empty.
    """
    best = 0.0
    for ocr_text in ocr_texts:
        on = normalize_id(ocr_text)
        # Digit variant uses the RAW text: normalize_id case-folds,
        # which would collapse the case-sensitive confusable map
        # (G→6 vs g→9). _digits keeps only digits anyway, so skipping
        # normalization here loses nothing.
        od = _digits(ocr_text)
        for roster_id in roster_ids:
            rn = normalize_id(roster_id or "")
            rd = _digits(roster_id or "")
            if not on or not rn:
                continue
            sim = _ratio(on, rn)
            if od and rd:
                sim = max(sim, _ratio(od, rd))
            best = max(best, sim)
    return best


def name_similarity(ocr_texts: list[str], roster_names: list[str]) -> float:
    """Best similarity between OCR name text and roster names.

    Uses the better of full-string ratio and token F1 so reordered or
    partially recognized names still score.
    """
    best = 0.0
    for ocr_text in ocr_texts:
        on = normalize_name(ocr_text)
        for roster_name in roster_names:
            rn = normalize_name(roster_name or "")
            if not on or not rn:
                continue
            best = max(best, _ratio(on, rn), _token_f1(on, rn))
    return best


def approximate_score(
    *,
    id_texts: list[str],
    name_texts: list[str],
    roster_ids: list[str],
    roster_name: str,
) -> tuple[float, float, float]:
    """Combined (score, id_sim, name_sim) for one roster enrollment.

    ID evidence weighs more than name evidence when both exist; a
    single evidence kind stands alone.
    """
    id_sim = id_similarity(id_texts, roster_ids) if id_texts else 0.0
    name_sim = name_similarity(name_texts, [roster_name]) if name_texts else 0.0
    if id_texts and name_texts:
        return _ID_WEIGHT * id_sim + _NAME_WEIGHT * name_sim, id_sim, name_sim
    return max(id_sim, name_sim), id_sim, name_sim
