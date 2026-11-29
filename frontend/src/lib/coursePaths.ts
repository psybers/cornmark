export function learnerCourseworkPath(courseId: string): string {
  return courseId ? `/?course=${encodeURIComponent(courseId)}` : "/";
}
