export type DisplayState = "draft" | "published" | "open" | "closed";

// Staff-facing state shared by the course tables (code projects, quizzes,
// PDF assignments): drafts stay "draft"; a published item is "published"
// until its open date, "open" inside the window, and "closed" once the due
// date passes. A published item with no open date is open immediately
// (matching learner submission rules).
export function deriveDisplayState(
  isPublished: boolean,
  openAt: string | null,
  dueAt: string | null,
  now: Date = new Date(),
): DisplayState {
  if (!isPublished) return "draft";
  const t = now.getTime();
  if (openAt && new Date(openAt).getTime() > t) return "published";
  if (dueAt && new Date(dueAt).getTime() < t) return "closed";
  return "open";
}

export function displayStateLabel(state: DisplayState): string {
  return state.charAt(0).toUpperCase() + state.slice(1);
}
