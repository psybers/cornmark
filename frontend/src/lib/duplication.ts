export type DuplicationCourseRow = {
  id: string;
  name: string;
  role: string | null;
  has_lms?: boolean;
  lms_provider?: string | null;
};

type CourseLike = {
  id: string | number;
  name: string;
  role?: string | null;
  has_lms?: boolean;
  lms_provider?: string | null;
};

/** Rows for duplication pickers: sources are instructor-only, while targets
 * are any course where the requester is staff. */
export function splitDuplicationCourses(courses: CourseLike[]): {
  sourceCourses: DuplicationCourseRow[];
  targetCourses: DuplicationCourseRow[];
} {
  const rows = courses.map((c) => ({
    id: String(c.id),
    name: c.name,
    role: c.role ?? null,
    has_lms: c.has_lms,
    lms_provider: c.lms_provider,
  }));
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

/** Whether a duplication target allows inline CornMark-native assignment
 * creation. This mirrors the creation forms and the instructor-only backend
 * endpoint: LTI-linked courses and fully disconnected courses only. */
export function canCreateLocalAssignmentInCourse(course: DuplicationCourseRow | undefined): boolean {
  return (
    course?.role === "instructor" &&
    (course.lms_provider === "lti" || course.has_lms === false)
  );
}

/** Course rows in older tests/usages may predate the linkage fields; preserve
 * the historical LMS-linked default unless the API explicitly says false. */
export function duplicationCourseHasLms(course: DuplicationCourseRow | undefined): boolean {
  return course?.has_lms !== false;
}
