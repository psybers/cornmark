/**
 * Shared guards for grading-workspace keyboard shortcuts (P07-04).
 * Application shortcuts must never fire while the user is typing,
 * editing, or interacting with a control that owns the key — and never
 * while a modal dialog is open.
 */

export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target.closest(
      "input, textarea, select, [contenteditable='true'], [contenteditable='']",
    ) !== null
  );
}

/** Whether the event originated inside a dialog that owns keyboard focus. */
export function isDialogTarget(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    target.closest('[role="dialog"], [aria-modal="true"]') !== null
  );
}

export function isModifiedKeyEvent(e: KeyboardEvent): boolean {
  return e.metaKey || e.ctrlKey || e.altKey || e.shiftKey;
}
