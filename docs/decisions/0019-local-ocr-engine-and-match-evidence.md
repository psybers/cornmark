# ADR 0019: Local OCR engine and identity-match evidence processing

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (identity matching rules), §4, §6 Phase 3; [ARCHITECTURE.md](../../ARCHITECTURE.md) open decisions; [ADR 0007](0007-exam-processing.md); local evaluation run 2026-11-16 (evidence below).
- Affected phases: 3 (tasks 3B/3C, gate), 6 and 9 (post-grading correction / export integration evidence deferred per the confirmed phase-dependency interpretation).
- Supersedes: None.
- Superseded by: [ADR 0037](0037-ocr-engine-rapidocr-v6.md) — engine selection only (PP-OCRv4 → PP-OCRv6); the alignment, normalization, and confidence decisions in this record still stand.
- Amended by: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) — OCR suggestions are verified/overridden by course instructors or TAs, not instructors alone.

## Context and problem

Phase 3 needs local OCR to *suggest* roster matches for exam identity
crops. PLAN.md requires a local engine behind a typed adapter, no
external OCR service by default, preservation of leading zeros in
institutional IDs, separation of engine confidence from roster-match
confidence, and no promise of reliable handwriting recognition. The
ARCHITECTURE.md open-decision register left engine/model, alignment,
normalization, and confidence rules unresolved for Phase 3.

## Options considered

- **Tesseract 5.5.4** (system binary, LSTM engine) — evaluated. Mature,
  fast, but weakest measured accuracy and per-word confidence output
  that is unreliable for short identity strings.
- **RapidOCR (`rapidocr_onnxruntime` 1.4.4, PP-OCRv4 detection/
  classification/recognition ONNX models)** — evaluated. Self-contained
  pip package with ~17 MB of bundled models; CPU inference via
  onnxruntime; per-line recognition confidence; no runtime downloads.
- **EasyOCR / PaddleOCR** — considered, not evaluated. PyTorch-based
  stacks with larger dependencies and model downloads; no evidence they
  beat PP-OCRv4 on this task. Revisit only if RapidOCR proves
  insufficient on real scanned fixtures in P03-05/P03-07.
- **External OCR services** — rejected by PLAN.md default (student
  images never leave the server without a separate approved decision).

## Evaluation evidence (run 2026-11-16, macOS arm64)

Method: 24 synthetic identity-region crops generated with Pillow —
instructor-style `Name:`/`ID:` two-line regions using printed fonts
(Helvetica, Arial) and handwriting-*approximating* fonts (MarkerFelt,
Noteworthy, Chalkboard), sizes 22–32 px, rotations up to ±3°, and three
scan-degradation levels (blur/noise/contrast). Ground-truth IDs preserve
leading zeros (e.g. `0012345`). Engines run locally; scoring = exact
normalized ID extraction and character-level text accuracy.

| Engine | Exact ID | Mean ID accuracy | Mean text accuracy | Mean latency/crop |
|---|---|---|---|---|
| Tesseract 5.5.4, PSM 6 | 22/24 | 0.952 | 0.949 | ~0.05 s |
| Tesseract 5.5.4, PSM 11 | 21/24 | 0.946 | 0.933 | ~0.05 s |
| RapidOCR PP-OCRv4 | **24/24** | **1.000** | **0.974** | ~0.11 s |

Per-font exact-ID (RapidOCR): helvetica 6/6, arial 6/6, markerfelt
4/4, noteworthy 4/4, chalkboard 4/4. Tesseract's misses concentrated in
the handwriting-ish fonts.

**Limitations of this evidence:** the crops are synthetic renderings,
not real scanned handwriting; the "handwriting" fonts are print
styles, not actual pen strokes. Results bound printed/clean-scan
performance only and do **not** establish handwriting accuracy. P03-05
must re-run the evaluation on real fixture scans and record results in
`docs/PROGRESS.md`; the Phase 3 gate requires recording evaluation
evidence without claiming guaranteed accuracy.

## Follow-up evaluation on real scans (run 2026-11-17, macOS arm64)

Method: 72 real scanned exam pages from one course exam (one packet
per student; identity row near the top of page 1 — printed "Printed
Name" line on the left half, "NUID" line on the right). Pages rendered
at 3x via pypdfium2; tightly fitted crops over the identity row (hand-tuned
against the fixture set to exclude printed labels/instruction text); production engine path
(`apps.exams.ocr_core`, `rapidocr_onnxruntime` 1.4.4 PP-OCRv4,
onnxruntime CPU). Ground truth = roster institutional IDs with leading
zeros preserved; handwritten names on paper frequently differ from
official roster names. Private fixtures and per-page outputs are not
committed; aggregate results only.

| Engine | Exact 8-digit ID | Mean digit accuracy | Mean latency/scan (2 crops) |
|---|---|---|---|
| RapidOCR PP-OCRv4 | **26/72 (36%)** | **0.826** | ~0.26 s (max 0.39 s) |
| Tesseract 5.5.4, PSM 6 | 2/72 | 0.375 | ~0.08 s |

Name region: OCR produced text on all 72 scans; mean character
accuracy vs roster names 0.655. Cursive handwriting is weakly
recognized (often fragments/surnames only) and paper names differ
from roster names, so name evidence remains supporting-only per the
matching rules.

**Implications:** an exact-ID suggestion will fire on roughly a third
of real packets; the remainder correctly stay unresolved/ambiguous and
rely on manual matching — consistent with the suggestion-only design.
Engine confidence on misreads remains high (~0.7–0.97), confirming
that confidence must never gate confirmation and that roster exact-
match rules (not engine scores) decide suggestions. No engine change;
Tesseract remains an inferior fallback. Evidence covers one exam
form/course; additional fixture sets may be evaluated in later phases.
Full record in `docs/PROGRESS.md` (P03-05).

## Decision

Select **RapidOCR (`rapidocr_onnxruntime`, PP-OCRv4 models) as the
local OCR engine**, invoked through the typed OCR adapter specified in
ARCHITECTURE.md (engine version recorded per `IdentityRead`). Tesseract
remains a documented evaluation baseline/fallback, not the default.

Pipeline approach for alignment, normalization, and confidence:

- **Alignment/preprocessing:** identity crops are cut from the source
  page using the instructor-marked normalized rectangles of the active
  `TemplateRevision` at render resolution; mild skew/rotation is left to
  the detector stage (PP-OCR detection handles small angles; crops with
  extreme skew remain manually matchable). Every `IdentityRead` records
  the engine version, template revision, source page, and crop key so
  results are reproducible.
- **Normalization:** store OCR output as raw text plus a normalized
  comparison form. Normalization never strips leading zeros or merges
  digit/letter confusables silently — candidate institutional IDs are
  digit strings compared exactly after whitespace/case normalization;
  names are compared case/whitespace-insensitively as supporting
  evidence only. Raw and normalized text are both persisted.
- **Confidence:** two separate concepts per PLAN.md — the engine's
  per-line recognition confidence is stored as evidence on
  `IdentityRead`, while roster-match confidence is computed by the
  matching rules (unique exact normalized ID > supporting name evidence
  > ambiguous/unresolved). Engine confidence never auto-confirms a
  match; a high-confidence suggestion alone never makes a packet
  gradable.

## Rationale

RapidOCR was the only evaluated engine with perfect ID extraction on
the crop set *and* usable per-line confidence scores, in a
self-contained CPU package requiring no runtime downloads — matching
the offline/local-processing requirement. Its ONNX models are Apache-2.0
licensed and ~17 MB, trivially vendored into the worker image. OCR
remains suggestion-only, so residual recognition errors are absorbed by
the mandatory instructor verification workflow (ADR 0007).

## Consequences and tradeoffs

- P03-05 adds `rapidocr_onnxruntime` + `onnxruntime` dependencies and a
  `heavy`-queue OCR job kind (CPU-bound inference must not starve
  routine sync work, per ADR 0017 routing); per-crop CPU/memory/time
  bounds reuse the PDF-sandbox supervision pattern from ADR 0018.
- Handwriting accuracy is unproven — the manual matching path must stay
  fully usable on OCR failure or low confidence (PLAN.md requirement,
  not optional).
- External OCR, variable-length packets, and Canvas assignment creation
  remain explicitly out of scope; external OCR would need a separate
  approved privacy decision.
- **Phase dependency (confirmed with the user 2026-11-16):** Phase 3
  implements and tests candidate-match integrity mechanics; real
  grading/export integration evidence for post-grading correction is
  completed in Phases 6/9. The Phase 3 gate is unchanged — no PLAN.md
  modification required. TESTING.md's "test this integration once
  grading exists" guidance is satisfied by deferring that evidence, not
  by an earlier-phase placeholder.
