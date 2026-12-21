import { describe, expect, it } from "vitest";

import { preferredSourceCourseId, splitDuplicationCourses } from "./duplication";

const rows = [
  { id: "1", name: "TA course", role: "ta" },
  { id: "2", name: "Instructor course", role: "instructor" },
  { id: "3", name: "Learner or unknown row", role: null },
];

describe("duplication course scoping", () => {
  it("uses instructor courses as sources and staff courses as targets", () => {
    const { sourceCourses, targetCourses } = splitDuplicationCourses(rows);
    expect(sourceCourses.map((c) => c.id)).toEqual(["2"]);
    expect(targetCourses.map((c) => c.id)).toEqual(["1", "2"]);
  });

  it("defaults away from a TA-only current course to an instructor course", () => {
    const { sourceCourses } = splitDuplicationCourses(rows);
    expect(preferredSourceCourseId(sourceCourses, "1")).toBe("2");
    expect(preferredSourceCourseId(sourceCourses, "2")).toBe("2");
    expect(preferredSourceCourseId([], "1")).toBe("");
  });
});
