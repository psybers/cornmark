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
| Scan-batch preview close × (`ScanBatchesPage`, raw `<button>`) | ~18×26px (`text-lg leading-none`, **no vertical padding** — the original audit's "28px+" claim was wrong because `leading-none` collapses line-height to the font size) | `min-h-6 min-w-6` + flex centering |
| Disclosure `<summary>` rows (9 production instances: `InlineDisclosure`, debug dialog, page transcript, thumb-editor page text, review/attempt/answer-group disclosures) | full-width but only ~13–20px tall | `py-1` (or `py-1.5` for the 11px thumb-editor summary) added — padding rather than `display: flex` so the native disclosure triangle survives in every engine; heights now ≥24px for text-xs and larger |
| Answer-group selection checkboxes (`AnswerGroupsPage` merge/split/new-group `RangeCheckbox` rows) | author-sized 16×16 (`h-4 w-4`), bare input with aria-label only — no label-row target, in a high-frequency shift-click range-selection workflow | actual size `h-6 w-6` (24×24); alignment spacer spans updated to match |

### C. Small-visual affordances with hit-slop expansion

| Control | Visual size | Hit area |
| --- | --- | --- |
| Template-region resize handles (`templateRegionEditor`, up to 8 edge/corner handles) | 12×12px for normal-sized regions; shrinks proportionally (never below 6×6) when the rendered region is very small | ≥24×24 via `.hit-slop` for normal-sized regions; shrunk only to fit within the region at tiny rendered sizes — see exception 5 |
| Template-region overlay remove × (`templateRegionEditor`) | 24×24 (`Button` xs floor) | n/a — repositioned; see hit-area collision analysis below |
| Option-region resize handle (`OptionRegionsEditor`) | 12×12px for normal-sized regions; same adaptive shrinking | ≥24×24 via `.hit-slop`; same small-region adaptation — see exception 5 |
| Option-region overlay remove × (`OptionRegionsEditor`) | 16×16px, inside the region's own top-left corner so the hit area never leaves the region box; hidden entirely on small regions — deletion then via the full-size region-order list buttons (exception 3) | ≥24×24 via `.hit-slop` whenever rendered |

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
| ExamTemplate dialog close × | shared `Button` xs — covered by the primitive floor (the `leading-none` glyph sizing does not shrink the box) |
| Checkbox/radio inputs inside wrapping `<label>` rows (grading controls etc.) | the padded label row is the click target (≥24px tall), consistent with the WCAG target being the clickable region rather than the glyph |
| Unstyled native checkboxes with no author sizing (`VerifyMatchesPage` candidate selection ~704, `QuizQuestionEditor` applicable-question grid ~452–471) | **user-agent exception** claimed, documented honestly: these inputs carry no author sizing, so SC 2.5.8's user-agent exception applies ("the size of the target is determined by the user agent and is not modified by the author"). They are *not* the answer-grouping case — those were author-sized `h-4 w-4` and are fixed in section B. If either surface is ever restyled with explicit sizing, the exception lapses and the control must meet 24×24 directly. |

## Documented exceptions and rationale

1. **Template/option region bodies** (the draggable region rectangles
   themselves): sized by user-drawn content geometry, not by control
   design. Tiny regions are an inherent consequence of the document being
   annotated — this is the WCAG "essential" exception in spirit. The
   operable alternative for the *template* region editors already exists:
   every region there exposes numeric x/y/width/height inputs (shipped
   in #590), so precise operation never depends on the small spatial
   target. The *option*-regions editor has no numeric inputs — its
   alternatives are keyboard nudge/resize on the region body and the
   full-size region-order list controls (see exception 5); numeric
   inputs for it are a recorded follow-up gap, not a shipped feature.
   Keyboard canvas editing is tracked separately under A11Y-03.
2. **Resize-handle hit-slop overlap on small regions** (corrected
   arithmetic): each 12px handle carries a centered 24px slop, so slop
   areas reach 11px beyond the handle box on every side. Along one edge
   of a region, a corner handle's slop and the edge-center handle's slop
   first intersect when the edge length drops below **48px** (two
   centered 24px slop boxes abut at exactly 48px; strictly, with the 1px
   handle-center offset, intersection begins just under 50px), and the
   two corner handles of one edge intersect below ~26px. So overlap is a
   normal condition for small regions, not an edge case at 24px.
   Accepted because the overlapping slop is centered on each handle, the
   visual affordances remain distinct, grabbing the "wrong" handle still
   resizes the same region, and the numeric inputs provide a non-spatial
   precise alternative (same as above). **Updated by exception 5:** the
   handles are now adaptive — midpoint handles drop out before they can
   crowd corners, glyphs shrink on very small regions, and the slop
   itself shrinks rather than overlapping neighbors — so the overlap this
   item originally accepted no longer occurs along region edges —
   except inside the sub-8px impossible zone, where overlapping hit
   areas are avoided by *reducing the handle set* rather than by
   accepting overlap (see exception 5(d)).
3. **Option-region overlay remove ×** (`OptionRegionsEditor`) —
   collision-free inside placement with a list-only small-region
   exception: the button now sits *inside* the region's own top-left
   corner (16px glyph at left/top 4px, center (12, 12)), so its centered
   24px hit-slop spans exactly [0, 24] × [0, 24] relative to the region —
   entirely within the region box. By construction the hit area can never
   reach adjacent regions (MC bubbles are commonly spaced closer than
   40px, which broke the earlier `-right-9 -top-9` diagonal-outside
   placement whose slop covered x ∈ [W+16, W+40], y ∈ [−40, −16]) or the
   toolbar chrome above the canvas (which that placement also hit for
   regions near the canvas top). Separation from the same-region resize
   handle (bottom-right; worst-case slop start `dim − 14` per axis) is
   guaranteed by rendering the overlay button only when at least one
   axis separates: `dim − 14 > 24` means width or height ≥ 39px, and both
   dimensions must be ≥ 24px for the slop to fit inside at all
   (`planOverlayRemove` in `lib/regionHandles.ts`; unit-tested boundary
   arithmetic). **Documented exception:** regions smaller than that —
   which includes many individually small MC bubbles at zoomed-out
   scales — get NO overlay remove button; deletion is then available
   only through the region-order list below the canvas, whose per-region
   remove buttons are full-size `min-h-6 min-w-6` targets. That is the
   exact configuration WCAG's equivalent-control exception anticipates:
   the same action, on the same page, through a compliant target. The
   keyboard path is unaffected (the region body remains focusable with
   arrow-key nudge/resize), and normal-sized regions keep the convenient
   overlay remove at a full 24×24.

### Hit-area collision analysis — template remove × vs `ne` handle

The template-editor remove × was originally at `-right-6 -top-6`: its
24×24 box then occupied x ∈ [W, W+24], y ∈ [-24, 0] relative to the
region's top-right corner — and the `ne` handle's slop (x ∈ [W−13, W+11],
y ∈ [-11, 13]) overlapped its bottom-left quadrant by ~11×11px. Because
the handles render later in DOM order, the slop hit-tested *above* the
delete button: clicks in the overlap started a resize instead of
deleting (review blocker). The button now sits at `-right-9 -top-9`,
occupying x ∈ [W+12, W+36], y ∈ [-36, -12] — no overlap with any
right-side handle slop on the x-axis (slops end at W+11) **and** no
overlap on the y-axis (slops begin at −11), for any region size; the
horizontal separation alone suffices independently of height because
all right-side handles (`ne`, `e`, `se`) share the same x-extent, and
the edge-center `n` handle's slop can never reach x > W+12 (its maximum
is W/2+12). The same analysis applies to the other three corners by
symmetry: each corner's slop extends 11px past the corner diagonally,
and no other overlay control exists near the remaining corners.
4. **Checkbox/radio native glyphs**: see E — label-wrapped instances use
   the label row as the target; unstyled instances claim the user-agent
   exception with the exact scope documented there. Author-sized
   checkboxes have no exception — the answer-grouping ones are fixed in
   section B, and any future author-sized checkbox below 24×24 is a
   regression to fix, not an exception.
5. **Adaptive resize handles on tiny rendered regions** (both region
   editors, added in the 400%-zoom manual-pass follow-up): region boxes
   render at percentage sizes of the page image, so small regions —
   checkbox bubbles, narrow fields — and *every* region at narrow
   viewports or high browser zoom can render smaller than the fixed 12px
   handles themselves. Multiple overlapping 12px squares then cover the
   region visually, and the centered 24px hit-slop areas of adjacent
   handles intersect, so a click can hit the wrong handle. The editors now
   measure each region box's rendered CSS-pixel size
   (`useRenderedSize`/`planRegionHandles` in `lib/regionHandles.ts`) and
   adapt, using geometry derived from the actual handle positioning
   (corner glyph centers sit 1px inside each border edge, so
   opposite-corner center separation is `dim − 2` and corner-to-midpoint
   separation is `edge/2 − 1` — not the full edge length):

   (a) edge-midpoint handles are hidden when they would crowd the corners
   — n/s below **50px** width, e/w below 50px height: at exactly 50px the
   corner-to-midpoint separation is `50/2 − 1 = 24px`, so the centered
   24px slops abut without overlapping; any shorter edge would overlap.
   (b) the visual glyph scales down proportionally below a 30px minimum
   dimension, never below 6px. (c) the hit-slop shrinks per axis below
   24px only when neighboring handles are closer together than 24px —
   capped at the real center separation (`dim − 2`) so adjacent slops
   abut rather than overlap, and never shrinking below the glyph itself.
   (d) below `glyph + 2` in a dimension (≤7px at the 6px floor) non-overlap
   is geometrically impossible — the centers are closer together than any
   legal slop. There the plan *reduces* handles instead of accepting
   overlapping hit areas that would silently shadow every handle but the
   last in DOM order: the nw+se diagonal pair when one dimension is
   impossible (still covering all four resize directions), a single se
   handle when both are; midpoints drop out entirely in reduced plans
   because they would visually merge with the corner columns/rows at that
   scale even where their hit areas technically separate.

   The SC 2.5.8 spacing constraint genuinely cannot be met for tiny
   regions at zoomed-out scales: the targets sit at user-drawn content
   geometry, not author-controlled layout. The honest alternatives differ
   per editor — do not cite controls that do not exist:

   - **Template region editors** (exam/PDF): every region exposes precise
     numeric page/x/y/width/height inputs (shipped in #590), and the
     editor's zoom controls enlarge regions so handles separate.
   - **Option-regions editor**: there are **no numeric inputs and no zoom
     controls** on this surface. What exists: keyboard spatial editing on
     the focused region body (arrow keys nudge, Shift+arrows resize —
     operable at any rendered size, though still spatial rather than
     precise-form), drag-to-create at whatever size the user draws, and
     the region-order list below the canvas with full-size remove/reorder
     buttons. This is a weaker accommodation story than the template
     editors — the remaining gap (numeric inputs for option regions) is
     recorded as a follow-up rather than papered over.

   Nothing changes for normal-sized regions: at/above the thresholds the
   plan is pixel-identical to the original fixed rendering (same offsets,
   12px glyphs, 24px slop — pinned by unit tests), and no other hit-slop
   surface may set the `--hit-slop-min-x/y` shrink variables (enforced
   by the target-size guard).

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
