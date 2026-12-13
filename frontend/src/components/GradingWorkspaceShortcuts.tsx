import { useEffect, useRef } from "react";

import { isDialogTarget, isEditableTarget, isModifiedKeyEvent } from "../lib/keyboard";
import { useDialogFocus } from "../lib/useDialogFocus";

export interface GradingShortcutEntry {
  keys: string;
  description: string;
}

interface GradingWorkspaceShortcutHandlers {
  enabled?: boolean;
  onPrevious?: () => void;
  onNext?: () => void;
  onNextUngraded?: () => void;
  onPreviousContext?: () => void;
  onNextContext?: () => void;
  /** Return false when no editor/action is available so the browser default remains. */
  onSave?: () => boolean | void;
  /** Return false when no editor/action is available so the browser default remains. */
  onSaveAndNext?: () => boolean | void;
  onOpenHelp: () => void;
}

/** Shared navigation/save keyboard contract for grading workspaces. */
export function useGradingWorkspaceShortcuts({
  enabled = true,
  onPrevious,
  onNext,
  onNextUngraded,
  onPreviousContext,
  onNextContext,
  onSave,
  onSaveAndNext,
  onOpenHelp,
}: GradingWorkspaceShortcutHandlers) {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      const command = (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey;
      if (command && e.key.toLowerCase() === "s" && onSave) {
        if (onSave() !== false) e.preventDefault();
        return;
      }
      if (command && e.key === "Enter" && onSaveAndNext) {
        if (onSaveAndNext() !== false) e.preventDefault();
        return;
      }
      if (isEditableTarget(e.target) || isDialogTarget(e.target)) return;
      // "?" inherently requires Shift on US layouts, so handle it before
      // the modified-key guard; Ctrl/Meta/Alt still suppress it.
      if (e.key === "?") {
        if (!e.ctrlKey && !e.metaKey && !e.altKey) {
          e.preventDefault();
          onOpenHelp();
        }
        return;
      }
      if (isModifiedKeyEvent(e)) return;
      if (e.key === "ArrowLeft" && onPrevious) {
        e.preventDefault();
        onPrevious();
      } else if (e.key === "ArrowRight" && onNext) {
        e.preventDefault();
        onNext();
      } else if (e.key === "z" && onNextUngraded) {
        e.preventDefault();
        onNextUngraded();
      } else if (e.key === "," && onPreviousContext) {
        e.preventDefault();
        onPreviousContext();
      } else if (e.key === "." && onNextContext) {
        e.preventDefault();
        onNextContext();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, onPrevious, onNext, onNextUngraded, onPreviousContext, onNextContext, onSave, onSaveAndNext, onOpenHelp]);
}

export function GradingShortcutHelpButton({ onOpen }: { onOpen: () => void }) {
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label="Keyboard shortcuts"
      title="Keyboard shortcuts (?)"
      className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600"
    >
      ?
    </button>
  );
}

/** Modal shortcut reference with the same focus contract across workspaces. */
export function GradingShortcutHelpDialog({
  open,
  entries,
  onClose,
  saveShortcutsAvailable = false,
}: {
  open: boolean;
  entries: GradingShortcutEntry[];
  onClose: () => void;
  saveShortcutsAvailable?: boolean;
}) {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus(open, dialogRef, { onEscape: onClose });

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="grading-shortcut-help-title"
        className="w-full max-w-md rounded-lg bg-white p-5 shadow-lg"
      >
        <div className="flex items-start justify-between gap-4">
          <h2 id="grading-shortcut-help-title" className="text-base font-semibold text-slate-900">Keyboard shortcuts</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close keyboard shortcuts"
            className="rounded px-2 py-1 text-xl leading-none text-slate-600 hover:bg-slate-100 hover:text-slate-800 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            ×
          </button>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Shortcuts are disabled while typing in inputs, in dialogs, and on
          conflicting controls.
          {saveShortcutsAvailable
            ? " Save shortcuts remain available while editing."
            : ""}
        </p>
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          {entries.map((entry) => (
            <div key={`${entry.keys}:${entry.description}`} className="contents">
              <dt className="font-mono text-slate-700">{entry.keys}</dt>
              <dd className="text-slate-600">{entry.description}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}
