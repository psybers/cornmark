import { useLayoutEffect } from "react";

import { isModifiedKeyEvent, isShortcutOwnedByTarget } from "../lib/keyboard";
import { useCharacterShortcutsEnabled } from "../lib/shortcutPreferences";
import { Button } from "./Button";
import { ModalDialog } from "./ModalDialog";

export interface GradingShortcutEntry {
  keys: string;
  description: string;
  /**
   * True for bare printable-character keys (z, comma, period, ?, digits)
   * in WCAG 2.1.4 scope — these are governed by the user's
   * keyboard-shortcut preference. Arrow/PageUp/PageDown and
   * modifier-required shortcuts are out of scope and always active.
   */
  characterKey?: boolean;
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
  // WCAG 2.1.4 turn-off: when the user disables single-character
  // shortcuts in Settings, z/,/./? go inert. Modifier save shortcuts and
  // arrow-key navigation are outside 2.1.4 scope and keep working.
  const characterShortcutsEnabled = useCharacterShortcutsEnabled();
  useLayoutEffect(() => {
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
      if (isShortcutOwnedByTarget(e.target)) return;
      // "?" inherently requires Shift on US layouts, so handle it before
      // the modified-key guard; Ctrl/Meta/Alt still suppress it.
      if (e.key === "?") {
        if (characterShortcutsEnabled && !e.ctrlKey && !e.metaKey && !e.altKey) {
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
      } else if (characterShortcutsEnabled && e.key === "z" && onNextUngraded) {
        e.preventDefault();
        onNextUngraded();
      } else if (characterShortcutsEnabled && e.key === "," && onPreviousContext) {
        e.preventDefault();
        onPreviousContext();
      } else if (characterShortcutsEnabled && e.key === "." && onNextContext) {
        e.preventDefault();
        onNextContext();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, characterShortcutsEnabled, onPrevious, onNext, onNextUngraded, onPreviousContext, onNextContext, onSave, onSaveAndNext, onOpenHelp]);
}

export function GradingShortcutHelpButton({ onOpen }: { onOpen: () => void }) {
  // The "?" hint only applies while character shortcuts are active —
  // don't advertise a dead key when the user turned them off.
  const characterShortcutsEnabled = useCharacterShortcutsEnabled();
  const hint = characterShortcutsEnabled ? " (?)" : "";
  return (
    <Button
      variant="secondary"
      size="sm"
      onClick={onOpen}
      title={`Keyboard shortcuts${hint}`}
    >
      Shortcuts{hint}
    </Button>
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
  const characterShortcutsEnabled = useCharacterShortcutsEnabled();
  if (!open) return null;

  return (
    <ModalDialog
      ariaLabelledBy="grading-shortcut-help-title"
      className="w-full max-w-md p-5 shadow-lg"
      onClose={onClose}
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
      {!characterShortcutsEnabled ? (
        <p className="mt-2 rounded border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-700">
          Single-character shortcuts are turned off in your Settings, so the
          marked keys below are inactive. Arrow keys, PageUp/PageDown, and
          modifier shortcuts still work, and every action remains available
          through the visible controls on this page.
        </p>
      ) : null}
      <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
        {entries.map((entry) => {
          const inactive = entry.characterKey === true && !characterShortcutsEnabled;
          return (
            <div key={`${entry.keys}:${entry.description}`} className="contents">
              <dt className="font-mono text-slate-700">{entry.keys}</dt>
              <dd className="text-slate-600">
                {entry.description}
                {inactive ? (
                  <span className="font-medium text-slate-700"> (turned off in Settings)</span>
                ) : null}
              </dd>
            </div>
          );
        })}
      </dl>
    </ModalDialog>
  );
}
