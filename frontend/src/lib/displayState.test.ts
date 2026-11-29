import { describe, expect, it } from "vitest";

import { deriveDisplayState, displayStateLabel } from "./displayState";

const NOW = new Date("2026-06-15T12:00:00Z");
const PAST = "2026-06-01T00:00:00Z";
const FUTURE = "2026-07-01T00:00:00Z";

describe("deriveDisplayState", () => {
  it("returns draft when not published regardless of dates", () => {
    expect(deriveDisplayState(false, null, null, NOW)).toBe("draft");
    expect(deriveDisplayState(false, PAST, FUTURE, NOW)).toBe("draft");
  });

  it("returns published while the open date is in the future", () => {
    expect(deriveDisplayState(true, FUTURE, null, NOW)).toBe("published");
  });

  it("returns open inside the window", () => {
    expect(deriveDisplayState(true, PAST, FUTURE, NOW)).toBe("open");
    expect(deriveDisplayState(true, null, FUTURE, NOW)).toBe("open");
    expect(deriveDisplayState(true, null, null, NOW)).toBe("open");
  });

  it("returns closed once the due date has passed", () => {
    expect(deriveDisplayState(true, PAST, PAST, NOW)).toBe("closed");
    expect(deriveDisplayState(true, null, PAST, NOW)).toBe("closed");
  });
});

describe("displayStateLabel", () => {
  it("capitalizes the state", () => {
    expect(displayStateLabel("open")).toBe("Open");
    expect(displayStateLabel("closed")).toBe("Closed");
  });
});
