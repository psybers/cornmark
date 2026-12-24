import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { getMe, updateMe } from "../api/client";
import { setCharacterShortcutsEnabled } from "../lib/shortcutPreferences";
import { FormError, useFormErrors } from "./formErrors";
import { LoadingState } from "./states";
import { Button } from "./Button";

/**
 * Keyboard-shortcut preference shared by the staff and learner settings
 * pages (WCAG 2.1.4 "Character Key Shortcuts" turn-off mechanism,
 * ADA-PLAN A11Y-06). One server-persisted toggle governs every bare
 * printable-character shortcut (grading z/comma/period/?, rubric digits
 * 1–9, annotation j/k). Modifier shortcuts and non-printable keys are
 * out of 2.1.4 scope and unaffected; focus-scoped PDF zoom keys comply
 * through the focus-scoping path. The copy says exactly what stays
 * active so the effective behavior is documented where it is changed.
 */
export function KeyboardShortcutsSection() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [checked, setChecked] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const { formError, clearErrors, applyApiError } = useFormErrors(
    "Could not save the keyboard shortcut preference.",
  );

  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((user) => {
        if (!cancelled) setEnabled(user.keyboard_shortcuts_enabled !== false);
      })
      .catch(() => {
        // Probe failure leaves the section hidden rather than rendering a
        // checkbox against unknown state; the save path reports errors.
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (enabled === null) return;
    setSaving(true);
    clearErrors();
    setSaved(false);
    try {
      const updated = await updateMe({ keyboard_shortcuts_enabled: enabled });
      const effective = updated.keyboard_shortcuts_enabled !== false;
      setEnabled(effective);
      // Reflect the change in every open workspace immediately — the
      // cached preference is what the shortcut handlers read.
      setCharacterShortcutsEnabled(effective);
      setSaved(true);
    } catch (err) {
      applyApiError(err, {}, "Could not save the keyboard shortcut preference.");
    } finally {
      setSaving(false);
    }
  }

  if (!checked) {
    return <LoadingState label="Loading keyboard shortcut settings…" />;
  }
  if (enabled === null) {
    return null;
  }

  return (
    <section aria-labelledby="keyboard-shortcuts-heading" className="space-y-4">
      <h2 id="keyboard-shortcuts-heading" className="text-2xl font-bold">
        Keyboard shortcuts
      </h2>
      <p className="max-w-2xl text-slate-600">
        Single-character shortcuts — such as <kbd className="font-mono">z</kbd>,{" "}
        <kbd className="font-mono">,</kbd>, <kbd className="font-mono">.</kbd>, the rubric
        digits <kbd className="font-mono">1</kbd>–<kbd className="font-mono">9</kbd>, and{" "}
        <kbd className="font-mono">j</kbd>/<kbd className="font-mono">k</kbd> annotation
        navigation — can fire while you navigate ordinary controls with a keyboard or
        use voice input. Turn them off to prevent accidental activation. Every action
        remains available through visible on-page controls, and arrow keys,
        PageUp/PageDown, Escape, and modifier shortcuts such as Ctrl/⌘+S always keep
        working. Shortcuts that only act while the PDF viewer is focused are unaffected.
      </p>
      <form
        className="max-w-2xl space-y-4"
        onSubmit={(event) => void handleSubmit(event)}
      >
        <label className="flex items-start gap-2 text-sm">
          <input
            id="keyboard-shortcuts-enabled"
            type="checkbox"
            className="mt-1"
            checked={enabled}
            onChange={(e) => {
              setEnabled(e.target.checked);
              setSaved(false);
              clearErrors();
            }}
          />
          <span>
            <span className="font-medium">Enable single-character keyboard shortcuts</span>
            <span className="block text-slate-600">
              When off, keys like <kbd className="font-mono">z</kbd> or the rubric digits
              no longer trigger grading and navigation actions.
            </span>
          </span>
        </label>
        <div className="flex items-center gap-3">
          <Button variant="primary" size="lg" type="submit" disabled={saving}>
            {saving ? "Saving…" : "Save preference"}
          </Button>
          {saved ? (
            <p role="status" className="text-sm font-medium text-emerald-700">
              Preference saved.
            </p>
          ) : null}
        </div>
        <FormError message={formError} className="text-sm font-medium text-red-700" />
      </form>
    </section>
  );
}
