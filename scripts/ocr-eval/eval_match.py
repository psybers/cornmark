#!/usr/bin/env python3
"""Evaluate the P03-05 suggestion algorithm on the real scan fixtures.

Runs the production OCR engine over the identity crops, then applies
the same exact + approximate matching rules as
apps.exams.matching.compute_packet_suggestion (replicated against the
plain roster from ground-truth.csv) and reports suggestion outcomes.

Inputs: scan*.pdf files plus ground-truth.csv in
$CORNMARK_OCR_EVAL_DIR or argv[1] (required — fixtures are private). Run with:

    cd backend && uv run python ../scripts/ocr-eval/eval_match.py
"""

import csv
import os
import sys
from collections import defaultdict
from pathlib import Path

import pypdfium2 as pdfium

# Repo backend dir derived from this script's location
# (scripts/ocr-eval/<script>.py -> <repo>/backend).
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(_BACKEND))
from apps.exams import ocr  # noqa: E402
from apps.exams import ocr_core  # noqa: E402

_fixture = os.environ.get("CORNMARK_OCR_EVAL_DIR") or (sys.argv[1] if len(sys.argv) > 1 else "")
if not _fixture:
    sys.exit("Set CORNMARK_OCR_EVAL_DIR or pass the fixture directory as argv[1].")
SCANS = Path(_fixture)
SCALE = 3.0
ID_BOX = (1304, 180, 1836, 380)
NAME_BOX = (420, 215, 1060, 360)


def main() -> None:
    engine = ocr_core._get_engine()
    roster = []
    with open(SCANS / "ground-truth.csv", newline="") as f:
        for r in csv.DictReader(f):
            roster.append({"name": r["name"], "id": r["id"].strip()})

    id_index = defaultdict(list)
    name_index = defaultdict(list)
    for i, st in enumerate(roster):
        nid = ocr.normalize_id(st["id"])
        if nid:
            id_index[nid].append(i)
        nn = ocr.normalize_name(st["name"])
        if nn:
            name_index[nn].append(i)

    outcomes = defaultdict(int)
    details = []
    files = sorted(SCANS.glob("scan*.pdf"), key=lambda p: int(p.stem[4:]))

    for idx, path in enumerate(files):
        pdf = pdfium.PdfDocument(str(path))
        img = pdf[0].render(scale=SCALE).to_pil()
        name_res = engine(img.crop(NAME_BOX))
        id_res = engine(img.crop(ID_BOX))
        pdf.close()

        def text_of(res):
            # rapidocr 3.x returns RapidOCROutput with .txts/.scores.
            txts = getattr(res, "txts", None) or ()
            return " ".join(str(t) for t in txts)

        name_texts = [t for t in [ocr.normalize_name(text_of(name_res))] if t]
        # Exact lookups use the normalized form; approximate scoring
        # needs the raw text so the case-sensitive confusable map
        # (G→6 vs g→9) survives — normalize_id case-folds it away.
        id_raw_texts = [t for t in [text_of(id_res)] if t]
        id_texts = [t for t in [ocr.normalize_id(t) for t in id_raw_texts] if t]

        # phase 1: exact evidence
        id_cands = set()
        for t in id_texts:
            id_cands.update(id_index.get(t, []))
        name_cands = set()
        for t in name_texts:
            name_cands.update(name_index.get(t, []))

        status, chosen, basis = "unresolved", None, None
        name_tie = False
        if id_cands:
            if len(id_cands) == 1:
                only = next(iter(id_cands))
                # Same-name roster duplicates are non-discriminating,
                # not contradictory — mirror matching.py.
                only_name = ocr.normalize_name(roster[only]["name"])
                contradicting = {
                    i
                    for i in name_cands - {only}
                    if ocr.normalize_name(roster[i]["name"]) != only_name
                }
                if contradicting:
                    status = "ambiguous"
                else:
                    status, chosen, basis = "suggested", only, "id"
            else:
                status = "ambiguous"
        elif name_cands:
            if len(name_cands) == 1:
                status, chosen, basis = "suggested", next(iter(name_cands)), "name"
            else:
                distinct = {ocr.normalize_name(roster[i]["name"]) for i in name_cands}
                if len(distinct) == 1:
                    # Same-name duplicates: non-discriminating — let
                    # approximate ID similarity break the tie.
                    name_tie = True
                else:
                    status = "ambiguous"
        if status == "unresolved":
            # phase 2: approximate — also reached by same-name ties
            scored = []
            for i, st in enumerate(roster):
                score, idi, nam = ocr.approximate_score(
                    id_texts=id_raw_texts,
                    name_texts=name_texts,
                    roster_ids=[st["id"]],
                    roster_name=st["name"],
                )
                scored.append((score, idi, nam, i))
            scored.sort(key=lambda x: x[0], reverse=True)
            best = scored[0][0] if scored else 0.0
            margin = best - scored[1][0] if len(scored) > 1 else best
            if scored and best >= ocr.APPROX_SCORE_MIN and margin >= ocr.APPROX_MARGIN_MIN:
                status, chosen, basis = "suggested", scored[0][3], "approximate"
            elif name_tie:
                status = "ambiguous"
            else:
                status = "unresolved"

        correct = chosen == idx if chosen is not None else None
        outcomes[f"{status}:{basis or '-'}"] += 1
        if status == "suggested":
            outcomes["suggested_correct" if correct else "suggested_WRONG"] += 1
        details.append(
            {
                "file": path.name,
                "status": status,
                "basis": basis,
                "chosen_idx": chosen,
                "correct": correct,
            }
        )

    print("== outcomes ==")
    for k in sorted(outcomes):
        print(f"  {k}: {outcomes[k]}")
    print("\n== suggested wrong ==")
    for d in details:
        if d["status"] == "suggested" and d["correct"] is False:
            print(
                f"  {d['file']} [{d['basis']}]: suggested idx {d['chosen_idx']} "
                f"({roster[d['chosen_idx']]['name']})"
            )


if __name__ == "__main__":
    main()
