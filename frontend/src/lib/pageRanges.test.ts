import { describe, expect, it } from "vitest";

import { formatPageRanges } from "./pageRanges";

describe("formatPageRanges", () => {
  it("returns an empty string for no pages", () => {
    expect(formatPageRanges([])).toBe("");
  });

  it("renders a single page", () => {
    expect(formatPageRanges([4])).toBe("5");
  });

  it("collapses a consecutive run into one range", () => {
    expect(formatPageRanges([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11])).toBe("1-12");
  });

  it("keeps non-contiguous pages separate", () => {
    expect(formatPageRanges([4, 5, 6, 7, 8, 13])).toBe("5-9, 14");
  });

  it("renders isolated pages without dashes", () => {
    expect(formatPageRanges([2, 4, 7])).toBe("3, 5, 8");
  });

  it("sorts out-of-order maps before ranging", () => {
    expect(formatPageRanges([13, 4, 5, 6, 7, 8])).toBe("5-9, 14");
  });

  it("deduplicates repeated indices", () => {
    expect(formatPageRanges([0, 0, 1, 1, 2])).toBe("1-3");
  });
});
