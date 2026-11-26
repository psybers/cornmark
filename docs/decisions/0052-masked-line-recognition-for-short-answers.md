# ADR 0052: Masked ink-only crops with recognition-only OCR for short-answer grouping

- Status: Accepted.
- Source: Phase 11 benchmark follow-up — short-answer grouping recall
  was ~0.14 on the sealed held-out split
  (`benchmarks/answer-grouping/README.md`, "Measured results");
  builds on [ADR 0040](0040-answer-recognizer-selection.md)
  (RapidOCR/PP-OCRv6 remains the engine),
  [ADR 0041](0041-scan-page-alignment.md) (scan↔template alignment the
  ink mask depends on), and
  [ADR 0042](0042-student-ink-enhancement.md) / [ADR
  0043](0043-ink-enhancement-enclosed-fill-rescue.md) (the ink mask
  this reuses).
- Affected phases: 12 (answer grouping pipeline); 11 (benchmark
  evidence).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Answer grouping OCR'd the plain question-region crop — box borders,
printed labels, and printed digits included — through the full
RapidOCR detect→classify→recognize pipeline. On the labeled benchmark
this produced short-answer coverage ≈0.51 and recall ≈0.14: the
detector returned "empty" on roughly half of readable short-answer
crops (they are tiny, ~30–80 px tall, and sparse), and printed content
contaminated both detection and recognition when it did fire.

Two independent experiments on the sealed held-out split isolated the
causes:

- Replacing the crop with a student-ink-only image (scan pixels on the
  existing `ink_mask`, white elsewhere) under the *same* full pipeline
  changed little (coverage ≈0.51) — detection, not print contamination,
  was the dominant failure.
- Bypassing detection entirely (`use_det=False, use_cls=False` — the
  whole crop is one text line) on the masked crop raised short-answer
  coverage to ≈0.92 and recall to ≈0.49 at ≈0.99 precision; trimming
  the masked crop to its ink bounding box recovered the remaining
  empty reads (coverage ≈0.98).

## Options considered

- **Masked ink-only crop + recognition-only mode, short answers only
  (chosen)** — removes printed content before the engine sees it and
  removes the detector, the measured failure point. Falls back to the
  plain crop + full pipeline whenever the ink mask is untrusted
  (alignment below the ADR-0041 confidence floor or implausible
  coverage) so misregistered scans degrade to today's behavior.
- **Masked crop with the full pipeline** — measured ≈neutral; the
  detector still fails on sparse masked input.
- **Plain crop + recognition-only mode** — measured on the tune split
  it produced ~2× the false merges of masked input (117 vs 55):
  printed content becomes part of the "line" the recognizer reads.
- **Preprocessing variants (upscale, pad, stroke thicken,
  binarize)** — measured neutral; the recognizer normalizes input
  height internally.
- **MC regions** — explicitly excluded: MC "answers" are checkmarks
  and fills with no text; masked input collapses MC coverage to ~0.

## Decision

`extract_crops` gains `with_mask=True`, returning a `mask_png` variant
per crop: `ink_core.masked_ink_image` output (student ink over white,
same trust gates as `enhance_ink` — including the ADR-0049 blank-
template confidence waiver, safe here because no print exists to
contaminate and the tighter blank-template coverage cap still applies)
cropped to the region and trimmed to its dark-pixel bounding box
(+4 px pad; blank crops stay full-size). The sandboxed OCR op gains
`mode="line"` (`use_det=False, use_cls=False`) alongside `"full"`.

`apps.grouping.services._evaluate_answer` uses `mask_png` +
`mode="line"` only when `answer_kind == short_answer`, the run's pinned
`processing_version` is in `_MASKED_LINE_VERSIONS` (`grouping-v3`+),
and a mask was produced; every other kind, older pinned run, and every
mask-unavailable case keeps the plain crop + `"full"` mode. An empty
masked-line read gets one bounded retry on the plain crop + `"full"`
before recording `unreadable`, since the mask can drop faint strokes
the plain crop would have read. `with_mask` is only requested when the
masked path can run, so MC and older-version runs pay no mask cost.
`GROUPING_PIPELINE_VERSION` is bumped to `grouping-v3` (v2 was taken by
ADR 0050) so new runs record the new behavior.

## Rationale

The benchmark numbers above are measured on 2,106 real crops against
complete human labels with the contract metrics; the change is
there-scoped (one answer kind, one recognizer mode) and every degraded
input falls back to the previous path. Recognition-only mode also
removes the orientation classifier, a small additional win on
handwritten lines.

## Consequences and tradeoffs

- Short-answer coverage roughly doubles and recall roughly triples on
  the benchmark; residual errors are inconsistent misreads of tiny
  handwriting (e.g. `2` vs `2 1`), which grouping treats as separate
  keys — a recall miss, not a false merge, at ≈0.99 precision.
- Line mode assumes one line of text per crop; multi-line short
  answers will be read as one line. Short-answer regions are single
  ruled lines by template design; other kinds never use it.
- The ink mask drops strokes within ~5 px of printed ink unless
  enclosed-fill rescued (ADR 0043); digits written against a box border
  can be clipped. Faint pencil (soft tier) is absent from the mask.
- Masked crops cost one full-page ink-mask pass plus a per-region
  crop/trim inside the existing render sandbox, only for runs that can
  use them; no new dependencies.
- `recognize_crops` gains a `mode` kwarg; sandbox payloads carry
  `mode` (default `"full"` — old payloads unchanged).
- Verification: `apps/exams/tests/test_ink.py` (mask isolation,
  untrusted-refusal, crop plumbing), `apps/exams/tests/test_ocr.py`
  (real-engine line-mode smoke + mode validation),
  `apps/grouping/tests/test_services.py` (masked/line selection,
  fallbacks, MC exclusion). Benchmark evidence recorded in
  `benchmarks/answer-grouping/README.md`.
