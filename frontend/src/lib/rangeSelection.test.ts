import { describe, expect, it } from "vitest";

import { applyRangeToggle } from "./rangeSelection";

const IDS = [3, 4, 5, 6, 7, 8];

describe("applyRangeToggle", () => {
  it("toggles a single item on plain click and anchors it", () => {
    const res = applyRangeToggle(IDS, new Set(), null, 3, false);
    expect([...res.next]).toEqual([3]);
    expect(res.anchor).toBe(3);
  });

  it("selects the inclusive range on shift+click", () => {
    let sel = new Set<number>();
    let anchor: number | null = null;
    let res = applyRangeToggle(IDS, sel, anchor, 3, false);
    sel = res.next;
    anchor = res.anchor;
    res = applyRangeToggle(IDS, sel, anchor, 8, true);
    expect([...res.next].sort()).toEqual([3, 4, 5, 6, 7, 8]);
    // Anchor is preserved so a second shift+click extends from it.
    expect(res.anchor).toBe(3);
  });

  it("deselects the range when the shift+clicked item is selected", () => {
    // Select 3-8, then unselect 5-7: click 7 (plain), shift+click 5.
    let res = applyRangeToggle(IDS, new Set(), null, 3, false);
    let sel = res.next;
    res = applyRangeToggle(IDS, sel, res.anchor, 8, true);
    sel = res.next;
    expect([...sel].sort()).toEqual(IDS);

    res = applyRangeToggle(IDS, sel, res.anchor, 7, false);
    sel = res.next;
    expect(res.anchor).toBe(7);
    expect([...sel].sort()).toEqual([3, 4, 5, 6, 8]);

    res = applyRangeToggle(IDS, sel, res.anchor, 5, true);
    sel = res.next;
    expect([...sel].sort()).toEqual([3, 4, 8]);
  });

  it("works in either direction", () => {
    const res = applyRangeToggle(IDS, new Set([8]), 8, 3, true);
    expect([...res.next].sort()).toEqual([3, 4, 5, 6, 7, 8]);
  });

  it("falls back to a plain toggle when the anchor left the list", () => {
    const res = applyRangeToggle(IDS, new Set([3]), 99, 5, true);
    expect([...res.next].sort()).toEqual([3, 5]);
    expect(res.anchor).toBe(5);
  });

  it("ignores ids outside the ordered list", () => {
    const res = applyRangeToggle(IDS, new Set([3]), 3, 42, true);
    expect([...res.next]).toEqual([3]);
    expect(res.anchor).toBe(3);
  });
});
