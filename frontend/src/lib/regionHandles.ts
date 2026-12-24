import { useLayoutEffect, useRef, useState } from "react";
import type * as React from "react";

/**
 * Shared adaptive resize-handle logic for the spatial region editors
 * (template region editor, option-regions editor). Region boxes render at
 * percentage sizes of the page image, so their CSS-pixel size shrinks with
 * small regions, narrow viewports, and browser zoom-out — while the resize
 * handles were designed as fixed 12px glyphs with 24px hit-slop. Below
 * certain rendered sizes the fixed handles crowd or overlap each other
 * (several 12px squares covering the whole region) and adjacent hit-slop
 * areas intersect, so a click can hit the wrong handle.
 *
 * WCAG 2.2 SC 2.5.8 target-size spacing cannot be satisfied for tiny
 * regions at zoomed-out scales: the targets are positioned by user-drawn
 * content geometry, not by layout. The designated equivalent alternatives
 * differ per editor and must not be conflated: the template region
 * editors pair precise numeric x/y/width/height inputs with editor zoom
 * controls that enlarge regions so handles separate; the option-regions
 * editor has no zoom controls — its alternatives are the shared spatial
 * keyboard contract on the focused region body (lib/regionKeyboard.tsx:
 * arrows move, Shift+arrows resize, Delete removes), the numeric
 * x/y/width/height inputs added with A11Y-19, and the full-size
 * controls of the region-order list (docs/target-size-audit.md
 * exception 5). This module therefore
 * *adapts* the
 * handles at small rendered sizes instead of pretending the spacing floor
 * is met — but never regresses anything for normal-sized regions, where
 * the plan is pixel-identical to the original fixed rendering. See
 * docs/target-size-audit.md for the documented exception.
 *
 * COORDINATE SYSTEM (the round-3 review correction): both region boxes
 * render with `border-2` and no padding. Absolutely positioned
 * descendants resolve against the box's PADDING box — inset 2px from the
 * border box on every side — while `useRenderedSize` measures the outer
 * BORDER box (getBoundingClientRect). All geometry below is therefore
 * derived in outer border-box coordinates: a corner glyph positioned by
 * `regionHandleStyle` has its center 1px inside the padding box edge,
 * i.e. 3px inside the border box edge. Consequently, along an edge of
 * measured length ``dim``: opposite-corner center separation is
 * ``dim - 6``; corner-to-midpoint separation is ``dim/2 - 3``; the
 * midpoint threshold is 54px (separation exactly 24px there); and
 * non-overlap becomes impossible below ``glyph + 6``.
 */

/** Edge length below which the edge-midpoint handle is hidden. Handle
 * glyph centers sit 3px inside each border-box edge (1px inside the
 * padding box, which is itself inset 2px by the border — see the module
 * docstring), so the corner-to-midpoint center separation along an edge
 * is ``edge/2 - 3``; two centered 24px slop boxes abut exactly when that
 * separation reaches 24px, i.e. at an edge length of 54px. Below that the
 * midpoint is dropped before it can crowd the corners. */
export const MIDPOINT_MIN_EDGE = 54;
/** Full-size handle glyph (h-3 w-3) and hit-slop floor. */
export const FULL_GLYPH_PX = 12;
export const MIN_GLYPH_PX = 6;
export const FULL_SLOP_PX = 24;
/** Regions whose smaller dimension is at least this keep full-size glyphs. */
export const SMALL_GLYPH_THRESHOLD = 30;

export type RegionHandleEdge = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";

export const ALL_HANDLE_EDGES: RegionHandleEdge[] = [
  "nw", "n", "ne", "e", "se", "s", "sw", "w",
];

export interface RegionHandlePlan {
  /** Which of the 8 handles render. In reduced impossible-zone plans
   * only a diagonal pair — or a single se handle — renders. */
  edges: RegionHandleEdge[];
  /** Visual glyph size in px (6–12). */
  glyph: number;
  /** Hit-slop min width/height in px. Equal to 24 (the WCAG floor)
   * whenever adjacent handles are far enough apart; shrinks only to
   * avoid overlapping the neighboring handle along that axis, never
   * below the glyph itself. */
  slopX: number;
  slopY: number;
}

/** Decide which handles render, their glyph size, and their hit-slop for
 * a region box rendered at ``width``×``height`` CSS px. Non-positive or
 * non-finite input means "unmeasured" (jsdom, hidden) and yields the full
 * default plan. */
export function planRegionHandles(width: number, height: number): RegionHandlePlan {
  if (!(width > 0) || !(height > 0) || !Number.isFinite(width) || !Number.isFinite(height)) {
    return {
      edges: [...ALL_HANDLE_EDGES],
      glyph: FULL_GLYPH_PX,
      slopX: FULL_SLOP_PX,
      slopY: FULL_SLOP_PX,
    };
  }
  const minDim = Math.min(width, height);
  const glyph = Math.min(
    FULL_GLYPH_PX,
    Math.max(MIN_GLYPH_PX, Math.round(minDim * 0.4)),
  );
  // Corner glyph centers sit 3px inside each border-box edge (see the
  // module docstring), so opposite corners are separated by
  // ``width - 6`` × ``height - 6``, not the full edge lengths. Two
  // centered slop boxes overlap once their center separation drops below
  // the slop size, and the slop can never shrink below the glyph itself —
  // so when a dimension is smaller than ``glyph + 6``, non-overlap along
  // that axis is geometrically impossible (below ~12px at the 6px glyph
  // floor). Policy for that
  // impossible zone: reduce the corners to the nw+se diagonal pair —
  // which still covers all four resize directions — or to se alone when
  // both dimensions are impossible, so exactly the rendered handles are
  // the reachable ones instead of overlapping hit areas silently
  // shadowing all but the last-DOM handle. Precise operation at these
  // scales is the documented job of the numeric inputs / keyboard nudge
  // plus the editor zoom controls (docs/target-size-audit.md).
  const slim = width < glyph + 6;
  const shorty = height < glyph + 6;
  const corners: RegionHandleEdge[] =
    slim && shorty ? ["se"] : slim || shorty ? ["nw", "se"] : ["nw", "ne", "se", "sw"];
  // Midpoints drop out entirely in a reduced plan: they would share the
  // corner columns/rows of a region narrower than the glyphs themselves,
  // visually merging even where vertical/horizontal separation technically
  // avoids hit overlap — the honest story at that scale is "use zoom or
  // the numeric inputs", not a cluster of half-coincident squares.
  const reduced = slim || shorty;
  const midpoints = ALL_HANDLE_EDGES.filter((edge) => {
    if (reduced) return false;
    if (edge === "n" || edge === "s") return width >= MIDPOINT_MIN_EDGE;
    if (edge === "e" || edge === "w") return height >= MIDPOINT_MIN_EDGE;
    return false;
  });
  const edges = ALL_HANDLE_EDGES.filter(
    (edge) => corners.includes(edge) || midpoints.includes(edge),
  );
  // Cap the slop per axis at the actual opposite-corner center
  // separation (``dim - 6``) so neighboring slops abut rather than
  // overlap wherever separation is possible at all. Midpoint handles
  // only render at/above 54px edges, where the corner-to-midpoint
  // separation ``edge/2 - 3`` is at least 24px, so the corner-to-corner
  // constraint is always the binding one. In the impossible zone the
  // diagonal-pair reduction above removes every pair that could overlap:
  // nw and se are far apart on the axis that is not impossible, and the
  // lone se handle has no neighbors at all. (Even in the single-se plan
  // the slop still shrinks with the region: cross-region spacing is
  // unknowable — a neighboring region's own affordances may sit just
  // outside the box — so keeping the slop inside the box where possible
  // is the safe default rather than a same-region necessity.)
  const slopX = Math.max(glyph, Math.min(FULL_SLOP_PX, width - 6));
  const slopY = Math.max(glyph, Math.min(FULL_SLOP_PX, height - 6));
  return { edges, glyph, slopX, slopY };
}

/** Absolute-positioning style for one handle at the given glyph size.
 * The offsets resolve against the region's padding box (inset 2px per
 * side by the border — see the module docstring), so the glyph center
 * lands 1px inside the padding-box edge, i.e. 3px inside the measured
 * border-box edge. At the full 12px glyph the corner offset is exactly
 * the original -5px, so normal-sized regions render pixel-identically
 * to before. */
export function regionHandleStyle(
  edge: RegionHandleEdge,
  glyph: number,
): React.CSSProperties {
  const o = `${1 - glyph / 2}px`;
  switch (edge) {
    case "nw":
      return { left: o, top: o, cursor: "nwse-resize" };
    case "n":
      return { left: "50%", top: o, transform: "translateX(-50%)", cursor: "ns-resize" };
    case "ne":
      return { right: o, top: o, cursor: "nesw-resize" };
    case "e":
      return { right: o, top: "50%", transform: "translateY(-50%)", cursor: "ew-resize" };
    case "se":
      return { right: o, bottom: o, cursor: "nwse-resize" };
    case "s":
      return { left: "50%", bottom: o, transform: "translateX(-50%)", cursor: "ns-resize" };
    case "sw":
      return { left: o, bottom: o, cursor: "nesw-resize" };
    case "w":
      return { left: o, top: "50%", transform: "translateY(-50%)", cursor: "ew-resize" };
  }
}

/** CSS custom properties shrinking the `.hit-slop` pseudo-element for one
 * region box, or undefined when the full 24px slop fits (the common case —
 * the utility's own default then applies and nothing changes). */
export function hitSlopVars(
  plan: RegionHandlePlan,
): React.CSSProperties | undefined {
  if (plan.slopX >= FULL_SLOP_PX && plan.slopY >= FULL_SLOP_PX) return undefined;
  return {
    "--hit-slop-min-x": `${plan.slopX}px`,
    "--hit-slop-min-y": `${plan.slopY}px`,
  } as React.CSSProperties;
}

/** Min rendered dimensions for the option-editor overlay remove button
 * (see planOverlayRemove). */
export const OVERLAY_REMOVE_FIT_MIN = 24;
export const OVERLAY_REMOVE_SEPARATION_MIN = 41;

/** Whether the option-regions editor may render its overlay remove × for
 * a region box of ``width``×``height`` CSS px (border box, as measured).
 * The button sits *inside* the region's top-left corner at
 * `left-0.5 top-0.5` — 2px in padding-box coordinates, i.e. the 16px
 * glyph spans outer border-box [4, 20] × [4, 20] with center (12, 12) —
 * so its centered 24px hit-slop spans exactly outer [0, 24] × [0, 24].
 * The hit area never extends beyond the region box, which by construction
 * cannot collide with adjacent regions, the toolbar chrome above the
 * canvas, or anything else outside the region. That placement requires:
 *
 *  - both dimensions ≥ 24px, or the slop would cross the far edges; and
 *  - separation from the same-region resize handle on at least one axis.
 *    That handle (`-bottom-1 -right-1`, padding coords) centers its
 *    glyph at outer ``dim + 2 − glyph/2`` — worst case ``dim − 4`` at
 *    the full 12px glyph — so its slop starts at worst at ``dim − 16``;
 *    a positive gap needs ``dim − 16 > 24``, i.e. width or height ≥ 41
 *    (at exactly 40 the slops merely abut; 41 keeps a real 1px gap).
 *
 * Smaller regions get NO overlay remove button at all: deletion is then
 * available only through the region-order list below the canvas, whose
 * remove buttons are full-size — a documented WCAG equivalent-control
 * path (docs/target-size-audit.md exception 3). Unmeasured sizes
 * (jsdom, hidden) default to visible, matching the handle planner. */
export function planOverlayRemove(width: number, height: number): boolean {
  if (!(width > 0) || !(height > 0) || !Number.isFinite(width) || !Number.isFinite(height)) {
    return true;
  }
  if (width < OVERLAY_REMOVE_FIT_MIN || height < OVERLAY_REMOVE_FIT_MIN) {
    return false;
  }
  return width >= OVERLAY_REMOVE_SEPARATION_MIN || height >= OVERLAY_REMOVE_SEPARATION_MIN;
}

/** Measure an element's rendered CSS-pixel size with a ResizeObserver,
 * falling back to a one-time measurement where ResizeObserver is missing.
 * Returns ``null`` until measured; jsdom performs no layout, so tests
 * always see the unmeasured (full) handle plan unless they inject sizes
 * by testing ``planRegionHandles`` directly. */
export function useRenderedSize<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      // Exact comparison, no subpixel suppression: rounding the
      // comparison could miss a threshold crossing (e.g. 47.7 → 48.1px
      // skipping past the 54px midpoint cutoff in the handle planner).
      // ResizeObserver only fires on real changes, and handle rendering
      // never feeds back into the box size, so this cannot loop.
      setSize((prev) =>
        prev && prev.width === r.width && prev.height === r.height
          ? prev
          : { width: r.width, height: r.height },
      );
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, size };
}
