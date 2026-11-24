# Answer-grouping benchmark

Phase 11 deliverable (issue #127, PLAN.md §6 "Phase 11"). This directory
defines the labeled-answer benchmark used to select and evaluate
similar-answer recognizers before Phases 12–13 are built.

**Status: structure defined; labeled coverage INSUFFICIENT —
recognition quality is UNVERIFIED (not a pass).** See "Coverage and gap
analysis" below.

Companion contract: [`docs/answer-grouping-contract.md`](../../docs/answer-grouping-contract.md).

## Purpose

Measure whether a candidate recognizer/comparator produces safe answer
groupings good enough for instructor review — specifically that proposed
within-group pairs are almost never false merges, that coverage and
abstention behave predictably, and that effort shifts from per-answer
review to per-group review without correctness loss.

## Corpus inventory (what actually exists)

Surveyed 2025-11 (local corpus, `~/Downloads/scans`, 155 files):

- `scan1.pdf` … `scan72.pdf` — 72 scanned exam packets, each a 12-page
  PDF (612×792 pt), scanned images with no text layer.
- `scanN_identity.png` — 72 pre-rendered identity-region crops.
- `ground-truth.csv` — columns `file,name,id`: **identity-region labels
  only** (student name + 8-digit ID per packet). This is the dataset
  used by the Phase 3 OCR/match evaluation (`scripts/ocr-eval/`,
  `eval-report.txt`). It contains **no question-region answer labels**.
- `enrollments.csv` — synthetic course roster (`COURSE1`).
- `combined.pdf`, `merged1–4.pdf` — batch-merge fixtures.
- Page-1 content confirms a real course exam ("SOFT/CSCE467/867 Exam 1",
  "Version A"…"Version C" headers, printed instructions, handwritten
  name/ID band). Problems appear as "PROBLEM n" sections with handwritten
  student work (RapidOCR spot-checks of pages 1–11 across scans 1/2/10/30
  show printed problem statements plus handwritten answers; most pages
  have sparse or empty OCR text, consistent with handwriting).

**Conclusion:** a real handwritten-answer corpus exists (72 distinct
writers, ~11 answer-bearing pages each, multiple exam versions), but
**zero human labels exist for answer content or group membership**, and
**no question-region coordinates have been marked** for this corpus
(regions are a Gradely template feature applied per exam; none exist
for these scans yet).

## What is missing for a passing benchmark

1. **Human answer-content labels.** Someone must transcribe/label each
   answer region per question per packet (recognized text, option-set
   resolution for MC, blank/unreadable/unsupported verdicts). This is
   the blocking gap — it cannot be produced by OCR (that would be
   fabricated labels) and synthetic fixtures cannot substitute for
   handwriting evidence (PLAN.md §6 Phase 11).
2. **Question-region coordinates.** For each exam version, the leaf
   questions' answer regions must be marked on the blank template so
   crops can be extracted deterministically. Until then even unlabeled
   answer crops cannot be delimited.
3. **Multiple-choice coverage.** The observed corpus is dominated by
   written short-answer/method responses. Written letter/number choice
   answers and marked checkbox/radio selections may be absent or rare;
   the MC stratum may need supplementary real or explicitly-labeled
   printed material.
4. **Adversarial coverage.** PLAN.md requires misalignment, printed
   prompt/background contamination, blanks, crossed-out/multiple
   answers, similar-looking choice symbols, fractions/decimals, signs,
   units, and domain-sensitive expressions. Presence of each stratum in
   real labeled data must be verified during labeling; gaps must be
   recorded, not papered over with synthetic data.

## Benchmark schema

Two artifacts per labeled dataset version. CSV is the canonical format;
`schemas/` holds header files.

### `answer-crops-manifest.csv` — one row per answer region instance

| column | meaning |
| --- | --- |
| `dataset_version` | dataset release id, e.g. `v2025-11-draft` |
| `crop_id` | stable id, e.g. `scan17-q3-v1` |
| `exam_id` | exam offering/version group (partition key) |
| `question_id` | leaf question within the exam (partition key) |
| `writer_id` | pseudonymous writer key, e.g. `scan17` (partition key) |
| `packet_ref` | source packet/batch reference (never committed student data) |
| `page` | 1-based packet page |
| `region` | normalized x,y,w,h of the marked question region + template revision id |
| `answer_kind` | `mc` or `short_answer` (the two supported kinds) |
| `modality` | `handwriting` or `printed` (evaluated separately, never pooled) |
| `label_status` | `labeled` / `pending` / `excluded(reason)` |
| `blank` | `true`/`false` — human-verified blank verdict |
| `verdict` | `readable` / `unreadable` / `unsupported` — human-verified |
| `notes` | free text for anomalies (crossed-out, multiple answers, misalignment) |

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
| Real handwritten exam-answer corpus | **Present** — 72 packets × 12 pages, multiple writers/versions |
| Human answer-content labels | **Absent** — only identity labels exist (`ground-truth.csv`) |
| Question-region coordinates | **Absent** — no marked regions for this corpus |
| MC-kind labeled data | **Unknown/likely absent** — corpus is written-answer dominated |
| Adversarial strata (cross-outs, units, signs, misalignment) | **Unverified** — requires labeling pass to enumerate |
| Held-out labeled split | **Cannot exist** until labels do |
| Recognition quality | **UNVERIFIED — not a pass** |

**Blocker:** human labeling of answer regions (requires marked regions
first, then a labeling pass by a human — OCR proposals may assist but
cannot serve as labels). Until that exists, Phases 12–13 may proceed on
the *contract* but no recognizer quality claim may be made, and the
Phase 11 gate remains open on this item.

## Adding labeled data

1. Mark leaf-question regions on the blank template revision for each
   exam version (Gradely template UI).
2. Extract answer crops per packet/question into private storage;
   register rows in `answer-crops-manifest.csv`.
3. A human labels each crop per the schema (`labeler` required).
4. Version the dataset (`dataset_version` in filenames/manifest);
   never edit labeled rows in place — append corrections with a new
   `labeled_at` and note.
