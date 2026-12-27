import { useLocation } from "react-router";

/** Browser-route owner for the grading pipeline shared by exams and PDF assignments. */
export type SharedGradingRouteKind = "exam" | "assignment";

export function sharedGradingBase(
  courseId: string,
  assignmentId: string | number,
  kind: SharedGradingRouteKind,
): string {
  const section = kind === "exam" ? "exams" : "assignments";
  return `/courses/${courseId}/${section}/${assignmentId}`;
}

export function sharedGradingPath(
  courseId: string,
  assignmentId: string | number,
  kind: SharedGradingRouteKind,
  suffix: string,
): string {
  return `${sharedGradingBase(courseId, assignmentId, kind)}/${suffix}`;
}

/** Current shared-pipeline owner, after the strict route validators have run. */
export function useSharedGradingRouteKind(): SharedGradingRouteKind {
  const { pathname } = useLocation();
  return pathname.split("/").includes("exams") ? "exam" : "assignment";
}
