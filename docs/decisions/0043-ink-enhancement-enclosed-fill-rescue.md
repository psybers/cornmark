# ADR 0043: Rescuing enclosed student ink inside the printed-exclusion band

- Status: Accepted.
- Source: User-reported defect — dark filled-bubble (multiple-choice)
  marks on real Exam 1 scans almost never produced `.ink.png` variants
  or visible tint; verified against the answer-grouping benchmark
  crops (P1/P4 bubble questions ~15–20% ink coverage vs ~100% for
  handwriting questions).
- Affected phases: 3, 11 (same surfaces as [ADR 0042](0042-student-ink-enhancement.md)).
- Supersedes: None (refines the exclusion detail of ADR 0042; its
  fail-closed posture is unchanged).
- Superseded by: None.

## Context and problem

ADR 0042 excludes candidate ink within a fixed 5 px dilation of the
template's printed ink to absorb residual alignment error. Real
measurement on aligned Exam 1 packet pages showed residual
misregistration of at most ~1 px, but printed bubble rings are only
~15–19 px across at 150 dpi: every pixel of a filled bubble's interior
lies within ~5 px of the printed ring, so the dilation swallowed the
entire mark. The same band also clips handwriting written close to
printed prompts.

## Options considered

- **Reduce the exclusion radius globally (e.g. 5 → 2–3 px)** —
  rejected as the primary fix: measured candidate-pixel counts 2–5 px
  from print still include a misregistration fringe tail (hundreds to
  thousands of px per page on dense pages), so a smaller blanket radius
  re-admits print fringe — the exact false positive ADR 0042 guards
  against.
- **Darkness-gated band acceptance** — rejected: scan values of fringe
  tail pixels and filled-bubble interiors overlap heavily (both are
  near-black), so darkness does not discriminate.
- **Enclosed-fill rescue (chosen)** — keep the 5 px exclusion but
  rescue band pixels only when two cheap geometric tests pass: printed
  ink lies within 12 px in *every* cardinal direction (the pixel sits
  inside a printed enclosure — bubble/checkbox ring, answer-box border,
  letter counter — never in open writing space), and the local 7×7
  candidate density is ≥ 0.6 (a solid fill, not a sparse fringe trail).
  Implemented with integral-image-style cumulative sums and a box blur
  so it stays inside the render sandbox's memory cap.
- **Connected-component labelling of template paper** — rejected:
  exact enclosure detection needs CCL over ~2 Mpx per page; the
  directional-ray approximation is O(page) with small constant memory
  and rejects open paper identically for this purpose.

## Decision

`apps.exams.ink_core` splits the printed exclusion into a 1 px core
(always excluded) plus a 2–5 px ambiguous band. Band candidates survive
only via `_rescue_ink` (enclosure + density tests above). The soft
(pencil) tier is unchanged and still excludes the full 5 px band.
`INK_PIPELINE_VERSION` bumped to `ink-enhance-v2`.

## Rationale

The only marks the band was meant to protect against are thin
misregistration trails; genuine enclosed fills are solid and
print-surrounded. Requiring *both* enclosure and density keeps the
fail-closed posture: measured on five real Exam 1 packets × six pages,
rescued pixels were ~0–90 per text/handwriting page (legit marks near
box edges) versus ~170–710 per bubble page, with ink coverage staying
≤ 0.25% — far below the 30% refusal guard.

## Consequences and tradeoffs

- Filled bubbles/check marks and ink near printed enclosures are now
  tinted; faint pencil inside enclosures may also be rescued where it
  forms a dense enough fill.
- Letter counters ('o', 'e') are enclosed paper too, but are smaller
  than the density window's effective fill — observed rescued counts on
  text-dense pages were negligible; residual risk is a rare tiny speck.
- Slightly more per-page compute/memory in the sandbox (two extra
  dilations, two cumulative-sum passes, one box blur); well inside the
  render limits — verified against the sandbox memory cap that a
  naive distance-transform implementation exceeded.
- Verification: `test_ink.py` gained synthetic filled-bubble recall,
  tint, and shifted-print refusal tests; benchmark `.ink.png`
  regeneration quantified in `docs/PROGRESS.md`.
