# ADR 0040: Answer-recognizer selection for answer grouping (Phase 11)

- Status: **Proposed — measured on the complete labeled benchmark;
  held-out pairwise precision is BELOW the provisional ≥0.99 bar under
  the harness's exact-match-key stand-in (0.915 RapidOCR / 0.907
  Tesseract).** The Phase 12 default below stands as the recommended
  baseline, but per decision item 5 the bake-off reopens unless the
  user approves final thresholds and Phase 12 comparator evidence shows
  the false merges are eliminated by option-set/abstention logic rather
  than recognizer error. See "Measured results (labeled)".
- Source: [PLAN.md](../../PLAN.md) §3 "Similar-answer grouping", §6
  Phase 11; [docs/answer-grouping-contract.md](../answer-grouping-contract.md)
  §8; [benchmarks/answer-grouping/README.md](../../benchmarks/answer-grouping/README.md);
  evaluation run 2026-11-24 via `scripts/answer-grouping/eval_recognizers.py`
  on dataset `v2025-11-unlabeled` (2,106 real answer crops).
- Affected phases: 11 (gate evidence), 12 (recognizer integration),
  13 (review UI evidence display).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 11 requires a recognizer bake-off for similar-answer grouping:
per-question answer kind (multiple choice — marked selections or
written letter/number choices — and short answer including math
equivalence) plus a locally runnable recognizer, recorded in a numbered
ADR. Constraints (contract §8, PLAN.md §3): recognizers run locally —
no external model APIs and no runtime model downloads of student data;
manual-only grouping must remain a supported configuration.

The benchmark assembled under issue #127 contains 2,106 real answer
crops from 54 confirmed exam packets (Version A/C/D), but **every row
is `label_status=pending`**: no human `equivalence_class` labels exist.
Pairwise precision, false merges, coverage, recall, and reviewer effort
therefore **cannot be computed** — the Phase 11 metric gate is blocked
on the human labeling pass. This ADR records the candidate evaluation
that *is* possible (deployment fitness, latency, output stability) and
an explicitly provisional selection.

## Options considered

Measured on the real benchmark crops (all 2,106, both tune and
held-out rows — recognition output is not tuning; no thresholds were
fit):

| Candidate | License | Offline deployment | Model provenance | HW/resource budget | Measured on corpus |
|---|---|---|---|---|---|
| **RapidOCR 3.10.0 (PP-OCRv6 det/rec small, ONNX Runtime CPU)** | Apache-2.0 (code + models) | Fully offline; ~31 MB ONNX models bundled in wheel; already the production identity-OCR engine ([ADR 0037](0037-ocr-engine-rapidocr-v6.md)) | PaddleOCR PP-OCRv6, vendored in the `rapidocr` wheel | CPU-only; mean 164 ms/crop, p95 284 ms, ~6 crops/s (Apple Silicon, `uv` env) | 1,584 ok / 522 empty; 5,752 identical-normalized-text pairs (unlabeled proxy) |
| **Tesseract 5.5.4 (`--psm 7 tsv`)** | Apache-2.0 | Fully offline; system binary + `eng.traineddata`; **not in the backend image** (would add an apt dependency) | Trained on printed text (LSTM); no handwriting-specific model | CPU; mean 62 ms/crop, ~16 crops/s | 1,606 ok / 500 empty; 1,833 identical-text pairs — materially noisier output (e.g. `O`→`0`/`@`, symbol noise), so fewer stable group keys |

Documented but **not run** (justification recorded, not silently
skipped):

| Candidate | License | Why not run |
|---|---|---|
| EasyOCR | Apache-2.0 | Adds PyTorch (~hundreds of MB) plus runtime download of CRAFT/CRNN weights on first use; print-oriented with no demonstrated handwriting advantage over PP-OCRv6 for this corpus; unjustified dependency weight for an unmeasured gain. Revisit only if labeled data shows RapidOCR failing the precision bar. |
| TrOCR (`microsoft/trocr-*`, incl. handwriting fine-tunes) | MIT (code + weights) | Requires transformers+PyTorch; per-line image→text with no text detection (would need a detector anyway); checkpoint fetch unless vendored. Heavy for short answer strips; no evidence it beats PP-OCRv6 on this crop shape. |
| Surya 2.x (datalab-to) | Code Apache-2.0; **weights carry OpenRAIL-M / CC-BY-NC-SA lineage ambiguity** | 689M-param VLM requiring a vLLM/llama.cpp/MLX serving backend — incompatible with the Celery worker resource budget and Docker CPU deployment; designed for full pages, not answer strips. License ambiguity on weights is an additional blocker. |
| Pix2Tex (lukas-blecher) | MIT | Math-formula-only (image→LaTeX), needs torch+transformers and checkpoint download; no detection/layout. Relevant only if the labeled stratum proves math-heavy — Phase 12 may re-open this for the math-equivalence sub-case. |
| Cloud OCR (Google Vision, AWS Textract, Mathpix, etc.) | proprietary | **Excluded by contract §8 / PLAN.md §3** — student answer images never leave the server; no external model APIs. |
| Manual-only baseline | n/a | Not a recognizer: the supported zero-machine-suggestion configuration (contract §8). Unchanged by this ADR; it is the fallback whenever recognition fails or is disabled. |

## Measured evidence (2026-11-24, dataset `v2025-11-unlabeled`)

Harness: `scripts/answer-grouping/eval_recognizers.py` — per-crop
recognized text, status, confidence, and latency for each candidate;
summary JSONs and per-crop CSVs written under the gitignored
`benchmarks/answer-grouping/out/eval/` (recognized student text is
never committed). Contract metrics are computed automatically once
`answer-labels.csv` has rows; until then the summary records
`"status": "unverified"` and only unlabeled proxies are reported.

| Metric (unlabeled proxies / operational only) | RapidOCR | Tesseract |
|---|---|---|
| Crops evaluated | 2,106 | 2,106 |
| Nonempty recognition | 1,584 (75.2%) | 1,606 (76.3%) |
| Empty detection | 522 (24.8%) | 500 (23.7%) |
| Mean / p95 latency | 164 ms / 284 ms | 62 ms / 70 ms |
| Throughput | ~6 crops/s | ~16 crops/s |
| Identical-normalized-text pairs (proxy, all strata) | 5,752 | 1,833 |
| Contract metrics (precision, false merges, coverage, recall, abstention) | **UNVERIFIED — no labels** | **UNVERIFIED — no labels** |

Observations that constrain Phase 12 (not quality claims):

- **Printed option/rubric text dominates many regions.** Spot checks
  show question regions frequently contain printed choice labels
  (e.g. `tainted`/`untainted`, `safe`/`unsafe`, `PASS`/`FAIL` scales)
  plus the student's mark. Raw recognized text therefore reflects the
  *printed* options, not the student's selection — per-question
  `answer_kind` configuration and mark/option-set resolution (Phase 12)
  are essential; recognition text alone cannot represent an MC answer.
- **Empty detections are ambiguous.** The ~25% empty rate mixes
  genuinely blank answers with recognition misses on faint handwriting;
  only labels (the human `blank`/`unreadable` verdicts) can separate
  them. Contract §3 forbids inferring blank from recognition failure —
  Phase 12 needs a dedicated crop-quality/blank detector.
- **Per-question variance is large.** Questions 15–21 and 38–50 are
  ~100% nonempty (printed-option strata); questions 22–36 are mostly
  empty under both engines (free-handwriting strata, plausibly many
  genuinely blank or faint answers). Stratum-level reporting per the
  benchmark README is mandatory when labels land.
- Tesseract's noisier output yields ~3× fewer identical-text pairs —
  consistent with worse key stability, though precision/recall remain
  unmeasured. It also adds a system dependency absent from the backend
  image.

## Measured results (labeled, 2026-11-24)

The human labeling pass completed 2026-11-24 (2,106 rows, labeler RD;
2,041 with `equivalence_class`, 65 blank/unreadable/unsupported
verdicts, 76 empty `normalized_text`). `eval_recognizers.py` was re-run
against the complete labels; contract metrics are computed on the
sealed held-out split (429 crops / 11 writers) with the tune split
(1,677 crops / 43 writers) reported separately. Full tables:
`benchmarks/answer-grouping/README.md` "Measured results".

| Metric (held-out) | RapidOCR | Tesseract |
|---|---|---|
| Pairwise precision (proposed pairs) | **0.9151** (388/424; 36 false merges) | **0.9070** (312/344; 32 false merges) |
| Grouping recall | 0.260 | 0.209 |
| Coverage | 0.683 | 0.657 |
| Abstention (empty) | 136/429 | 147/429 |
| mc precision / sa precision | 1.000 / 0.989 | 1.000 / 0.400 |

Both candidates fall below the provisional ≥0.99 pairwise-precision
bar on the contract metric. However, 35 of RapidOCR's 36 held-out false
merges involve `unknown`-kind crops (human unreadable/empty verdicts)
proposed into groups via *printed* option text or trivial keys — the
exact failure mode Phase 12's per-question option-set resolution and
blank/unreadable abstention exist to prevent. On pairs where both
endpoints are readable `mc`/`short_answer` crops, precision is 0.9974
(389 proposed / 1 false merge) — above the bar, but that restriction is
a post-hoc lens, not the contract metric, and is recorded as such.

Consequences for this ADR:

- The recognizer bake-off is **no longer blocked on labels** — quality
  is measured, not unverified. It is, however, **below the provisional
  bar**, so per decision item 5 this ADR's selection is explicitly
  conditional: Phase 12 must implement the option-set/abstention
  comparators and re-score on held-out before any quality claim; if the
  contract metric still fails the (user-approved) threshold, the
  deferred candidates (Pix2Tex-class for math, EasyOCR/TrOCR) reopen.
- Tesseract remains rejected: worse precision, far noisier short-answer
  output (0.40 stratum precision), extra system dependency.
- Manual-only grouping remains the required fallback and the supported
  zero-machine-suggestion configuration.
- Reviewer effort remains unmeasured (harness cannot estimate it; not
  recorded during labeling) — flagged as an open evidence gap.
- Printed-modality stratum still absent; all evidence is handwriting.

## Decision (proposed)

1. **Phase 12 default recognizer: RapidOCR 3.x (PP-OCRv6) via the
   existing `apps.exams.ocr_core` engine**, behind the per-question
   recognizer configuration required by contract §8. No new runtime
   dependency — models are already bundled and the engine is proven in
   production for identity OCR.
2. **Tesseract is not selected** as a grouping recognizer (no measured
   advantage, noisier keys, extra system dependency); it remains
   available to the eval harness for future comparisons.
3. **EasyOCR/TrOCR/Surya/Pix2Tex are deferred**, not rejected: each is
   re-opened only if labeled held-out metrics show RapidOCR failing the
   provisional ≥99% pairwise-precision bar or missing a required
   stratum (e.g. math equivalence → Pix2Tex-class candidate).
4. **Manual-only grouping stays a first-class supported configuration**
   and is the required fallback path.
5. **Quality gate unchanged:** this selection is provisional. The
   labeled held-out evaluation (above) measured pairwise precision
   **below** the provisional ≥99% bar on raw exact-match-key proposals,
   dominated by unreadable/printed-text false merges that Phase 12
   comparators are designed to eliminate. The bake-off reopens if the
   contract metric still fails the user-approved threshold after Phase
   12 comparator work; final thresholds and datasets require user
   approval before any release claim.

## Rationale

RapidOCR is the only candidate that is simultaneously (a) already a
pinned production dependency with bundled offline models, (b) CPU-only
and fast enough for the heavy-queue Celery budget (~6 crops/s ⇒ a
2,106-crop exam-scale run is minutes, not hours), and (c) the strongest
measured key-stability proxy on the real corpus. Choosing it adds zero
new infrastructure and preserves the contract's local-only constraint.
The honest limitation — unverified recognition quality — is recorded
rather than papered over, per the Phase 11 gate ("unrepresentative or
inconclusive samples are reported as such, not passes").

## Consequences and tradeoffs

- **Security/privacy:** unchanged — recognition runs in the existing
  sandboxed OCR path; crops and recognized text get identity-crop
  private-storage/authorization protections (contract §10); no student
  data leaves the deployment.
- **Data integrity:** recognition output is evidence for reviewers,
  never proof of equivalence (contract §4); runs must pin recognizer
  and model versions — `engine_version` is already recorded per crop by
  the harness.
- **Operations:** Phase 12 must add per-question answer-kind/recognizer
  configuration and a blank/crop-quality detector distinct from
  recognition; empty detections must surface as `blank`/`unreadable`
  candidates for human verdicts, not silent drops.
- **Verification:** `scripts/answer-grouping/eval_recognizers.py`
  recomputes contract metrics from `answer-labels.csv` with no code
  changes; per-kind/per-modality and tune/held-out breakdowns follow
  the benchmark README partitioning rules (held-out sealed until final
  scoring).
- **Blocking gap (resolved 2026-11-24):** the human labeling pass
  completed — 2,106 labeled rows. Recognition quality is now **measured:
  held-out pairwise precision 0.915/0.907, below the provisional ≥0.99
  bar** on the harness's exact-match-key stand-in; see "Measured
  results (labeled)". This ADR remains Proposed pending user-approved
  final thresholds and Phase 12 comparator re-scoring.
