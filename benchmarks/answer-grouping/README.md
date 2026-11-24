# Answer-grouping benchmark

Phase 11 deliverable (issue #127, PLAN.md §6 "Phase 11"). This directory
defines the labeled-answer benchmark used to select and evaluate
similar-answer recognizers before Phases 12–13 are built.

**Status: real answer crops assembled and manifested; human labels NOT
yet produced — recognition quality is UNVERIFIED (not a pass).** See
"Coverage and gap analysis" below.

Companion contract: [`docs/answer-grouping-contract.md`](../../docs/answer-grouping-contract.md).

## Purpose

Measure whether a candidate recognizer/comparator produces safe answer
groupings good enough for instructor review — specifically that proposed
within-group pairs are almost never false merges, that coverage and
abstention behave predictably, and that effort shifts from per-answer
review to per-group review without correctness loss.

## Corpus inventory (what actually exists)

Surveyed 2025-11 (local corpus `~/Downloads/scans`, 155 files; app DB
course "Gradely Test" / assignment "Exam 1", uploaded-scans mode):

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
| Human answer-content labels | **Absent — blocking gap.** `answer-labels.csv` is header-only; every manifest row is `label_status=pending`. A human labeling pass is required; OCR proposals may assist but cannot serve as labels |
| Answer-kind assignment | **Pending** — `answer_kind` empty per row; the exam appears written-answer dominated (short_answer), MC coverage likely absent — confirm during labeling |
| Adversarial strata (cross-outs, units, signs, misalignment, similar symbols) | **Unverified** — must be enumerated during the labeling pass; gaps recorded, not papered over |
| Printed-modality stratum | **Absent** — all crops are student handwriting; printed-answer evidence would need supplementary material |
| Held-out labeled split | **Defined but empty** — split assignment exists; labels do not |
| Recognition quality | **UNVERIFIED — not a pass** |

**Remaining blocker:** the human labeling pass over the 2,106 pending
crops (transcribe/normalize text or resolve option sets, assign
answer kind, verdict blank/unreadable/unsupported, mark anomalies,
assign equivalence classes). Until labels exist, Phases 12–13 may
proceed on the *contract* but no recognizer quality claim may be made,
and the Phase 11 gate remains open on this item.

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
