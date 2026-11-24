#!/usr/bin/env python3
"""Evaluate answer-recognizer candidates on the Phase 11 benchmark.

Runs recognizer candidates over the labeled-benchmark answer crops
(``benchmarks/answer-grouping/datasets/<version>/``) and emits, per
crop, the recognized text plus the status/confidence/latency fields the
answer-grouping contract (``docs/answer-grouping-contract.md``) needs.
When human labels exist (``answer-labels.csv`` with rows), the contract
metrics — pairwise precision, false merges, coverage, recall,
abstention — are computed automatically per candidate, scoped to the
held-out split per the benchmark README (tune reported separately).
Until labels
exist the metrics block is recorded as UNVERIFIED and only clearly
labelled *unlabeled proxies* (e.g. identical-normalized-text pair
counts) are reported.

Mirrors ``scripts/ocr-eval/eval_match.py`` conventions: private fixture
data is never committed; run locally with the backend env:

    cd backend && uv run python ../scripts/answer-grouping/eval_recognizers.py \
        --crops-root ../benchmarks/answer-grouping/out

Outputs (under ``--out``, default ``benchmarks/answer-grouping/out/eval``
— gitignored because it contains recognized student answer text):

- ``recognitions-<candidate>.csv`` — one row per manifest crop.
- ``summary-<candidate>.json`` — status counts, latency stats, proxy
  stats, and contract metrics (or an explicit unverified record).

Candidates:

- ``rapidocr`` — the production engine (``apps.exams.ocr_core``,
  PP-OCRv6 via RapidOCR 3.x, ONNX Runtime CPU). Fully offline; models
  are bundled in the wheel.
- ``tesseract`` — system ``tesseract`` binary via TSV output (text +
  mean word confidence in one pass). Print-oriented baseline; expected
  to be weak on handwriting but is a zero-dependency offline candidate.
  Requires the binary on PATH; recorded as ``unavailable`` otherwise.
"""

import argparse
import csv
import io
import json
import re
import shutil
import statistics
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

# Repo backend dir derived from this script's location
# (scripts/answer-grouping/<script>.py -> <repo>/backend).
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_BACKEND))

DEFAULT_DATASET = _REPO / "benchmarks" / "answer-grouping" / "datasets" / "v2025-11-unlabeled"
DEFAULT_CROPS_ROOT = _REPO / "benchmarks" / "answer-grouping" / "out"
DEFAULT_OUT = _REPO / "benchmarks" / "answer-grouping" / "out" / "eval"

TESSERACT_TIMEOUT_S = 30

# Contract §4 normalization: Unicode normalization + whitespace
# collapse are fixed; case policy is per answer-type config, so the
# harness emits the case-preserved ``normalized_text`` and a
# case-folded ``match_key`` for exact-equality grouping proposals.
_WS_RE = re.compile(r"\s+")


def normalize_text(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw)
    return _WS_RE.sub(" ", text).strip()


def match_key(normalized: str) -> str:
    return normalized.casefold()


# ---------------------------------------------------------------------------
# Manifest / labels / splits loading
# ---------------------------------------------------------------------------


def load_manifest(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def load_splits(path: Path) -> dict[str, str]:
    with open(path, newline="") as f:
        return {r["writer_id"]: r["split"] for r in csv.DictReader(f)}


def load_labels(path: Path) -> dict[str, dict]:
    """Return crop_id -> label row; empty dict when no labeled rows."""
    if not path.exists():
        return {}
    with open(path, newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("crop_id")]
    return {r["crop_id"]: r for r in rows}


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------


class CandidateUnavailable(RuntimeError):
    pass


def run_rapidocr(crop_path: Path) -> dict:
    """Production engine path — identical to identity-OCR preprocessing."""
    from apps.exams import ocr_core

    png = crop_path.read_bytes()
    result = ocr_core._recognize_one(png)
    return {
        "raw_text": result["text"],
        "confidence": result["confidence"],
        "engine_version": ocr_core.engine_version(),
    }


@lru_cache(maxsize=1)
def _tesseract_version() -> str:
    out = subprocess.run(["tesseract", "--version"], capture_output=True, text=True, timeout=10)
    first = (out.stdout or out.stderr).splitlines()
    return first[0].strip() if first else "unknown"


def run_tesseract(crop_path: Path) -> dict:
    """Single-pass TSV: reconstruct line text + mean word confidence."""
    if shutil.which("tesseract") is None:
        raise CandidateUnavailable("tesseract binary not on PATH")
    proc = subprocess.run(
        ["tesseract", str(crop_path), "stdout", "--psm", "7", "tsv"],
        capture_output=True,
        text=True,
        timeout=TESSERACT_TIMEOUT_S,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"tesseract exited {proc.returncode}: {proc.stderr.strip()[:200]}")
    # TSV rows arrive in reading order; group word text by line id and
    # keep per-word confidence (0-100) for the mean.
    lines: dict[int, list[str]] = {}
    line_order: list[int] = []
    confs: list[float] = []
    for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t"):
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            line_id = (
                int(row["block_num"]) * 1_000_000
                + int(row["par_num"]) * 1_000
                + int(row["line_num"])
            )
            conf = float(row.get("conf", "-1"))
        except (KeyError, ValueError):
            continue
        if line_id not in lines:
            lines[line_id] = []
            line_order.append(line_id)
        lines[line_id].append(text)
        if conf >= 0:
            confs.append(conf)
    raw_text = "\n".join(" ".join(lines[i]) for i in line_order)
    confidence = round(sum(confs) / len(confs) / 100.0, 4) if confs else None
    return {
        "raw_text": raw_text,
        "confidence": confidence,
        "engine_version": _tesseract_version(),
    }


CANDIDATES = {
    "rapidocr": run_rapidocr,
    "tesseract": run_tesseract,
}


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _pairs(items: list[str]) -> list[tuple[str, str]]:
    return [(items[i], items[j]) for i in range(len(items)) for j in range(i + 1, len(items))]


def proxy_stats(rows: list[dict]) -> dict:
    """Unlabeled proxies — NOT contract metrics. Identical normalized
    text within an exam x question stratum is a grouping-relevant signal
    but says nothing about true equivalence without human labels."""
    strata: dict[tuple[str, str], list[str]] = defaultdict(list)
    nonempty = 0
    for r in rows:
        key = r["match_key"]
        if r["status"] == "ok" and key:
            nonempty += 1
            strata[(r["exam_id"], r["question_id"])].append(key)
    identical_pairs = 0
    stratum_sizes = []
    for keys in strata.values():
        stratum_sizes.append(len(keys))
        counts: dict[str, int] = defaultdict(int)
        for k in keys:
            counts[k] += 1
        identical_pairs += sum(c * (c - 1) // 2 for c in counts.values())
    return {
        "proxy_unlabeled": True,
        "note": "Identical-normalized-text pair counts are proxies only; "
        "contract precision/recall require human equivalence_class labels.",
        "strata_with_recognitions": len(strata),
        "nonempty_recognitions": nonempty,
        "identical_text_pairs_proxy": identical_pairs,
        "max_stratum_size": max(stratum_sizes) if stratum_sizes else 0,
    }


def contract_metrics(rec_rows: list[dict], labels: dict[str, dict]) -> dict:
    """Compute contract §benchmarks metrics when human labels exist.

    Proposed within-group pairs = pairs of labeled answers in the same
    exam x question stratum that the candidate recognized (``status``
    ``ok`` with a non-empty ``match_key``) to the same key — the
    harness's stand-in for "pairs the system places in the same
    candidate group" until Phase 12 group formation exists. True pairs
    = pairs sharing a human ``equivalence_class``, counted over *all*
    labeled answers carrying a class (recognized or not) so that
    recognition failures count as recall misses instead of shrinking
    the denominator. Labeled rows without a class (human `blank` /
    `unreadable` / `unsupported` verdicts) still join proposed pairs —
    a recognized blank answer merging into a group is a false merge.
    """
    info = {r["crop_id"]: r for r in rec_rows}
    labeled_ids = {cid for cid in labels if cid in info}
    labeled_total = len(labeled_ids)
    labeled_with_class = sum(1 for cid in labeled_ids if labels[cid].get("equivalence_class"))

    strata: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for cid in labeled_ids:
        r = info[cid]
        strata[(r["exam_id"], r["question_id"])].append(r)

    proposed_pairs: set[tuple[str, str]] = set()
    true_pairs: set[tuple[str, str]] = set()
    for members in strata.values():
        by_key: dict[str, list[str]] = defaultdict(list)
        by_class: dict[str, list[str]] = defaultdict(list)
        for m in members:
            if m["status"] == "ok" and m["match_key"]:
                by_key[m["match_key"]].append(m["crop_id"])
            equivalence_class = labels[m["crop_id"]].get("equivalence_class")
            if equivalence_class:
                by_class[equivalence_class].append(m["crop_id"])
        for ids in by_key.values():
            proposed_pairs.update(_pairs(sorted(ids)))
        for ids in by_class.values():
            true_pairs.update(_pairs(sorted(ids)))

    true_proposed = proposed_pairs & true_pairs
    false_merges = proposed_pairs - true_pairs
    precision = len(true_proposed) / len(proposed_pairs) if proposed_pairs else None
    recall = len(true_proposed) / len(true_pairs) if true_pairs else None

    # Contract coverage: fraction of eligible labeled answers receiving
    # any grouping outcome (grouped or explicitly ungrouped) vs.
    # blank/unreadable/unsupported/failed — approximated here as
    # "recognition produced a usable key" until Phase 12 statuses exist.
    # The denominator is ALL labeled manifest rows (blank/unreadable
    # labels carry no equivalence_class but are still labeled answers).
    processed = {
        cid for cid in labeled_ids if info[cid]["status"] == "ok" and info[cid]["match_key"]
    }
    abstention_by_status: dict[str, int] = defaultdict(int)
    for cid in labeled_ids:
        r = info[cid]
        if r["status"] != "ok" or not r["match_key"]:
            abstention_by_status[r["status"] or "unknown"] += 1
    return {
        "labeled_answers_total": labeled_total,
        "labeled_answers_with_class": labeled_with_class,
        # Label rows whose crop_id is absent from the scored row set
        # (e.g. other split, or a crop missing from the manifest).
        "label_rows_outside_scored_set": len(labels) - labeled_total,
        "proposed_within_group_pairs": len(proposed_pairs),
        "true_within_group_pairs": len(true_pairs),
        "true_proposed_pairs": len(true_proposed),
        "pairwise_precision": precision,
        "false_merges": len(false_merges),
        "false_merge_rate_per_proposed_pair": (
            len(false_merges) / len(proposed_pairs) if proposed_pairs else None
        ),
        "grouping_recall": recall,
        "coverage": len(processed) / labeled_total if labeled_total else None,
        "answers_in_proposed_pairs": len({cid for pair in proposed_pairs for cid in pair}),
        "abstained_or_empty": sum(abstention_by_status.values()),
        "abstention_by_status": dict(abstention_by_status),
        "caveat": "Exact-match-key proposals only; MC option-set and "
        "math-equivalence comparators are Phase 12+ work. Coverage and "
        "abstention approximate Phase 12 statuses with recognition "
        "outcomes; reviewer effort is not measurable by this harness.",
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--manifest", type=Path, default=DEFAULT_DATASET / "answer-crops-manifest.csv"
    )
    parser.add_argument("--labels", type=Path, default=DEFAULT_DATASET / "answer-labels.csv")
    parser.add_argument("--splits", type=Path, default=DEFAULT_DATASET / "splits.csv")
    parser.add_argument("--crops-root", type=Path, default=DEFAULT_CROPS_ROOT)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--candidate", choices=[*sorted(CANDIDATES), "all"], default="all")
    parser.add_argument("--split", choices=["all", "tune", "held_out"], default="all")
    parser.add_argument("--limit", type=int, default=0, help="Smoke-test: first N manifest rows")
    args = parser.parse_args()

    manifest = load_manifest(args.manifest)
    splits = load_splits(args.splits) if args.splits.exists() else {}
    labels = load_labels(args.labels)
    args.out.mkdir(parents=True, exist_ok=True)

    names = sorted(CANDIDATES) if args.candidate == "all" else [args.candidate]
    for name in names:
        fn = CANDIDATES[name]
        rec_path = args.out / f"recognitions-{name}.csv"
        rows: list[dict] = []
        latencies: list[float] = []
        counts: dict[str, int] = defaultdict(int)
        engine_version = "unknown"
        unavailable_reason = ""
        try:
            # Probe availability before the loop (e.g. tesseract missing).
            probe = next((r for r in manifest if (args.crops_root / r["crop_path"]).exists()), None)
            if probe is None:
                raise FileNotFoundError(f"no manifest crop found under {args.crops_root}")
            probe_out = fn(args.crops_root / probe["crop_path"])
            if probe_out.get("engine_version"):
                engine_version = probe_out["engine_version"]
        except CandidateUnavailable as exc:
            unavailable_reason = str(exc)
            engine_version = f"unavailable: {exc}"
        except FileNotFoundError as exc:
            print(f"[{name}] {exc}", file=sys.stderr)
            continue
        except Exception as exc:  # probe may legitimately fail on one crop
            print(f"[{name}] probe warning: {exc}", file=sys.stderr)

        evaluated = 0
        for row in manifest:
            split = splits.get(row["writer_id"], "")
            if args.split != "all" and split != args.split:
                continue
            if args.limit and evaluated >= args.limit:
                break
            evaluated += 1
            crop_path = args.crops_root / row["crop_path"]
            rec = {
                "dataset_version": row["dataset_version"],
                "crop_id": row["crop_id"],
                "exam_id": row["exam_id"],
                "question_id": row["question_id"],
                "writer_id": row["writer_id"],
                "split": split,
                "answer_kind": row.get("answer_kind") or "",
                "modality": row.get("modality") or "",
                "candidate": name,
                "status": "error",
                "raw_text": "",
                "normalized_text": "",
                "match_key": "",
                "confidence": "",
                "latency_ms": "",
                "engine_version": engine_version,
                "error": "",
            }
            if unavailable_reason:
                rec["status"] = "unavailable"
                rec["error"] = unavailable_reason
            elif not crop_path.exists():
                rec["status"] = "failed"
                rec["error"] = f"missing crop: {row['crop_path']}"
            else:
                start = time.perf_counter()
                try:
                    out = fn(crop_path)
                    rec["status"] = "ok" if out["raw_text"].strip() else "empty"
                    rec["raw_text"] = out["raw_text"]
                    rec["normalized_text"] = normalize_text(out["raw_text"])
                    rec["match_key"] = match_key(rec["normalized_text"])
                    rec["confidence"] = out["confidence"] if out["confidence"] is not None else ""
                    rec["engine_version"] = out.get("engine_version") or engine_version
                    if engine_version == "unknown" and out.get("engine_version"):
                        engine_version = out["engine_version"]
                except Exception as exc2:  # per-crop failure is data, not a crash
                    rec["status"] = "failed"
                    rec["error"] = f"{type(exc2).__name__}: {exc2}"[:300]
                rec["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
            lat = rec["latency_ms"]
            if lat != "":
                latencies.append(float(lat))
            counts[rec["status"]] += 1
            rows.append(rec)

        fieldnames = list(rows[0].keys()) if rows else []
        with open(rec_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        lat_sorted = sorted(latencies)
        summary = {
            "candidate": name,
            "dataset_version": manifest[0]["dataset_version"] if manifest else "",
            "crops_evaluated": len(rows),
            "split_filter": args.split,
            "status_counts": dict(counts),
            "engine_version": engine_version,
            "latency_ms": {
                "mean": round(statistics.mean(lat_sorted), 1) if lat_sorted else None,
                "p50": lat_sorted[len(lat_sorted) // 2] if lat_sorted else None,
                "p95": lat_sorted[int(len(lat_sorted) * 0.95)] if lat_sorted else None,
                "max": lat_sorted[-1] if lat_sorted else None,
            },
            "throughput_crops_per_s": (
                round(len(lat_sorted) / (sum(lat_sorted) / 1000.0), 2) if lat_sorted else None
            ),
            "proxy_stats": proxy_stats(rows),
        }
        if labels:
            # Contract metrics are defined on the held-out partition
            # (benchmarks/answer-grouping/README.md); the tune split is
            # reported separately for threshold work. Rows without a
            # split assignment fall back to the full set.
            held_out = [r for r in rows if r["split"] == "held_out"]
            tune = [r for r in rows if r["split"] == "tune"]
            metric_rows = held_out or rows
            metrics = contract_metrics(metric_rows, labels)
            metrics["split_scope"] = (
                "held_out" if held_out else (args.split if args.split != "all" else "all")
            )
            # Per-answer-kind and per-modality breakdowns are mandatory —
            # printed and handwriting strata are never pooled (benchmark
            # README partitioning rules).
            groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
            for r in metric_rows:
                groups[(r.get("answer_kind") or "unassigned", r.get("modality") or "unknown")].append(r)
            metrics["breakdowns"] = {
                f"{kind}/{modality}": {
                    **contract_metrics(
                        sub_rows,
                        {
                            cid: labels[cid]
                            for cid in {r["crop_id"] for r in sub_rows}
                            if cid in labels
                        },
                    ),
                    "split_scope": metrics["split_scope"],
                }
                for (kind, modality), sub_rows in sorted(groups.items())
            }
            metrics["reviewer_effort"] = {
                "status": "unverified",
                "reason": "Reviewer effort is measured during the human "
                "labeling/review pass per the benchmark README; this "
                "harness cannot estimate it.",
            }
            summary["contract_metrics"] = metrics
            if tune:
                tune_metrics = contract_metrics(tune, labels)
                tune_metrics["split_scope"] = "tune"
                summary["contract_metrics_tune"] = tune_metrics
        else:
            summary["contract_metrics"] = {
                "status": "unverified",
                "reason": "answer-labels.csv has no labeled rows; human labeling "
                "pass is the documented blocker (benchmarks/answer-grouping/README.md).",
            }
        summary_path = args.out / f"summary-{name}.json"
        with open(summary_path, "w") as f:
            json.dump(summary, f, indent=2)
        print(f"[{name}] {len(rows)} crops -> {rec_path} ; summary -> {summary_path}")
        print(f"    status_counts={dict(counts)} mean_latency_ms={summary['latency_ms']['mean']}")


if __name__ == "__main__":
    main()
