import { useId, useState } from "react";

import type { SelectionItem } from "../api/client";
import { ApiError } from "../api/client";
import { formatPoints } from "../lib/points";
import { StatusText } from "./StatusText";

function samePages(a: number[], b: number[]): boolean {
  if (a.length !== b.length) return false;
  const sa = [...a].sort((x, y) => x - y);
  const sb = [...b].sort((x, y) => x - y);
  return sa.every((v, i) => v === sb[i]);
}

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

function fieldErrorText(e: unknown): string[] {
  if (e instanceof ApiError && e.fieldErrors) {
    const msgs = Object.values(e.fieldErrors).flat();
    if (msgs.length > 0) return msgs;
  }
  return [];
}

interface QuestionPickerProps {
  item: SelectionItem;
  pageCount: number;
  editable: boolean;
  onSave: (questionId: number, pages: number[]) => Promise<SelectionItem[]>;
}

function QuestionPicker({ item, pageCount, editable, onSave }: QuestionPickerProps) {
  const [pages, setPages] = useState<number[]>(item.pages);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pageErrors, setPageErrors] = useState<string[]>([]);
  const groupId = useId();
  const pagesErrorId = `${groupId}-pages-error`;
  const [savedFlash, setSavedFlash] = useState(false);
  const [prevSavedPages, setPrevSavedPages] = useState(item.pages);

  // Resync the draft only when the persisted pages actually changed
  // (adjust-state-during-render; preserves in-progress edits otherwise).
  if (!samePages(prevSavedPages, item.pages)) {
    setPrevSavedPages(item.pages);
    setPages(item.pages);
    setError(null);
  }

  const dirty = !samePages(pages, item.pages);
  const wholeDocument = pages.length === 0;

  function togglePage(page: number) {
    setPages((prev) =>
      prev.includes(page) ? prev.filter((p) => p !== page) : [...prev, page].sort((a, b) => a - b),
    );
    setSavedFlash(false);
  }

  async function save() {
    setSaving(true);
    setError(null);
    try {
      await onSave(item.question_id, pages);
      setSavedFlash(true);
    } catch (e) {
      const fieldMsgs = fieldErrorText(e);
      setPageErrors(fieldMsgs);
      setError(fieldMsgs.length > 0 ? null : errorDetail(e, "Could not save page selection."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <fieldset
      disabled={!editable || saving}
      className="rounded-md border border-slate-200 p-3"
    >
      <legend className="px-1 text-sm font-medium text-slate-800">
        {item.title}
        {item.points !== null ? (
          <span className="ml-2 text-xs font-normal text-slate-600">{formatPoints(item.points)}</span>
        ) : null}
      </legend>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <label className="flex items-center gap-1.5 text-sm">
          <input
            type="checkbox"
            checked={wholeDocument}
            onChange={() => {
              setPages([]);
              setSavedFlash(false);
            }}
          />
          Whole document
        </label>
        <div
          role="group"
          aria-label={`Pages for ${item.title}`}
          aria-invalid={pageErrors.length > 0 || undefined}
          aria-describedby={pageErrors.length > 0 ? pagesErrorId : undefined}
          className="flex flex-wrap gap-x-3 gap-y-1"
        >
          {Array.from({ length: pageCount }, (_, i) => i + 1).map((page) => (
            <label key={page} className="flex items-center gap-1 text-sm">
              <input
                type="checkbox"
                checked={pages.includes(page)}
                onChange={() => togglePage(page)}
              />
              p{page}
            </label>
          ))}
        </div>
      </div>
      {editable ? (
        <div className="mt-2 flex items-center gap-2">
          <button
            type="button"
            onClick={() => void save()}
            disabled={!dirty || saving}
            className="rounded bg-sky-700 px-3 py-1 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            {saving ? "Saving…" : "Save selection"}
          </button>
          {dirty ? (
            <span className="text-xs text-amber-700">
              Not saved — use Save selection.
            </span>
          ) : savedFlash ? (
            <span className="text-xs text-emerald-700">Saved.</span>
          ) : null}
          {error ? (
            <span role="alert" className="text-xs text-red-700">
              {error}
            </span>
          ) : null}
          {pageErrors.length > 0 ? (
            <span id={pagesErrorId} role="alert" className="text-xs text-red-700">
              {pageErrors.join(" ")}
            </span>
          ) : null}
        </div>
      ) : null}
    </fieldset>
  );
}

export interface PageSelectionsEditorProps {
  items: SelectionItem[];
  /** Page count of the attempt's PDF (for the per-page checkboxes). */
  pageCount: number;
  editable: boolean;
  /** Persists one question's pages; resolves to the updated item list. */
  onSave: (questionId: number, pages: number[]) => Promise<SelectionItem[]>;
}

/** Per-leaf-question page pickers (P22-02, ADR 0074). Keyboard-operable:
 * every control is a native checkbox/button, and all pages stay listed
 * regardless of the current selection. An empty page list means the
 * whole document answers the question. */
export function PageSelectionsEditor({
  items,
  pageCount,
  editable,
  onSave,
}: PageSelectionsEditorProps) {
  const [saved, setSaved] = useState<SelectionItem[]>(items);
  const [prevItems, setPrevItems] = useState(items);
  if (prevItems !== items) {
    setPrevItems(items);
    setSaved(items);
  }

  async function handleSave(questionId: number, pages: number[]): Promise<SelectionItem[]> {
    const next = await onSave(questionId, pages);
    setSaved(next);
    return next;
  }

  if (items.length === 0) {
    return (
      <p className="text-sm text-slate-600">
        This assignment has no graded outline questions yet.
      </p>
    );
  }
  if (pageCount < 1) {
    return (
      <StatusText className="text-sm text-slate-600">
        Page selections become available once the PDF finishes processing.
      </StatusText>
    );
  }

  return (
    <div className="space-y-2">
      {saved.map((item) => (
        <QuestionPicker
          key={item.question_id}
          item={item}
          pageCount={pageCount}
          editable={editable}
          onSave={handleSave}
        />
      ))}
    </div>
  );
}
