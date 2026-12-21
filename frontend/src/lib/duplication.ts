export type DuplicationCourseRow = {
  id: string;
  name: string;
  role: string | null;
};

type CourseLike = {
  id: string | number;
  name: string;
  role?: string | null;
};

/** Rows for duplication pickers: sources are instructor-only, while targets
 * are any course where the requester is staff. */
export function splitDuplicationCourses(courses: CourseLike[]): {
  sourceCourses: DuplicationCourseRow[];
  targetCourses: DuplicationCourseRow[];
} {
  const rows = courses.map((c) => ({ id: String(c.id), name: c.name, role: c.role ?? null }));
  return {
    sourceCourses: rows.filter((c) => c.role === "instructor"),
    targetCourses: rows.filter((c) => c.role === "instructor" || c.role === "ta"),
  };
}

/** Prefer the current course when it is a lawful source; otherwise use the
 * first instructor course so a TA-in-this-course/instructor-elsewhere user
 * lands on a valid source immediately. */
export function preferredSourceCourseId(
  sourceCourses: DuplicationCourseRow[],
  currentCourseId: string,
): string {
  if (sourceCourses.some((c) => c.id === currentCourseId)) return currentCourseId;
  return sourceCourses[0]?.id ?? "";
}
