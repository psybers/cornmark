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

/**
 * Centralized conflict check for bare-key application shortcuts
 * (WCAG 2.1.4, ADA-PLAN A11Y-06): a shortcut must never fire while the
 * event target is a control that uses printable keys for its own
 * behavior — text inputs, textareas, select typeahead, contenteditable —
 * or while focus is inside a dialog that owns the keyboard. Every
 * window/document-level shortcut handler applies this guard before
 * acting on a key.
 *
 * Focus-scoped keys are a separate contract: component-level handlers
 * (e.g. the PDF viewer viewport's pan/zoom keys) fire only while their
 * own element holds focus, so they do not need this guard.
 */
export function isShortcutOwnedByTarget(target: EventTarget | null): boolean {
  return isEditableTarget(target) || isDialogTarget(target);
}
