# ADR 0049: Ink enhancement on effectively blank template pages

- Status: Accepted.
- Source: User-reported defect — the student-ink enhancement view
  (`ink=enhance`) produced no tinted output on packet pages whose
  template page was blank; builds on [ADR 0042](0042-student-ink-enhancement.md)
  (scan↔template difference enhancement) and
  [ADR 0043](0043-ink-enhancement-enclosed-fill-rescue.md) (enclosed-fill
  rescue inside the printed-exclusion band).
- Affected phases: 3, 7+, 11 (same surfaces as ADR 0042).
- Supersedes: None (refines the alignment-confidence gate detail of
  ADR 0042; its fail-closed posture is preserved through a tighter
  blank-template coverage cap).
- Superseded by: None.

## Context and problem

ADR 0042 requires a confident scan→template alignment before tinting
student ink, because below the ADR-0041 confidence floor the
scan↔template difference is dominated by misregistration and tinting
would hit printed text. `align_core.estimate_alignment` intentionally
returns `confidence=0.0` / `applied=False` when the template page has
too little printed structure to align against
(`MIN_TEMPLATE_INK_PIXELS`, `MIN_INK_FRACTION`), so a blank template
page can never clear the floor — and `_enhance_ink` therefore always
returned `None`, even though such a page has no printed content that
misregistration could tint.

The defect is specifically the conjunction of two fail-closed guards:
alignment confidence exists to protect printed template content, and a
blank template has none. Keeping the guard unconditional makes the
feature unusable on exactly the pages where enhancement is safest.

## Options considered

- **Keep requiring alignment confidence unconditionally (status
  quo)** — rejected: a blank template page can never produce a
  confident estimate, so `ink=enhance` is permanently unavailable
  there despite there being no print to protect.
- **Disable enhancement when the template is blank** — rejected:
  discards the feature on blank answer/booklet pages where student
  handwriting is the only content and tinting is most useful.
- **Printed-pixel-fraction blank-template predicate (chosen)** —
  `ink_core.template_is_blank` treats a template page as blank when
  the fraction of pixels below the template-ink threshold is under
  `_BLANK_TEMPLATE_MAX_PRINT_FRACTION` (0.0001). Real form furniture
  (rules, labels, page numbers) measures well above this; clean paper
  and scanner noise stay below it. Only the confidence gate is
  waived — `template_img`/`estimate` presence, `ink_core` paper-level
  and mask-coverage guards, and the enhanced-cache versioning are
  unchanged.
- **Content-aware print detection (OCR/connected components)** —
  rejected as disproportionate: the predicate only needs to separate
  "no meaningful print" from "any real form furniture", which a pixel
  fraction does deterministically inside the existing numpy/PIL
  sandbox.

## Decision

`apps.exams.ink_core` gains `template_is_blank(template_img)` and
`_BLANK_TEMPLATE_MAX_PRINT_FRACTION`. `render_core._enhance_ink` now
skips enhancement only when
`estimate.confidence < align_core.MIN_CONFIDENCE` **and** the template
page is not blank; a blank template proceeds to `ink_core.enhance_ink`
with the same downstream sanity guards — plus a tighter coverage cap:
`_BLANK_TEMPLATE_MAX_INK_FRACTION` (0.08) replaces `_MAX_INK_FRACTION`
(0.30) whenever the template is effectively blank, so a mis-paired
scan page carrying dense foreign print (e.g. after an instructor
`reorder_packet_pages`/`reorder_batch_pages` correction) fails closed
instead of tinting that print red. `INK_PIPELINE_VERSION` is bumped to
`ink-enhance-v3` so previously cached enhanced renders auto-invalidate.

## Rationale

The alignment-confidence floor protects printed template content from
false-positive tinting. When the template page is effectively blank,
there is no printed content for misregistration to tint, so the risk
the gate guards against is absent; the remaining `ink_core` guards
(paper level, coverage cap, despeckle) still fail closed on inverted,
misregistered-looking, or implausible masks. Measured on the real
3-page exam fixture, printed-ink fractions were ~0.003 (non-blank)
versus 0.0 for a fully blank page, giving the 0.0001 threshold ~30×
headroom in both directions.

## Consequences and tradeoffs

- Blank and near-blank template pages now produce `ink_png` variants
  and enhanced page/PDF renders where student ink exists; pages with
  any real print still require the ADR-0041 confidence floor.
- Residual exposure, accepted: the blank-template path assumes the
  scan page actually corresponds to the template page (enforced
  structurally by packet `page_map`/batch order, which only
  instructors can permute). A mis-paired scan carrying *sparse* print
  (below the 0.08 coverage cap — e.g. a cover page) can still be
  tinted; dense print is refused. This is strictly better than the
  status quo ante (no enhancement at all on blank pages) and the
  mis-pairing itself is an instructor-audited data error.
- The threshold is deliberately conservative: sparse-but-real print
  (a footer rule, page number) stays above it and keeps the alignment
  requirement, so a noisy "blank-ish" scan cannot bypass the guard by
  accident.
- All enhanced cache keys mix in `ink-enhance-v3`, so existing warm
  jobs (`exams.ink_warm`, `exams.page_warm`) re-render lazily on next
  access; no migration or data rewrite is required.
- Verification: `apps/exams/tests/test_ink.py` covers the predicate,
  blank-template crop extraction and page render, the preserved
  non-blank confidence gate, and refusal of foreign print on the
  blank-template path; outcomes recorded in `docs/PROGRESS.md`.
