import { describe, expect, it } from "vitest";

import {
  formatDateTimeInTimeZone,
  formatElapsedTime,
  formatInTimeZone,
  formatLocalDateTime,
  formatLocalTime,
  parseInTimeZone,
} from "./timezone";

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


describe("formatDateTimeInTimeZone", () => {
  it("renders display timestamps in the course zone", () => {
    // 2026-11-26T07:24Z is 00:24 in America/Denver (MST, UTC-7).
    expect(formatDateTimeInTimeZone("2026-11-26T07:24:00Z", "America/Denver")).toBe(
      "Nov 26, 2026, 12:24 AM",
    );
  });

  it("returns empty string for invalid input", () => {
    expect(formatDateTimeInTimeZone("not-a-date", "America/Denver")).toBe("");
  });
});

describe("operational local-time labels", () => {
  it("labels browser-local operational timestamps as local", () => {
    const iso = "2026-11-26T07:24:00Z";
    expect(formatLocalDateTime(iso)).toBe(`${new Date(iso).toLocaleString()} local`);
    expect(formatLocalTime(iso)).toBe(`${new Date(iso).toLocaleTimeString()} local`);
  });

  it("returns empty string for invalid input", () => {
    expect(formatLocalDateTime("not-a-date")).toBe("");
    expect(formatLocalTime("not-a-date")).toBe("");
  });
});

describe("formatElapsedTime", () => {
  it("formats short, mixed-unit, and long elapsed times", () => {
    expect(formatElapsedTime("2026-01-01T00:00:00Z", "2026-01-01T00:00:45Z")).toBe(
      "45 seconds",
    );
    expect(formatElapsedTime("2026-01-01T00:00:00Z", "2026-01-01T00:01:05Z")).toBe(
      "1 minute 5 seconds",
    );
    expect(formatElapsedTime("2026-01-01T00:00:00Z", "2026-01-01T01:01:05Z")).toBe(
      "1 hour 1 minute 5 seconds",
    );
    expect(formatElapsedTime("2026-01-01T00:00:00Z", "2026-01-01T02:03:00Z")).toBe(
      "2 hours 3 minutes",
    );
    expect(formatElapsedTime("2026-01-01T00:00:00Z", "2026-01-03T04:00:00Z")).toBe(
      "2 days 4 hours",
    );
  });

  it("handles zero, invalid, and reversed inputs", () => {
    expect(formatElapsedTime("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z")).toBe(
      "0 seconds",
    );
    expect(formatElapsedTime("bad", "2026-01-01T00:00:00Z")).toBe("");
    expect(formatElapsedTime("2026-01-01T00:01:00Z", "2026-01-01T00:00:00Z")).toBe("");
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
