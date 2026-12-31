/**
 * Per-user single-character keyboard-shortcut preference (WCAG 2.1.4
 * "Character Key Shortcuts", ADA-PLAN A11Y-06).
 *
 * CornMark's turn-off mechanism is a server-persisted user preference
 * (`keyboard_shortcuts_enabled` on `/api/v1/auth/me/`, default on).
 * When off, bare printable-character shortcuts — grading's `z`, `,`,
 * `.`, `?`, rubric digits `1`–`9`, annotation navigation `j`/`k` — are
 * inert everywhere; every action remains available through visible
 * controls, and modifier shortcuts (Ctrl/⌘+S, Ctrl/⌘+Enter) plus
 * non-printable keys (arrows, PageUp/PageDown, Escape) are unaffected
 * because they are outside WCAG 2.1.4 scope.
 *
 * Focus-scoped keys inside the PDF viewer/viewport (`+`/`-` and, where
 * question regions exist, `0` fire only while the viewer component itself
 * holds keyboard focus, or inside the modal viewer dialog whose focus is
 * trapped) satisfy the
 * focus-scoping compliance path independently and stay active.
 *
 * The preference is cached module-wide after the first `/auth/me/`
 * read; settings writes call `setCharacterShortcutsEnabled` so open
 * workspaces reflect the change without a reload. Unauthenticated or
 * failed probes default to enabled — the pref only ever *removes*
 * behavior, so a failed read never strands a user without a control.
 */

import { useSyncExternalStore } from "react";

import { getMe } from "../api/client";

interface ShortcutPreferenceState {
  /** Null until the first successful read; treated as enabled. */
  enabled: boolean | null;
  loading: boolean;
}

let state: ShortcutPreferenceState = { enabled: null, loading: false };
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  ensureLoaded();
  return () => listeners.delete(listener);
}

function ensureLoaded() {
  if (state.enabled !== null || state.loading) return;
  state = { ...state, loading: true };
  getMe()
    .then((user) => {
      state = { enabled: user.keyboard_shortcuts_enabled !== false, loading: false };
    })
    .catch(() => {
      // Probe failure (expired session, offline): keep the default-on
      // behavior rather than silently disabling documented shortcuts.
      state = { enabled: null, loading: false };
    })
    .finally(() => emit());
}

function snapshot(): boolean {
  return state.enabled !== false;
}

/**
 * Whether bare single-character shortcuts currently fire. Defaults to
 * true before the first `/auth/me/` read resolves.
 */
export function useCharacterShortcutsEnabled(): boolean {
  return useSyncExternalStore(subscribe, snapshot);
}

/** Update the cached preference after a successful settings write. */
export function setCharacterShortcutsEnabled(enabled: boolean): void {
  if (state.enabled === enabled) return;
  state = { enabled, loading: false };
  emit();
}

/** Test helper: forget the cached value so the next hook use refetches. */
export function resetCharacterShortcutPreferenceCache(): void {
  state = { enabled: null, loading: false };
}
