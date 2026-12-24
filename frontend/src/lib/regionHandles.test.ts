import { describe, expect, it } from "vitest";

import {
  ALL_HANDLE_EDGES,
  FULL_GLYPH_PX,
  FULL_SLOP_PX,
  MIDPOINT_MIN_EDGE,
  MIN_GLYPH_PX,
  hitSlopVars,
  planRegionHandles,
  regionHandleStyle,
} from "./regionHandles";

describe("planRegionHandles", () => {
  it("returns the full default plan for normal-sized regions", () => {
    const plan = planRegionHandles(200, 150);
    expect(plan.edges).toEqual(ALL_HANDLE_EDGES);
    expect(plan.glyph).toBe(FULL_GLYPH_PX);
    expect(plan.slopX).toBe(FULL_SLOP_PX);
    expect(plan.slopY).toBe(FULL_SLOP_PX);
  });

  it("returns the full default plan when unmeasured (zero/non-finite)", () => {
    for (const [w, h] of [[0, 0], [0, 100], [100, 0], [NaN, 100], [Infinity, 100], [-5, 100]]) {
      const plan = planRegionHandles(w, h);
      expect(plan.edges).toEqual(ALL_HANDLE_EDGES);
      expect(plan.glyph).toBe(FULL_GLYPH_PX);
      expect(plan.slopX).toBe(FULL_SLOP_PX);
      expect(plan.slopY).toBe(FULL_SLOP_PX);
    }
  });

  it("keeps the full 24px slop at exactly the midpoint threshold", () => {
    const plan = planRegionHandles(MIDPOINT_MIN_EDGE, MIDPOINT_MIN_EDGE);
    expect(plan.edges).toEqual(ALL_HANDLE_EDGES);
    expect(plan.slopX).toBe(FULL_SLOP_PX);
    expect(plan.slopY).toBe(FULL_SLOP_PX);
  });

  it("hides n/s midpoint handles when the width drops below the threshold", () => {
    const plan = planRegionHandles(MIDPOINT_MIN_EDGE - 1, 200);
    expect(plan.edges).not.toContain("n");
    expect(plan.edges).not.toContain("s");
    expect(plan.edges).toContain("e");
    expect(plan.edges).toContain("w");
    for (const corner of ["nw", "ne", "se", "sw"]) {
      expect(plan.edges).toContain(corner);
    }
  });

  it("hides e/w midpoint handles when the height drops below the threshold", () => {
    const plan = planRegionHandles(200, MIDPOINT_MIN_EDGE - 1);
    expect(plan.edges).not.toContain("e");
    expect(plan.edges).not.toContain("w");
    expect(plan.edges).toContain("n");
    expect(plan.edges).toContain("s");
  });

  it("hides all midpoint handles for small regions in both dimensions", () => {
    const plan = planRegionHandles(30, 30);
    expect(plan.edges).toEqual(["nw", "ne", "se", "sw"]);
  });

  it("keeps full-size glyphs at and above the small-glyph threshold", () => {
    expect(planRegionHandles(30, 30).glyph).toBe(FULL_GLYPH_PX);
    expect(planRegionHandles(100, 30).glyph).toBe(FULL_GLYPH_PX);
  });

  it("shrinks glyphs proportionally below the threshold, floored at the minimum", () => {
    expect(planRegionHandles(25, 25).glyph).toBe(10);
    expect(planRegionHandles(20, 40).glyph).toBe(8);
    expect(planRegionHandles(10, 10).glyph).toBe(MIN_GLYPH_PX);
    expect(planRegionHandles(4, 4).glyph).toBe(MIN_GLYPH_PX);
  });

  it("never shrinks the slop while adjacent handles are far enough apart", () => {
    // Widths in [24, 48): midpoints hidden, corners separated by the full
    // width — a 24px slop fits without overlapping the opposite corner.
    expect(planRegionHandles(47, 200).slopX).toBe(FULL_SLOP_PX);
    expect(planRegionHandles(24, 24).slopX).toBe(FULL_SLOP_PX);
  });

  it("shrinks the slop per-axis only below 24px of separation", () => {
    const narrow = planRegionHandles(20, 200);
    expect(narrow.slopX).toBe(20);
    expect(narrow.slopY).toBe(FULL_SLOP_PX);
    const short = planRegionHandles(200, 18);
    expect(short.slopX).toBe(FULL_SLOP_PX);
    expect(short.slopY).toBe(18);
  });

  it("never shrinks the slop below the glyph itself", () => {
    const tiny = planRegionHandles(5, 5);
    expect(tiny.glyph).toBe(MIN_GLYPH_PX);
    expect(tiny.slopX).toBeGreaterThanOrEqual(tiny.glyph);
    expect(tiny.slopY).toBeGreaterThanOrEqual(tiny.glyph);
  });
});

describe("hitSlopVars", () => {
  it("is undefined for the full-size plan so the CSS default applies unchanged", () => {
    expect(hitSlopVars(planRegionHandles(200, 200))).toBeUndefined();
    expect(hitSlopVars(planRegionHandles(47, 200))).toBeUndefined();
  });

  it("emits per-axis custom properties only when the slop must shrink", () => {
    const vars = hitSlopVars(planRegionHandles(20, 200)) as Record<string, string>;
    expect(vars["--hit-slop-min-x"]).toBe("20px");
    expect(vars["--hit-slop-min-y"]).toBe("24px");
  });
});

describe("regionHandleStyle", () => {
  it("reproduces the original fixed offsets exactly at the full 12px glyph", () => {
    expect(regionHandleStyle("nw", FULL_GLYPH_PX)).toEqual({
      left: "-5px",
      top: "-5px",
      cursor: "nwse-resize",
    });
    expect(regionHandleStyle("se", FULL_GLYPH_PX)).toEqual({
      right: "-5px",
      bottom: "-5px",
      cursor: "nwse-resize",
    });
    expect(regionHandleStyle("n", FULL_GLYPH_PX)).toEqual({
      left: "50%",
      top: "-5px",
      transform: "translateX(-50%)",
      cursor: "ns-resize",
    });
    expect(regionHandleStyle("e", FULL_GLYPH_PX)).toEqual({
      right: "-5px",
      top: "50%",
      transform: "translateY(-50%)",
      cursor: "ew-resize",
    });
  });

  it("keeps smaller glyphs centered on the same corner point", () => {
    // Glyph center stays at the corner: offset grows less negative as the
    // glyph shrinks.
    expect(regionHandleStyle("nw", 6).left).toBe("-2px");
    expect(regionHandleStyle("se", 8).right).toBe("-3px");
  });
});
