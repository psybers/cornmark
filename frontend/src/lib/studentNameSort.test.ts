import { describe, expect, it } from "vitest";

import {
  compareStudentNames,
  parseStudentNameSort,
  studentNameDisplayValue,
  studentNameOrderingValue,
  toggleStudentNameSortDirection,
  withStudentNameSortFormat,
} from "./studentNameSort";

describe("studentNameSort", () => {
  it("normalizes first-last and comma-written names for both ordering formats", () => {
    expect(studentNameOrderingValue("Charlie Alpha", "first_last")).toBe("Charlie Alpha");
    expect(studentNameOrderingValue("Charlie Alpha", "last_first")).toBe("Alpha, Charlie");
    expect(studentNameOrderingValue("Beta, Delta", "first_last")).toBe("Delta Beta");
    expect(studentNameOrderingValue("Beta, Delta", "last_first")).toBe("Beta, Delta");
    expect(studentNameOrderingValue("Mononym", "last_first")).toBe("Mononym");
  });

  it("orders all four mode combinations predictably", () => {
    const names = ["Zulu Alpha", "Alpha Zulu", "Beta, Delta", "Charlie Alpha"];
    const ordered = (sort: Parameters<typeof compareStudentNames>[2]) =>
      [...names].sort((a, b) => compareStudentNames(a, b, sort));

    expect(ordered("first_last_asc")).toEqual([
      "Alpha Zulu",
      "Charlie Alpha",
      "Beta, Delta",
      "Zulu Alpha",
    ]);
    expect(ordered("first_last_desc")).toEqual([
      "Zulu Alpha",
      "Beta, Delta",
      "Charlie Alpha",
      "Alpha Zulu",
    ]);
    expect(ordered("last_first_asc")).toEqual([
      "Charlie Alpha",
      "Zulu Alpha",
      "Beta, Delta",
      "Alpha Zulu",
    ]);
    expect(ordered("last_first_desc")).toEqual([
      "Alpha Zulu",
      "Beta, Delta",
      "Zulu Alpha",
      "Charlie Alpha",
    ]);
  });

  it("formats table display names using explicit person-label context", () => {
    expect(studentNameDisplayValue("Charlie Alpha", "first_last", true)).toBe("Charlie Alpha");
    expect(studentNameDisplayValue("Charlie Alpha", "last_first", true)).toBe("Alpha, Charlie");
    expect(studentNameDisplayValue("TEST USER", "last_first", true)).toBe("USER, TEST");
    expect(studentNameDisplayValue("Beta, Delta", "last_first", true)).toBe("Beta, Delta");
    expect(studentNameDisplayValue("Mononym", "last_first", true)).toBe("Mononym");
    expect(studentNameDisplayValue("Group 12", "last_first", false)).toBe("Group 12");
    expect(studentNameDisplayValue("Learner #42", "last_first", false)).toBe("Learner #42");
    expect(studentNameDisplayValue("AB12 CD34", "last_first", false)).toBe("AB12 CD34");
  });

  it("parses legacy directions, toggles direction, and preserves direction across formats", () => {
    expect(parseStudentNameSort("name_desc")).toBe("first_last_desc");
    expect(parseStudentNameSort("bogus")).toBe("first_last_asc");
    expect(toggleStudentNameSortDirection("last_first_asc")).toBe("last_first_desc");
    expect(withStudentNameSortFormat("first_last_desc", "last_first")).toBe("last_first_desc");
  });
});
