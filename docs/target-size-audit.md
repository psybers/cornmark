# Target-size audit (A11Y-17)

WCAG 2.2 SC 2.5.8 Target Size (Minimum): interactive targets must be at
least 24×24 CSS px, unless a documented exception applies (spacing,
equivalent control, inline-in-text, user-agent default, or essential
size). This audit inventories the compact affordances in the staff UI,
records before/after sizes, and documents the exceptions claimed. The
internal target remains the stronger reading: frequent grading actions
should exceed the floor, and nothing below 24×24 may ship without a
written rationale here.

## Design token and enforcement

- **Token floor: `min-h-6`/`min-w-6` (24×24 CSS px)** on every size of the
  shared `Button` primitive, with `inline-flex items-center justify-center`
  centering so the minimum-size box never misaligns short labels. The min
  constraints survive call-site padding overrides because `twMerge`
  resolves padding conflicts in favor of the override while the
  independent `min-h`/`min-w` properties still apply.
- **`.hit-slop` utility** (`index.css`): a centered `::after`
  pseudo-element with `width/height: 100%` plus `min-width/min-height:
  24px`, expanding the hit-testable area of a compact positioned element
  to at least 24×24 CSS px without enlarging the visible glyph. Used for
  canvas-overlay affordances where visual density is essential.
- **Regression guard**: `src/target-size-guard.test.ts` pins the
  primitive tokens, the hit-slop definition and its audit use sites, the
  widened destructive-control separation, and forbids new fixed-size
  tiny `<button>` targets without hit-slop.

## Inventory and actions taken

### A. Shared primitive (systemic fix — ~250 usages)

| Control | Before | After |
| --- | --- | --- |
| `Button size="xs"` (148 usages: table-row actions, rubric scoring buttons, verify-matches controls, extension rows, inline confirm/cancel) | ~20px tall (`text-xs` 16px line-height + 4px padding), single-glyph labels ~15–20px wide | ≥24×24 enforced via `min-h-6 min-w-6` (visual height grows to 24px; width floor for glyph-only buttons) |
| `Button size="sm"`/`md`/`lg` (102+ usages) | height already ≥28px; width unbounded below 24px for single glyphs | same explicit 24×24 floor so padding overrides cannot shrink targets below the minimum |

### B. Compact one-off controls enlarged to the floor

| Control | Before | After |
| --- | --- | --- |
| Markdown toolbar buttons (`MarkdownEditor`, `MarkdownField`) | ~19px tall (`px-1.5 py-0.5 text-[11px]`), narrow glyph widths | `min-h-6 min-w-6` + flex centering; glyphs unchanged |
| Markdown Write/Preview segmented toggle (`MarkdownModeToggle`) | ~20px tall | `min-h-6` |
| MarkdownEditor cancel × | ~18×20px (`px-1.5 py-0.5 leading-none`) | `min-h-6 min-w-6` + `py-1` |
| `RegradeRequestStatus` close × | ~18×20px | same treatment |
| `AttemptDebugDialog` close × | ~18×20px | same treatment |
| Option-region reorder ↑↓ and remove × list buttons (`OptionRegionsEditor`) | ~16×16px (`px-1`, no vertical padding) | `min-h-6 min-w-6` + flex centering |
| Outline drag-to-reorder handle (`OutlinePage`) | ~16px tall | `min-h-6 min-w-6` + flex centering |

### C. Small-visual affordances with hit-slop expansion

| Control | Visual size | Hit area |
| --- | --- | --- |
| Template-region resize handles (`templateRegionEditor`, 8 edge/corner handles) | 12×12px (unchanged) | ≥24×24 via `.hit-slop` |
| Option-region resize handle (`OptionRegionsEditor`) | 12×12px (unchanged) | ≥24×24 via `.hit-slop` |
| Option-region overlay remove × (`OptionRegionsEditor`) | 16×16px (unchanged) | ≥24×24 via `.hit-slop` |

### D. Destructive-control separation

- Inline destructive-confirm rows (`QuizQuestionEditor` outline delete,
  `RubricPanel` item delete, `OutlinePage` question delete): the gap
  between the destructive **Confirm** and the cancel action widened from
  4px (`gap-1`) to 8px (`gap-2`). The red-tinted confirm cluster is itself
  visually distinct, and confirmation is a two-step pattern, so residual
  misclick risk is recoverable.
- `ExtensionsPage` rows already separate edit/delete/confirm/keep with
  `gap-2`/`gap-3` — audited, no change needed.
- Reorder rows mixing destructive remove buttons with move controls
  (`OptionRegionsEditor` order list, outline rows) rely on the two-step
  confirm pattern for recovery; the remove control keeps the
  `textDanger`/red treatment so it is visually distinct from neutral
  neighbors.

### E. Audited and already compliant (no change)

| Control | Measured/derived size |
| --- | --- |
| PDF pan-pad buttons (`PdfPane`, A11Y-21) | 28×28px fixed (`h-7 w-7`) |
| Lightbox close/enlarge (`ScreenshotLightbox`) | 40×40px / 48×48px |
| PDF viewer dialog close/page/zoom/rotate (`PdfViewerDialog`) | 28–44px tall |
| `CopyIconButton` | exactly 24×24px (`p-1` + 16px icon) |
| `InkToggle` switch | ~24px tall with text label widening beyond 24px |
| Grading-workspace shortcuts toggle | 28px+ (`px-2 py-1 text-xl`) |
| ExamTemplate/ScanBatches disclosure close × buttons | 28px+ tall (`text-xl`/`text-lg leading-none` + padding) |
| Checkbox/radio inputs | native ~13–16px, **but** every instance sits inside a wrapping `<label>` with row padding, making the full label row the click target (≥24px tall) — the label association is the compliant target, consistent with the WCAG target being the clickable region rather than the glyph |

## Documented exceptions and rationale

1. **Template/option region bodies** (the draggable region rectangles
   themselves): sized by user-drawn content geometry, not by control
   design. Tiny regions are an inherent consequence of the document being
   annotated — this is the WCAG "essential" exception in spirit, and the
   operable alternative already exists: every region exposes numeric
   x/y/width/height inputs (shipped in #590), so precise operation never
   depends on the small spatial target. Keyboard canvas editing is
   tracked separately under A11Y-03.
2. **Resize-handle hit-slop overlap on very small regions**: when a
   region is smaller than ~24px, adjacent handle hit areas may overlap.
   Accepted because the overlapping slop is centered on each handle, the
   visual affordances remain distinct, and the numeric inputs provide a
   non-spatial precise alternative (same as above).
3. **Checkbox/radio native glyphs**: see E — the label row, not the
   glyph, is the target. Where a bare checkbox ever ships without a
   wrapping/associated label, that is a regression to fix, not an
   exception.

## What axe cannot check — manual measurement notes

axe-core has no target-size rule enabled by default (the
`target-size` rule is experimental and evaluates only visible
obstruction); the following was verified by source-level measurement
(computed padding + line-height arithmetic) rather than rendered
bounding-box measurement:

- Button xs heights derived from token arithmetic (16px line-height +
  padding), not from a rendered-browser measurement of every instance.
- The `.hit-slop` expansion was verified by CSS inspection (centered
  pseudo-element, `min-width/min-height: 24px`); jsdom does not perform
  layout, so component tests assert the presence of the utility class and
  tokens, not rendered geometry.
- **Not yet done (manual follow-up)**: a rendered-browser spot check
  with devtools measuring the computed hit area of (a) an xs table-row
  button, (b) a template resize handle, (c) a Markdown toolbar button,
  and verification that hit-slop overlap on minimum-size regions behaves
  as documented. This should be recorded against a running stack when
  the next accessibility manual-evidence pass happens (see TESTING.md).
- Touch-heavy 44×44 upscaling is **not** applied anywhere: the staff UI
  is a desktop-first grading/console workflow and no touch-first surface
  was identified in the audit; the 24px floor with the pan-pad/dialog
  controls already at 28–48px was judged adequate. Revisit if a
  touch-first surface (e.g. tablet grading) is productized.

## Layout-impact notes

- Dense tables/toolbars using xs buttons grow from ~20px to 24px row
  contribution. This was accepted deliberately: honest target size is the
  point of the criterion, and the 4px increase is modest against typical
  row padding. Where density is truly essential (canvas overlays),
  hit-slop keeps visuals compact instead — the hit area, not the glyph,
  is what must reach 24px.
