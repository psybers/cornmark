#!/usr/bin/env python3
"""Generate per-scan identity crops + evaluation report TXT.

Writes scanN_identity.png (name crop + ID crop stacked) and a fresh
eval-report.txt inside the fixture directory (private, not committed).

Inputs: scan*.pdf files plus ground-truth.csv (columns file,name,id)
in $CORNMARK_OCR_EVAL_DIR or argv[1] (required — fixtures are
private and never committed). Run with the backend environment:

    cd backend && uv run python ../scripts/ocr-eval/gen_crops_report.py
"""

import csv
import os
import json
import re
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

# Repo backend dir derived from this script's location
# (scripts/ocr-eval/<script>.py -> <repo>/backend).
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(_BACKEND))
from apps.exams import ocr_core  # noqa: E402

_fixture = os.environ.get("CORNMARK_OCR_EVAL_DIR") or (sys.argv[1] if len(sys.argv) > 1 else "")
if not _fixture:
    sys.exit("Set CORNMARK_OCR_EVAL_DIR or pass the fixture directory as argv[1].")
SCANS = Path(_fixture)
SCALE = 3.0
ID_BOX = (1304, 180, 1836, 380)
NAME_BOX = (420, 215, 1060, 360)
NUID_PREFIX = re.compile(r"(?i)^nuid(?=[\s.:\-]|$)[\s.:\-]*")
DIGITS = re.compile(r"\d+")


def norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def char_acc(a: str, b: str) -> float:
    a, b = norm_text(a), norm_text(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def extract_id(texts: list[str]) -> str | None:
    best = None
    for t in texts:
        d = "".join(DIGITS.findall(t))
        if not d:
            continue
        if best is None or abs(len(d) - 8) < abs(len(best) - 8):
            best = d
    return best


def main() -> None:
    engine = ocr_core._get_engine()
    truth = {
        r["file"]: r
        for r in csv.DictReader(open(SCANS / "ground-truth.csv", newline=""))
    }
    files = sorted(SCANS.glob("scan*.pdf"), key=lambda p: int(p.stem[4:]))
    rows = []
    report = []

    for path in files:
        gt = truth.get(path.name)
        if gt is None:
            continue
        t0 = time.monotonic()
        pdf = pdfium.PdfDocument(str(path))
        img = pdf[0].render(scale=SCALE).to_pil()
        name_crop = img.crop(NAME_BOX)
        id_crop = img.crop(ID_BOX)
        name_res = engine(name_crop)
        id_res = engine(id_crop)
        elapsed = time.monotonic() - t0

        # composite crop image: name strip on top, ID strip below
        w = max(name_crop.width, id_crop.width)
        composite = Image.new("RGB", (w, name_crop.height + id_crop.height), "white")
        composite.paste(name_crop, (0, 0))
        composite.paste(id_crop, (0, name_crop.height))
        composite.save(SCANS / f"{path.stem}_identity.png")

        def lines(res):
            # rapidocr 3.x returns RapidOCROutput with .txts/.scores.
            txts = getattr(res, "txts", None) or ()
            scores = getattr(res, "scores", None) or ()
            out = []
            for i, raw in enumerate(txts):
                text = NUID_PREFIX.sub("", str(raw)).strip()
                if not text:
                    continue  # printed "NUID" label only
                score = scores[i] if i < len(scores) else 0.0
                out.append({"text": text, "confidence": round(float(score), 4)})
            return out

        id_lines, name_lines = lines(id_res), lines(name_res)
        name_text = " ".join(l["text"] for l in name_lines)
        got_id = extract_id([l["text"] for l in id_lines])
        want_id = gt["id"].strip()
        rows.append(
            {
                "file": path.name,
                "id_exact": got_id == want_id,
                "id_digit_acc": round(char_acc(got_id or "", want_id), 3),
                "name_text_acc": round(char_acc(name_text, gt["name"]), 3),
                "secs": round(elapsed, 2),
            }
        )

        report.append(f"===== {path.name} =====")
        report.append(f"roster name : {gt['name']}   roster id : {gt['id']}")
        report.append("-- name region OCR --")
        for l in name_lines:
            report.append(f"  {l['confidence']:.3f}  {l['text']}")
        if not name_lines:
            report.append("  (no text detected)")
        report.append(f"  name char-accuracy vs roster: {rows[-1]['name_text_acc']:.3f}")
        report.append("-- id region OCR --")
        for l in id_lines:
            report.append(f"  {l['confidence']:.3f}  {l['text']}")
        if not id_lines:
            report.append("  (no text detected)")
        report.append(f"  extracted digits : {got_id}")
        report.append(
            f"  exact id match   : {'YES' if got_id == want_id else 'no'}"
            f"   (digit accuracy {rows[-1]['id_digit_acc']:.3f})"
        )
        report.append(f"  elapsed          : {elapsed:.2f}s")
        report.append("")
        pdf.close()

    n = len(rows)
    exact = sum(r["id_exact"] for r in rows)
    summary = [
        "CornMark P03-05 real-scan OCR evaluation report",
        f"engine: RapidOCR PP-OCRv6 (rapidocr {ocr_core.engine_version()}, onnxruntime CPU)",
        f"scans evaluated: {n} (identity row, page 1, 3x render)",
        "",
        "OVERALL",
        f"  exact 8-digit institutional ID : {exact}/{n} ({exact / n:.1%})",
        f"  mean digit-level ID accuracy   : {sum(r['id_digit_acc'] for r in rows) / n:.3f}",
        f"  mean name char-accuracy*       : {sum(r['name_text_acc'] for r in rows) / n:.3f}",
        f"  mean latency per scan          : {sum(r['secs'] for r in rows) / n:.2f}s"
        f"  (max {max(r['secs'] for r in rows):.2f}s)",
        "",
        "* name accuracy is vs roster names; handwritten names on paper",
        "  often differ from official names, and cursive recognition is",
        "  weak — treat as supporting evidence only.",
        "",
        "PER-FILE DETAIL",
    ]
    (SCANS / "eval-report.txt").write_text("\n".join(summary + report))
    (Path("/tmp/ocr-eval-real") / "results.json").write_text(
        json.dumps(
            {
                "summary": {
                    "n_scans": n,
                    "id_exact": exact,
                    "mean_id_digit_acc": round(
                        sum(r["id_digit_acc"] for r in rows) / n, 3
                    ),
                    "mean_name_text_acc": round(
                        sum(r["name_text_acc"] for r in rows) / n, 3
                    ),
                    "mean_secs": round(sum(r["secs"] for r in rows) / n, 2),
                    "max_secs": max(r["secs"] for r in rows),
                },
                "rows": rows,
            },
            indent=1,
        )
    )
    print(f"wrote {n} crops + eval-report.txt to {SCANS}")


if __name__ == "__main__":
    main()
