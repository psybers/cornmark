import { learnerLandingPath } from "./observer";

export function learnerCourseworkPath(courseId: string): string {
  return learnerLandingPath(courseId);
}
