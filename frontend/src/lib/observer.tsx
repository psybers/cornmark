/** Observer routing/context helpers (ADR 0137).
 *
 * The selected enrollment is explicit in observer URLs and is mirrored in
 * this module only so low-level API/URL helpers can append the required
 * ``observed_enrollment`` query parameter. It is never server-side session
 * state; leaving observer routes clears it.
 */

import { createContext, useContext } from "react";

export type ObserverTarget = {
  enrollment_id: number;
  student_name: string;
};

export type ObserverContextValue = {
  courseId: string;
  enrollmentId: number;
  studentName: string;
  targets: ObserverTarget[];
  readOnly: true;
};

export const ObserverContext = createContext<ObserverContextValue | null>(null);

let activeObservation: { courseId: string; enrollmentId: number } | null = null;

export function setActiveObservation(courseId: string, enrollmentId: number): void {
  activeObservation = { courseId, enrollmentId };
}

export function clearActiveObservation(): void {
  activeObservation = null;
}

export function currentObservation(): { courseId: string; enrollmentId: number } | null {
  return activeObservation;
}

/** Append the observer target to an API path when observer mode is active. */
export function withObserverParam<T extends string>(path: T): string {
  if (!activeObservation || !path.startsWith("/api/v1/")) return path;
  // Course-scoped guard: never leak the target into another course's API
  // traffic, even if stale module state briefly outlives the observer route.
  if (!path.includes(`/courses/${activeObservation.courseId}/`)) return path;
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}observed_enrollment=${activeObservation.enrollmentId}`;
}

/** Coursework/detail link preserving the observer route namespace. */
export function learnerItemPath(courseId: string, kind: "code-projects" | "assignments" | "exams" | "quizzes", id: number): string {
  const observation = activeObservation;
  if (observation?.courseId === courseId) {
    return `/observer/courses/${courseId}/students/${observation.enrollmentId}/${kind}/${id}`;
  }
  return `/learner/courses/${courseId}/${kind}/${id}`;
}

/** Observer-aware coursework landing path for detail-page back links. */
export function learnerLandingPath(courseId: string): string {
  const observation = activeObservation;
  if (observation?.courseId === courseId) {
    return `/observer/courses/${courseId}/students/${observation.enrollmentId}`;
  }
  return `/?course=${encodeURIComponent(courseId)}`;
}

export function useObserverContext(): ObserverContextValue | null {
  return useContext(ObserverContext);
}
