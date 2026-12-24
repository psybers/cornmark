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
 * content geometry, not by layout. The designated equivalent alternative
 * is the precise numeric/form editing path (and keyboard nudge in the
 * option editor); both editors also provide zoom controls that enlarge
 * regions so the handles separate. This module therefore *adapts* the
 * handles at small rendered sizes instead of pretending the spacing floor
 * is met — but never regresses anything for normal-sized regions, where
 * the plan is pixel-identical to the original fixed rendering. See
 * docs/target-size-audit.md for the documented exception.
 */

/** Edge length below which the edge-midpoint handle is hidden: two
 * centered 24px slop boxes (corner + midpoint) first intersect just under
 * 48–50px, so the midpoint is dropped before it can crowd the corners. */
export const MIDPOINT_MIN_EDGE = 48;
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
  /** Which of the 8 handles render. Corners always render. */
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
  const edges = ALL_HANDLE_EDGES.filter((edge) => {
    if (edge === "n" || edge === "s") return width >= MIDPOINT_MIN_EDGE;
    if (edge === "e" || edge === "w") return height >= MIDPOINT_MIN_EDGE;
    return true;
  });
  // The slop is centered on the handle, so two handles along an axis
  // overlap once their separation drops below the slop size. Midpoint
  // handles are hidden below 48px, leaving corners separated by the full
  // edge length — capping the slop at that length keeps hit areas out of
  // each other. At/above 48px the midpoint-to-corner separation is at
  // least 24px, so the full 24px slop always fits.
  const slopX = Math.max(glyph, Math.min(FULL_SLOP_PX, width));
  const slopY = Math.max(glyph, Math.min(FULL_SLOP_PX, height));
  return { edges, glyph, slopX, slopY };
}

/** Absolute-positioning style for one handle at the given glyph size.
 * At the full 12px glyph the corner offset is exactly the original -5px,
 * so normal-sized regions render pixel-identically to before. */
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
      setSize((prev) =>
        prev && Math.abs(prev.width - r.width) < 0.5 && Math.abs(prev.height - r.height) < 0.5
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
