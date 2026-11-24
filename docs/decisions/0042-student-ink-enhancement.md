# ADR 0042: Student-ink enhancement for aligned scan views

- Status: Accepted.
- Source: Instructor request to make handwritten student work stand out
  from printed template content on scan displays; builds on
  [ADR 0041](0041-scan-page-alignment.md) (scan↔template alignment that
  makes the difference signal usable) and
  [ADR 0020](0020-server-side-pdf-rendering.md) (sandboxed raster path
  this extends).
- Affected phases: 3 (Verify Matches crops/pages, scan-batch preview,
  template crop preview); 7+ (grading workspace PDF pane for
  packet-backed versions); 11 (answer-grouping benchmark crops).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Scanned exam packets mix printed template content with hand-written
student answers. Instructors reviewing identity crops, packet pages,
batch scans, and graded submissions have to visually separate faint
pencil or pen strokes from dense printed text. The aligned scan↔
template difference (ADR 0041) already isolates exactly the ink the
print cannot explain — including margin notes outside any marked
region — so it is the natural signal for an "enhanced ink" view.

Constraints: numpy/Pillow only inside the render sandbox (no OpenCV);
enhancement must be opt-in per view and must never alter or replace
the original scan bytes; false positives (tinting printed text red)
are worse than missed faint marks, so the algorithm must fail closed;
all enhanced artifacts are derived data and must be content-addressed
and versioned like the existing render caches.

## Options considered

- **Scan-minus-template difference mask, tinted dark red (chosen)** —
  after alignment warps the scan into template pixel space, candidate
  ink is scan pixels clearly darker than the page's adaptive paper
  level, minus a dilated printed-ink mask (absorbs residual sub-pixel
  alignment error around glyph edges), despeckled by a neighbour-count
  filter that preserves thin pencil strokes, and bounded by a
  max-coverage guard that refuses implausible masks. Mask pixels blend
  toward dark red proportional to darkness; a weaker soft tier
  darkens faint marks without tinting them.
- **Morphological opening / ink-density heuristics without a template
  reference** — rejected: cannot distinguish printed text from
  handwriting on blank-looking regions, and margin ink corrupts any
  whole-page ink bounding box (same caveat as ADR 0041).
- **Per-pixel color classification / ML ink detector** — rejected:
  adds a model dependency and training data requirement far beyond the
  problem; the aligned difference is deterministic and explainable.
- **Client-side canvas tinting** — rejected: the mask needs the
  template render and aligned pixels that only exist server-side in
  the sandbox; shipping both images to the browser doubles bandwidth
  for every scan view.

## Decision

`apps.exams.ink_core` computes the mask and enhanced render inside the
existing render sandbox (`render_core` op `crops`/`render`/
`enhanced_pdf`; `INK_PIPELINE_VERSION` pins the algorithm). Every scan
display surface gets an opt-in `ink=enhance` variant:

- Packet page render, batch page render, packet identity crops, and
  the template crop-preview POST (`ink=enhance|both`) serve enhanced
  bytes alongside or instead of plain; all are cached
  content-addressed with the ink pipeline version in the key.
- `ExamPacketFileView?ink=enhance` returns an image-only PDF with the
  same page count/order so the grading workspace PDF pane can toggle
  without a new viewer; `version_workspace` exposes `packet_id` /
  `packet_page_count` so the frontend knows the variant exists.
- The frontend exposes a shared `InkToggle` on Verify Matches packet
  cards, the scan-batch detail view (packet thumbs + batch page-order
  strip), the template crop preview (instant switch via `ink=both`),
  and the grading workspace toolbar (packet-backed versions only).
- The answer-grouping benchmark extractor emits `q<id>.ink.png`
  siblings and the labeling UI toggles them with `i`.

## Rationale

The template difference is the only signal that separates student ink
from identical-looking print at the same coordinates, and ADR 0041
already pays the alignment cost. Failing closed (no mask → original
bytes) keeps every surface correct on misaligned, dark, or
handwriting-free pages; real-data sampling on Exam 1 packets showed
roughly half of pages enhance (ink present) and half correctly fall
back (print-only pages), with tinted fractions ~0.5–2.6% of page area.

## Consequences and tradeoffs

- Enhanced renders cost one extra sandbox pass per page/crop request
  (cached afterwards); the enhanced PDF rasterizes every packet page.
- Mask quality depends on alignment confidence: below the ADR-0041
  floor, enhancement is skipped entirely rather than risk tinting
  misregistered print.
- Enhanced PDFs are image-only (no text layer) and larger than the
  vector original; they are served only on explicit toggle.
- `extract_crops` now returns `{kind, png, ink_png}` dicts instead of
  tuples — all callers/tests updated.
- Verification: `apps/exams/tests/test_ink.py` covers mask recall,
  gradient/noise rejection, coverage-guard refusal, render plumbing,
  every `ink` endpoint, and the workspace payload fields.
