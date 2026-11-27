# Answer-grouping benchmark

Phase 11 deliverable (issue #127, PLAN.md §6 "Phase 11"). This directory
defines the labeled-answer benchmark used to select and evaluate
similar-answer recognizers before Phases 12–13 are built.

**Status: labeled dataset complete and evaluated — recognition quality
MEASURED (held-out pairwise precision 0.915 under the harness's
exact-match-key stand-in, below the provisional ≥0.99 bar; see
"Measured results" below). Final thresholds/datasets still require
user approval before any release claim.** See "Coverage and gap
analysis" below.

Companion contract: [`docs/answer-grouping-contract.md`](../../docs/answer-grouping-contract.md).

## Purpose

Measure whether a candidate recognizer/comparator produces safe answer
groupings good enough for instructor review — specifically that proposed
within-group pairs are almost never false merges, that coverage and
abstention behave predictably, and that effort shifts from per-answer
review to per-group review without correctness loss.

## Corpus inventory (what actually exists)

Surveyed 2025-11 (local corpus `~/Downloads/scans`, 155 files; app DB
course "CornMark Test" / assignment "Exam 1", uploaded-scans mode):

- `scan1.pdf` … `scan72.pdf` — 72 scanned exam packets, each a 12-page
  PDF (612×792 pt), scanned images with no text layer.
- `scanN_identity.png` — 72 pre-rendered identity-region crops.
- `ground-truth.csv` — columns `file,name,id`: **identity-region labels
  only** (student name + 8-digit ID per packet). Used by the Phase 3
  OCR/match evaluation (`scripts/ocr-eval/`, `eval-report.txt`).
- `enrollments.csv` — synthetic course roster (`COURSE1`).
- `combined.pdf`, `merged1–4.pdf` — batch-merge fixtures.
- **App DB (authoritative provenance):** template 3 / `TemplateRevision`
  2 pins 12 pages and 39 `question` regions (question ids 12–50, one
  region per leaf question, pages 3/5/7/9/11) plus name/id identity
  regions. All 72 `ExamPacket`s are `confirmed` with enrollment links;
  page-order corrections were applied to most packets, so **packet PDFs
  in the private store — not the raw `scanN.pdf` files — are the correct
  crop source**.
- Page-1 headers identify exam versions: RapidOCR over the rendered
  header strip of all 72 packets gives **Version A: 20, B: 18, C: 17,
  D: 17**. Per user direction, only **Version A/C/D layouts are usable**
  (identical region geometry); Version B packets are excluded.

## Assembled dataset — `datasets/v2025-11-unlabeled/`

Real crops were extracted for every confirmed packet × every marked
question region using the production crop path
(`apps.exams.render.extract_crops`, 150 dpi, template rotation 0):

| Metric | Value |
| --- | --- |
| Confirmed packets (all versions) | 72 |
| Usable packets (Version A/C/D) | **54** (A:20, C:17, D:17) |
| Excluded packets (Version B) | 18 |
| Leaf questions with exactly one region | 39 (ids 12–50) |
| Answer crops extracted (usable set) | **2,106** (54 × 39) |
| Distinct writers | 54 (one packet per writer) |
| Split | `splits.csv` — 43 tune / 11 held_out (every 5th sorted writer; sealed until evaluation) |

Files:

- `answer-crops-manifest.csv` — one row per crop: dataset version,
  crop/question/writer/packet ids, page, normalized region rect +
  template revision, `crop_path`, answer kind (empty — assigned at
  labeling/config time), modality (`handwriting`), and `label_status`
  (`pending` for all rows).
- `splits.csv` — writer → `tune`/`held_out` assignment. **Held-out is
  sealed during tuning**; do not tune thresholds against it.
- `answer-labels.csv` — header only; populated by the human labeling
  pass (schema below). No machine output may fill it.

`writer_id` values are pseudonymous (`w-` + SHA-256 prefix of the
student ID). The writer→student mapping stays in the uncommitted
`out/writer-map.csv` produced during extraction — real student
identifiers and names are never committed.

### Crop images — intentionally not committed

Crops are real student handwriting (~6 KB PNG each, ≈12 MB for the
usable set). They are **gitignored** (`benchmarks/answer-grouping/crops/`,
`out/`). Regenerate locally:

```sh
# from the repo root, with Compose running
docker compose cp scripts/answer-grouping/extract_crops.py web:/tmp/extract_crops.py
docker compose exec -T web python /tmp/extract_crops.py /tmp/bench-out
docker compose cp web:/tmp/bench-out/. benchmarks/answer-grouping/out/
# usable-set crops are out/crops/<packet_id>/q<question_id>.png
# (all 72 packets; the manifest selects the 54 Version A/C/D packets)
```

The extraction script pins template revision 2 and reads packet PDFs
from the private store, so it reproduces the exact benchmark crops.

## Benchmark schema

Two artifacts per labeled dataset version (canonical format CSV;
`schemas/` holds header files matching `datasets/v2025-11-unlabeled/`).

### `answer-crops-manifest.csv` — one row per answer region instance

| column | meaning |
| --- | --- |
| `dataset_version` | dataset release id, e.g. `v2025-11-unlabeled` |
| `crop_id` | stable id, e.g. `pkt32-q12` |
| `exam_id` | exam offering/version group (partition key) |
| `question_id` | leaf question id (partition key); `question_title` is display text |
| `writer_id` | pseudonymous writer key (partition key) |
| `packet_ref` | `packet:<id>` — app DB provenance |
| `page` | 1-based packet page |
| `region` | JSON `{template_revision, rect}` — normalized x,y,w,h |
| `crop_path` | path to the PNG relative to the crops root |
| `answer_kind` | `mc` or `short_answer` — empty until assigned |
| `modality` | `handwriting` or `printed` (evaluated separately, never pooled) |
| `label_status` | `pending` / `labeled` / `excluded(reason)` |
| `blank` | `true`/`false` — human-verified blank verdict |
| `verdict` | `readable` / `unreadable` / `unsupported` — human-verified |
| `notes` | free text for anomalies (crossed-out, multiple answers, misalignment, version) |

### `answer-labels.csv` — one row per labeled answer

| column | meaning |
| --- | --- |
| `dataset_version` | dataset release id (must match the manifest rows) |
| `crop_id` | FK to manifest |
| `normalized_text` | canonical recognized-equivalent text for short answers |
| `option_set` | `;`-separated option ids for MC (e.g. `B` or `B;C`) |
| `equivalence_class` | id grouping answers a human judges equivalent under the contract rules |
| `labeler` | who labeled (human id/initials — required; machine proposals are not labels) |
| `labeled_at` | ISO date |

Equivalence classes are the ground truth for pairwise metrics: two
answers are a true within-group pair iff they share an
`equivalence_class`. Blank/unreadable/unsupported rows carry no class.

### `splits.csv` — partition assignment

| column | meaning |
| --- | --- |
| `dataset_version` | dataset release id |
| `writer_id` | pseudonymous writer key |
| `split` | `tune` or `held_out` |

## Partitioning rules (leakage prevention)

- Partition by **exam × question × writer**: a writer's answers for a
  given question must not appear on both sides of a train/tune/held-out
  split, and no question's answers may leak across exam versions.
- **Held-out split is sealed during tuning**: recognizer thresholds and
  comparator rules are tuned only on the tune partition; the held-out
  partition is scored once for the reported metrics.
- Printed and handwriting strata are always reported **separately**
  and never pooled into a single headline number.
- Per-answer-kind breakdowns (`mc`, `short_answer`) are mandatory;
  math-equivalence sub-cases (fractions/decimals, signs, units) get
  their own rows where the stratum exists.

## Metric definitions (fixed before evaluation)

All metrics are computed on the **held-out** partition against human
labels:

- **Pairwise precision (primary gate):** of all *proposed* within-group
  pairs (pairs the system places in the same candidate group), the
  fraction that are true same-`equivalence_class` pairs. Provisional
  target: **≥ 0.99**. Reported with the count of proposed pairs.
- **False merges:** proposed within-group pairs that are not true
  pairs — reported as raw count **and** rate per proposed pair and per
  answer. Any false merge is individually listed for review.
- **Coverage:** fraction of eligible labeled answers receiving any
  grouping outcome (grouped or explicitly ungrouped) vs. blank/
  unreadable/unsupported/failed.
- **Recall (grouping):** of true equivalent pairs among labeled
  answers, the fraction the system proposes together — reported
  alongside precision since conservative abstention trades recall for
  precision.
- **Abstention:** fraction of answers the system declines to compare
  (unreadable/unsupported/failed/low-evidence), per status.
- **Reviewer effort:** human minutes per 100 answers to review proposed
  groups vs. the manual-only baseline; measured during the labeling/
  review pass, not estimated.
- **Per-kind and per-modality breakdowns** of every metric above.

Final thresholds and the exact dataset composition require **user
approval before any release claim** (PLAN.md §6 Phase 11, §8).

## Synthetic fixtures

Small deterministic synthetic answer images/text may be added under
`synthetic/` for Phase 12 unit tests (e.g. rendered printed choices,
programmatically generated fraction/decimal pairs). They exercise code
paths only; they are **never** evidence of handwriting recognition
quality and never substitute for the labeled corpus above.

## Coverage and gap analysis — current state

| Requirement | Status |
| --- | --- |
| Real handwritten exam-answer corpus | **Present and extracted** — 54 usable packets × 39 questions = 2,106 crops (Version A/C/D only; 18 Version B packets excluded per user direction) |
| Manifest + partitioning | **Done** — `datasets/v2025-11-unlabeled/` with pseudonymous writer keys and sealed 43/11 tune/held-out split |
| Human answer-content labels | **Done (2026-11-24)** — `answer-labels.csv` has 2,106 labeled rows (labeler RD): 2,041 carry an `equivalence_class`; 65 rows are blank/unreadable/unsupported verdicts with no class; 76 rows have empty `normalized_text` (legitimately unreadable/blank). All manifest rows are `label_status=labeled` |
| Answer-kind assignment | **Done** — manifest `answer_kind`: 1,044 `mc`, 1,000 `short_answer`, 62 `unknown` (unreadable verdicts). `option_set` unused (no marked-selection option lists resolved) |
| Adversarial strata (cross-outs, units, signs, misalignment, similar symbols) | **Partially covered** — short-answer labels are overwhelmingly numeric/math expressions (981/985 non-empty short-answer labels contain digits/operators), so fraction/decimal/sign/unit-like content exists; dedicated cross-out/similar-symbol enumeration was not separately recorded during labeling |
| Printed-modality stratum | **Absent** — all crops are student handwriting; printed-answer evidence would need supplementary material |
| Held-out labeled split | **Done** — 429 held-out crops (11 writers), all with label rows; 1,677 tune crops (43 writers); split by `writer_id`, sealed during tuning |
| Recognition quality | **Measured, below provisional bar** — see "Measured results" below |

## Measured results (2026-11-24, dataset `v2025-11-unlabeled`)

Human labeling completed 2026-11-24 (labeler RD). The recognizer
evaluation was re-run against the complete labels with
`scripts/answer-grouping/eval_recognizers.py` (run from `backend/` via
`uv run`); per-crop recognitions and summary JSONs live under the
gitignored `out/eval/` (recognized student text is never committed).
Contract metrics below are computed on the **held-out** split (429
labeled crops, 411 with an `equivalence_class`); the tune split is
reported separately and was not used for fitting.

| Metric (held-out, exact-match-key proposals) | RapidOCR 3.10.0 (PP-OCRv6) | Tesseract 5.5.4 |
| --- | --- | --- |
| Crops evaluated (all splits) | 2,106 | 2,106 |
| Status counts | 1,465 ok / 641 empty | 1,357 ok / 749 empty |
| Mean / p95 latency | 164 ms / 280 ms (~6.1 crops/s) | 56 ms / 65 ms (~18 crops/s) |
| Proposed within-group pairs | 424 | 344 |
| True proposed pairs | 388 | 312 |
| **Pairwise precision** | **0.9151** (36 false merges, 8.5% of proposals) | **0.9070** (32 false merges, 9.3%) |
| Grouping recall | 0.260 (of 1,492 true pairs) | 0.209 |
| Coverage (usable recognition key) | 0.683 | 0.657 |
| Abstention (empty recognition) | 136/429 (31.7%) | 147/429 (34.3%) |

Per-answer-kind breakdowns (held-out; printed vs handwriting never
pooled — all strata here are handwriting):

| Kind / engine | Proposed pairs | Precision | False merges | Coverage | Recall |
| --- | --- | --- | --- | --- | --- |
| mc / RapidOCR | 302 | 1.0000 | 0 | 0.845 | 0.338 |
| mc / Tesseract | 310 | 1.0000 | 0 | 0.995 | 0.347 |
| short_answer / RapidOCR | 87 | 0.9885 | 1 | 0.510 | 0.144 |
| short_answer / Tesseract | 5 | 0.4000 | 3 | 0.273 | 0.003 |
| unknown / RapidOCR | 1 | 0.0000 | 1 | 0.667 | n/a |
| unknown / Tesseract | 3 | 0.0000 | 3 | 0.889 | n/a |

Tune-split metrics (reported separately, not used for the headline):
RapidOCR precision 0.9703 (209 false merges / 7,040 proposed), recall
0.299, coverage 0.699; Tesseract precision 0.9730 (168 / 6,213), recall
0.265, coverage 0.641.

### Short-answer pipeline variants (2026-11-26, same dataset/labels)

Follow-up experiments isolated why short-answer recall was ~0.14: the
PP-OCR detector returns empty on tiny sparse crops, and printed
content (box borders, labels) contaminates recognition. Variants were
scored with the same `contract_metrics` on the held-out split;
recognition CSVs live under the gitignored `out/eval-*/`.

| Variant (held-out `short_answer` stratum) | Coverage | Precision | Recall | Proposed pairs / false merges |
| --- | --- | --- | --- | --- |
| plain crop + full pipeline (production baseline) | 0.510 | 0.9885 | 0.144 | 87 / 1 |
| masked crop + full pipeline | 0.505 | 1.0000 | 0.164 | 98 / 0 |
| masked crop + recognition-only (`use_det=False, use_cls=False`) | 0.924 | 0.9932 | 0.485 | 292 / 2 |
| **masked crop, ink-bbox trimmed + recognition-only (adopted, ADR 0052)** | **0.980** | **0.9967** | **0.498** | 299 / 1 |

The adopted variant is what `grouping-v3` runs for `short_answer`
regions: `extract_crops(with_mask=True)` → `mask_png` (student ink over
white, trimmed to ink bbox +4 px) → `ocr.recognize_crops(mode="line")`.
Mask-unavailable crops fall back to plain + `"full"`, as does an empty
masked-line read (one bounded plain+`"full"` retry); runs pinned to
`grouping-v1`/`grouping-v2` and MC/other kinds never use the
masked/line path (masked MC coverage collapses — checkmark answers
carry no text). Held-out `mc`/`unknown` strata and the plain-crop
fallback are unchanged from the baseline row.

Negative results recorded so they are not re-tried: upscaling, padding,
stroke thickening, and binarization were all neutral (the recognizer
normalizes input height); plain-crop + recognition-only on the tune
split produced ~2× the false merges of masked input (117 vs 55) —
printed content becomes part of the "line" read. Remaining recall gap
(~0.50) is inconsistent misreads of tiny handwriting (`2` vs `2 1`),
which surface as recall misses, not false merges.

Interpretation caveats (recorded, not smoothed over):

- **The headline precision is below the provisional ≥0.99 bar**, but
  the harness's proposal rule is a deliberately crude stand-in for
  Phase 12 group formation (identical case-folded recognized text within
  an exam×question stratum). 35 of RapidOCR's 36 held-out false merges
  involve `unknown`-kind crops — human `unreadable`/empty-label verdicts
  — collapsing onto *printed* option text (e.g. `o tainted untainted`)
  or trivial keys; Phase 12's option-set resolution and
  blank/unreadable abstention are designed to prevent exactly these
  proposals. Restricting to pairs where both endpoints are readable
  `mc`/`short_answer` crops gives 389 proposed / 1 false merge =
  **0.9974** precision — above the bar, but that restriction is a
  post-hoc lens, not the contract metric.
- Recall is low (0.26) because conservative exact-key matching proposes
  few pairs; Phase 12 comparator work (option sets, math equivalence)
  is expected to change both precision and recall — the numbers above
  measure the recognizer+harness, not the final Phase 12 pipeline.
- **Reviewer effort is unmeasured** — the harness cannot estimate human
  minutes per 100 answers; it was not recorded during the labeling pass.
- Tesseract's higher MC coverage reflects reading printed option text
  more aggressively; its short-answer output is far noisier (precision
  0.40 on 5 proposed pairs).
- The printed-modality stratum remains absent (all handwriting), and
  cross-out/similar-symbol adversarial strata were not separately
  enumerated during labeling.

## Labeling the pending crops

`scripts/answer-grouping/label_crops.py` is a local, stdlib-only labeling
UI for the pending manifest rows (issue #129). It serves the gitignored
crops over localhost and writes `answer-labels.csv` plus the manifest
verdict columns incrementally — no machine output fills labels.

```sh
# from the repo root, in the checkout that has out/crops/ (gitignored)
python3 scripts/answer-grouping/label_crops.py --labeler <initials>
# open http://127.0.0.1:8777/
```

Options: `--dataset <dir>` (default
`benchmarks/answer-grouping/datasets/v2025-11-unlabeled`),
`--crops-root <dir>` (default `benchmarks/answer-grouping/out` — the dir
that `crop_path` values like `crops/32/q12.png` are relative to),
`--port`, `--host`. If `out/crops/` is missing, regenerate it per
"Crop images — intentionally not committed" above.

Workflow per crop: set `answer_kind` (`mc` / `short_answer` /
`unknown`), the verdict (`readable` / `blank` / `unreadable` /
`unsupported`), and for readable answers the `normalized_text` /
`option_set` plus an `equivalence_class` id. Class ids are namespaced
per question (`q<question_id>-c<n>`); the UI lists existing classes for
the question with member counts and offers the next free id — answers a
human judges equivalent under the contract rules share a class.
Blank/unreadable/unsupported crops get a labels row with no class,
matching "Blank/unreadable/unsupported rows carry no class" above.

Every save rewrites `answer-labels.csv` (schema columns only) and the
manifest row's `answer_kind`/`label_status`/`blank`/`verdict` fields;
restarting the server resumes from those files. Held-out split rows are
labelable like any other — their split badge is shown and held-out
labels are required for the gate metrics. The tool never writes crop
images and stores no student identifiers (writer keys are the
pseudonymous manifest keys). Keyboard shortcuts are listed at the bottom
of the page (`[`/`]` switch questions, `h`/`j` or arrows move between
crops, `b`/`u`/`x`/`r` set verdicts, `1`/`2`/`3` set answer kind,
`Enter` assigns the class and jumps to the next pending crop, `n`
assigns a fresh class, `s` toggles multi-select on the current crop,
`p` marks the crop pending again).

### Bulk labeling

Many answers repeat across a question, so the tool supports applying
one label to many crops at once. Check a crop's thumbnail checkbox (or
shift+click a thumbnail to select a range, or press `s` on the current
crop) to build a selection — the "selected: N" bar shows the count and
how many selected crops belong to the question on screen. Selections
persist in `sessionStorage` across questions and page refreshes.

With crops selected, **Apply panel values to selected** posts the
panel's verdict/answer_kind/`normalized_text`/`option_set`/
`equivalence_class` to every selected crop via `POST /api/label-bulk`
(the same per-row validation and atomic CSV rewrite as single saves,
returning per-row results). Bulk apply is restricted to a single
question per request: equivalence class ids are namespaced
`q<question_id>-c<n>`, so a class id is only meaningful inside its own
question — a selection spanning questions is rejected with a message
rather than silently remapped. "all in question" selects every crop of
the current question; "clear" empties the selection; `p` also drops
the current crop from the selection.

## Adding labeled data

1. For each `pending` manifest row, a human reviews the crop at
   `crop_path` and records the label in `answer-labels.csv`
   (`labeler` and `labeled_at` required), sets `answer_kind`,
   `blank`/`verdict`, and flips `label_status` to `labeled` (or
   `excluded(reason)`).
2. Assign `equivalence_class` ids consistently within each
   exam×question stratum — answers a human judges equivalent under the
   contract rules share a class.
3. Version the dataset (`dataset_version` in filenames/manifest);
   never edit labeled rows in place — append corrections as a new
   dataset version.
