import { describe, expect, it } from "vitest";

import {
  ALL_HANDLE_EDGES,
  FULL_GLYPH_PX,
  FULL_SLOP_PX,
  MIDPOINT_MIN_EDGE,
  MIN_GLYPH_PX,
  hitSlopVars,
  planOverlayRemove,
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

  it("keeps midpoints and the full 24px slop at exactly the 54px midpoint threshold", () => {
    // Corner glyph centers sit 3px inside each border-box edge (padding
    // box inset 2px + 1px handle offset), so corner-to-midpoint separation
    // is edge/2 - 3: exactly 24px at a 54px edge — the centered 24px
    // slops abut but do not overlap.
    const plan = planRegionHandles(MIDPOINT_MIN_EDGE, MIDPOINT_MIN_EDGE);
    expect(MIDPOINT_MIN_EDGE).toBe(54);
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

  it("never shrinks the slop while opposite corners are at least 24px apart", () => {
    // Corner centers are dim-6 apart: at width 30 the separation is
    // exactly 24px, so the full slop abuts without overlapping. Widths in
    // [30, 54) have no midpoint handles, so corner separation is the only
    // constraint.
    expect(planRegionHandles(53, 200).slopX).toBe(FULL_SLOP_PX);
    expect(planRegionHandles(30, 30).slopX).toBe(FULL_SLOP_PX);
    expect(planRegionHandles(30, 30).slopY).toBe(FULL_SLOP_PX);
  });

  it("shrinks the slop per-axis to the real center separation below that", () => {
    // Width 29 → centers 23px apart → slop 23 (abutting, not overlapping).
    const narrow = planRegionHandles(29, 200);
    expect(narrow.slopX).toBe(23);
    expect(narrow.slopY).toBe(FULL_SLOP_PX);
    const short = planRegionHandles(200, 20);
    expect(short.slopX).toBe(FULL_SLOP_PX);
    expect(short.slopY).toBe(14);
  });

  it("never overlaps adjacent slops wherever separation is geometrically possible", () => {
    // For every size at/above the glyph+6 floor in both dimensions, the
    // slop must fit within the center separation along each axis.
    for (const dim of [12, 13, 15, 20, 23, 25, 26, 30, 40, 49, 53, 54, 100]) {
      const plan = planRegionHandles(dim, dim);
      expect(plan.slopX).toBeLessThanOrEqual(dim - 6);
      expect(plan.slopY).toBeLessThanOrEqual(dim - 6);
    }
  });

  it("never shrinks the slop below the glyph itself", () => {
    const tiny = planRegionHandles(5, 5);
    expect(tiny.glyph).toBe(MIN_GLYPH_PX);
    expect(tiny.slopX).toBeGreaterThanOrEqual(tiny.glyph);
    expect(tiny.slopY).toBeGreaterThanOrEqual(tiny.glyph);
  });

  it("reduces to the nw+se diagonal pair when one dimension makes non-overlap impossible", () => {
    // Width 11 with a 6px glyph floor: centers would be 5px apart, closer
    // than any legal slop — horizontal non-overlap is impossible. The
    // diagonal pair still covers all four resize directions, and the two
    // remaining handles are far apart on the long axis.
    const slim = planRegionHandles(11, 200);
    expect(slim.edges).toEqual(["nw", "se"]);
    const shorty = planRegionHandles(200, 11);
    expect(shorty.edges).toEqual(["nw", "se"]);
    // Boundary: width 12 with glyph 6 → centers exactly 6 apart, slop can
    // still abut at glyph size — no reduction.
    expect(planRegionHandles(12, 200).edges).toContain("ne");
    // Widths 8–10 reduce too — the reviewer's 8×8 case can no longer
    // render an overlapping unreduced plan.
    expect(planRegionHandles(8, 200).edges).toEqual(["nw", "se"]);
  });

  it("reduces to a single se handle when both dimensions are impossible", () => {
    // At 2×2 all four corner centers would nearly coincide; overlapping
    // hit areas would shadow every handle but the last in DOM order.
    // One explicit handle is honest and reachable.
    expect(planRegionHandles(2, 2).edges).toEqual(["se"]);
    expect(planRegionHandles(8, 8).edges).toEqual(["se"]);
  });

  it("keeps midpoint handles out of reduced small-region plans", () => {
    for (const plan of [planRegionHandles(11, 200), planRegionHandles(2, 2)]) {
      for (const mid of ["n", "s", "e", "w"]) {
        expect(plan.edges).not.toContain(mid);
      }
    }
  });
});

describe("hitSlopVars", () => {
  it("is undefined for the full-size plan so the CSS default applies unchanged", () => {
    expect(hitSlopVars(planRegionHandles(200, 200))).toBeUndefined();
    expect(hitSlopVars(planRegionHandles(53, 200))).toBeUndefined();
  });

  it("emits per-axis custom properties only when the slop must shrink", () => {
    const vars = hitSlopVars(planRegionHandles(29, 200)) as Record<string, string>;
    expect(vars["--hit-slop-min-x"]).toBe("23px");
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

describe("planOverlayRemove", () => {
  it("defaults to visible when unmeasured (jsdom/hidden)", () => {
    expect(planOverlayRemove(0, 0)).toBe(true);
    expect(planOverlayRemove(NaN, 40)).toBe(true);
  });

  it("is visible when both dimensions fit the slop and at least one axis separates", () => {
    expect(planOverlayRemove(41, 24)).toBe(true); // wide-short MC bubble row
    expect(planOverlayRemove(24, 41)).toBe(true); // tall-narrow field
    expect(planOverlayRemove(100, 100)).toBe(true);
  });

  it("is hidden when the slop cannot fit inside the region", () => {
    expect(planOverlayRemove(23, 100)).toBe(false);
    expect(planOverlayRemove(100, 23)).toBe(false);
  });

  it("is hidden when neither axis separates from the resize handle", () => {
    expect(planOverlayRemove(40, 40)).toBe(false);
    expect(planOverlayRemove(30, 24)).toBe(false);
    expect(planOverlayRemove(24, 24)).toBe(false);
    // The reviewer's hit-tested failure case: 39×24 must NOT render.
    expect(planOverlayRemove(39, 24)).toBe(false);
  });

  it("boundary arithmetic: separation needs dim - 16 > 24", () => {
    // The resize glyph centers at outer dim + 2 - glyph/2 (worst case
    // dim - 4 at the full glyph), so its slop starts at worst at dim - 16;
    // the remove slop ends at 24 inside the opposite corner. 41 leaves a
    // real 1px gap, 40 merely abuts and below overlaps — pinned so the
    // constants can't drift apart.
    expect(planOverlayRemove(41, 24)).toBe(true);
    expect(planOverlayRemove(40, 24)).toBe(false);
    expect(planOverlayRemove(24, 40)).toBe(false);
    expect(planOverlayRemove(24, 41)).toBe(true);
  });
});
