import { describe, expect, it } from "vitest";

import {
  formatAttempts,
  formatCompactPointValue,
  formatCompactScoreOutOf,
  formatCount,
  formatPoints,
  formatScoreOutOf,
  pointsLabel,
  sumPoints,
} from "./points";

describe("points formatting", () => {
  it("uses pt only for singular positive or negative point values", () => {
    expect(pointsLabel("1.00")).toBe("pt");
    expect(pointsLabel("-1.00")).toBe("pt");
    expect(pointsLabel("0")).toBe("pts");
    expect(pointsLabel("2.50")).toBe("pts");
  });

  it("formats compact point values and scores", () => {
    expect(formatPoints("1.00")).toBe("1.00 pt");
    expect(formatPoints("10.00")).toBe("10.00 pts");
    expect(formatScoreOutOf("0.50", "1.00")).toBe("0.50 / 1.00 pt");
    expect(formatScoreOutOf("8", null)).toBe("8");
  });

  it("formats dense matrix scores with insignificant zeros removed", () => {
    expect(formatCompactPointValue("5.00")).toBe("5");
    expect(formatCompactPointValue("5.20")).toBe("5.2");
    expect(formatCompactPointValue("5.25")).toBe("5.25");
    expect(formatCompactScoreOutOf("5.00", "10.00")).toBe("5/10");
    expect(formatCompactScoreOutOf("0.50", "10.00")).toBe("0.5/10");
    expect(formatCompactScoreOutOf("8.00", null)).toBe("8");
  });

  it("sums decimal strings exactly to two places", () => {
    expect(sumPoints(["0.10", "0.20"])).toBe("0.30");
    expect(sumPoints(["15.00", null])).toBe("15.00");
  });

  it("formats count nouns and attempts with singular/plural inflection", () => {
    expect(formatCount(1, "leaf question")).toBe("1 leaf question");
    expect(formatCount(2, "leaf question")).toBe("2 leaf questions");
    expect(formatAttempts(1)).toBe("1 attempt");
    expect(formatAttempts(3)).toBe("3 attempts");
  });
});
