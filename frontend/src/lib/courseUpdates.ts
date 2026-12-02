// Tiny pub/sub so persistent chrome (CourseNav) learns about course renames
// without refetching on every navigation. CourseSettingsPage publishes after
// a successful save/reset; CourseNav subscribes for its current course.

type Listener = (courseId: string, name: string) => void;

const listeners = new Set<Listener>();

export function notifyCourseRenamed(courseId: string, name: string): void {
  for (const listener of listeners) listener(courseId, name);
}

export function onCourseRenamed(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
