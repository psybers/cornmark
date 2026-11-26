import { describe, expect, it } from "vitest";

import { formatInTimeZone, parseInTimeZone } from "./timezone";

describe("formatInTimeZone", () => {
  it("renders the wall time in the given zone", () => {
    // 2026-11-26T07:24Z is 00:24 in America/Denver (MST, UTC-7).
    expect(formatInTimeZone("2026-11-26T07:24:00Z", "America/Denver")).toBe(
      "2026-11-26T00:24",
    );
  });

  it("falls back to browser-local formatting without a zone", () => {
    const d = new Date("2026-11-26T07:24:00Z");
    const pad = (n: number) => String(n).padStart(2, "0");
    const expected = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
    expect(formatInTimeZone("2026-11-26T07:24:00Z", null)).toBe(expected);
    expect(formatInTimeZone("2026-11-26T07:24:00Z")).toBe(expected);
  });

  it("returns empty string for invalid input", () => {
    expect(formatInTimeZone("not-a-date", "America/Denver")).toBe("");
  });
});

describe("parseInTimeZone", () => {
  it("parses wall time in the given zone to the correct instant", () => {
    // 00:24 in Denver (MST) is 07:24Z.
    expect(parseInTimeZone("2026-11-26T00:24", "America/Denver")).toBe(
      "2026-11-26T07:24:00.000Z",
    );
  });

  it("round-trips with formatInTimeZone", () => {
    const iso = "2026-03-08T06:30:00Z"; // near US DST start
    for (const tz of ["America/Denver", "America/Chicago", "UTC"]) {
      const wall = formatInTimeZone(iso, tz);
      expect(parseInTimeZone(wall, tz)).toBe(new Date(iso).toISOString());
    }
  });

  it("falls back to browser-local parsing without a zone", () => {
    const d = new Date("2026-11-26T00:24");
    expect(parseInTimeZone("2026-11-26T00:24", null)).toBe(d.toISOString());
  });

  it("returns null for empty or invalid input", () => {
    expect(parseInTimeZone("", "America/Denver")).toBeNull();
    expect(parseInTimeZone("garbage", "America/Denver")).toBeNull();
  });
});
