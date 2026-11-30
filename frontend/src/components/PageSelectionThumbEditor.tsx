/**
 * Thumbnail-grid page-selection editor for PDF assignments (P22-02).
 *
 * Shows every page of the attempt's PDF as a small react-pdf render.
 * The instructor picks which leaf question they are marking, then
 * clicks page thumbnails to toggle membership. Each thumbnail carries
 * a chip per question whose selection includes that page. A "Whole
 * document" toggle per question maps to the backend's empty page
 * list; clicking a thumb while it is on selects every other page
 * (i.e. excludes the clicked one), and selecting every page collapses
 * back to whole document.
 *
 * One Save button persists every changed question through the caller's
 * ``onSaveAll`` (which may fan out to the per-question API).
 */

import { useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

import type { SelectionItem } from "../api/client";
import { ApiError } from "../api/client";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

const THUMB_WIDTH = 144;

// Chip colors cycle per question so multiple chips on one page stay
// distinguishable; the question number is always the text.
const CHIP_COLORS = [
  "bg-sky-600",
  "bg-emerald-600",
  "bg-amber-600",
  "bg-rose-600",
  "bg-violet-600",
  "bg-cyan-700",
  "bg-orange-600",
  "bg-teal-600",
];

export interface PageSelectionChange {
  question_id: number;
  pages: number[];
}

interface PageSelectionThumbEditorProps {
  items: SelectionItem[];
  /** Page count of the attempt's PDF (for the thumbnail grid). */
  pageCount: number;
  editable: boolean;
  /** Authenticated URL of the attempt's PDF for thumbnails. */
  pdfUrl: string;
  /** Persists all changed questions at once; resolves to the updated items. */
  onSaveAll: (changes: PageSelectionChange[]) => Promise<SelectionItem[]>;
}

interface QuestionDraft {
  /** Whole document (empty page list) vs an explicit page subset. */
  whole: boolean;
  /** Sorted 1-based pages; only meaningful while ``whole`` is false. */
  pages: number[];
}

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

/** An explicit list covering every page is stored/displayed as whole
 * document (``[]``) — the two are semantically identical. */
function coversAllPages(pages: number[], pageCount: number): boolean {
  return pageCount > 0 && pages.length === pageCount;
}

function normalizePages(pages: number[], pageCount: number): number[] {
  if (pages.length === 0 || coversAllPages(pages, pageCount)) return [];
  return [...new Set(pages)].sort((a, b) => a - b);
}

function draftFromItem(item: SelectionItem, pageCount: number): QuestionDraft {
  const pages = normalizePages(item.pages, pageCount);
  return pages.length === 0
    ? { whole: true, pages: [] }
    : { whole: false, pages };
}

function buildDrafts(
  items: SelectionItem[],
  pageCount: number,
): Record<number, QuestionDraft> {
  const drafts: Record<number, QuestionDraft> = {};
  for (const item of items) {
    drafts[item.question_id] = draftFromItem(item, pageCount);
  }
  return drafts;
}

function allPages(pageCount: number): number[] {
  return Array.from({ length: pageCount }, (_, i) => i + 1);
}

export function PageSelectionThumbEditor({
  items,
  pageCount,
  editable,
  pdfUrl,
  onSaveAll,
}: PageSelectionThumbEditorProps) {
  const [drafts, setDrafts] = useState<Record<number, QuestionDraft>>(() =>
    buildDrafts(items, pageCount),
  );
  const [prevItems, setPrevItems] = useState(items);
  const [activeId, setActiveId] = useState<number | null>(
    items[0]?.question_id ?? null,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedFlash, setSavedFlash] = useState(false);

  // Resync drafts only when the persisted items actually change
  // (adjust-state-during-render; preserves in-progress edits otherwise).
  if (prevItems !== items) {
    setPrevItems(items);
    setDrafts(buildDrafts(items, pageCount));
    setActiveId((cur) =>
      items.some((i) => i.question_id === cur)
        ? cur
        : (items[0]?.question_id ?? null),
    );
    setError(null);
  }
  const activeItem =
    items.find((i) => i.question_id === activeId) ?? items[0] ?? null;
  const activeDraft = activeItem ? drafts[activeItem.question_id] : undefined;

  function togglePage(questionId: number, page: number) {
    setDrafts((prev) => {
      const draft = prev[questionId];
      if (!draft) return prev;
      let next: QuestionDraft;
      if (draft.whole) {
        // Whole document covers every page, so the first click excludes
        // just that page and switches to an explicit subset. A one-page
        // document cannot exclude its only page — it stays whole.
        const pages = allPages(pageCount).filter((p) => p !== page);
        next =
          pages.length === 0 ? { whole: true, pages: [] } : { whole: false, pages };
      } else if (draft.pages.length === 0) {
        next = { whole: false, pages: [page] };
      } else if (draft.pages.includes(page)) {
        const pages = draft.pages.filter((p) => p !== page);
        next =
          pages.length === 0
            ? { whole: true, pages: [] }
            : { whole: false, pages };
      } else {
        const pages = [...draft.pages, page].sort((a, b) => a - b);
        next =
          pages.length === pageCount
            ? { whole: true, pages: [] }
            : { whole: false, pages };
      }
      return { ...prev, [questionId]: next };
    });
    setSavedFlash(false);
  }

  function setWholeDocument(questionId: number, whole: boolean) {
    setDrafts((prev) => {
      const draft = prev[questionId];
      if (!draft) return prev;
      // Unchecking enters a "picking" state: still an empty page list
      // (whole document on save) until the first thumb click.
      return { ...prev, [questionId]: { whole, pages: [] } };
    });
    setSavedFlash(false);
  }

  function discard() {
    setDrafts(buildDrafts(items, pageCount));
    setError(null);
    setSavedFlash(false);
  }

  const changes: PageSelectionChange[] = items
    .map((item) => {
      const draft = drafts[item.question_id];
      if (!draft) return null;
      const pages = draft.whole ? [] : draft.pages;
      return samePages(pages, normalizePages(item.pages, pageCount))
        ? null
        : { question_id: item.question_id, pages };
    })
    .filter((c): c is PageSelectionChange => c !== null);
  const dirty = changes.length > 0;

  async function save() {
    if (changes.length === 0) return;
    setSaving(true);
    setError(null);
    try {
      await onSaveAll(changes);
      setSavedFlash(true);
    } catch (e) {
      setError(errorDetail(e, "Could not save page selections."));
    } finally {
      setSaving(false);
    }
  }

  if (items.length === 0) {
    return (
      <p className="text-sm text-slate-500">
        This assignment has no graded outline questions yet.
      </p>
    );
  }
  if (pageCount < 1) {
    return (
      <p className="text-sm text-slate-500">
        Page selections become available once the PDF finishes processing.
      </p>
    );
  }

  const pages = allPages(pageCount);
  const activeWhole = activeDraft?.whole ?? true;

  return (
    <div className="space-y-3">
      <div
        role="group"
        aria-label="Question to mark pages for"
        className="flex flex-wrap gap-1.5"
      >
        {items.map((item, index) => {
          const draft = drafts[item.question_id];
          const selected = activeItem?.question_id === item.question_id;
          const summary =
            draft === undefined || draft.whole
              ? "Whole document"
              : draft.pages.length === 0
                ? "No pages picked yet"
                : draft.pages.map((p) => `p${p}`).join(", ");
          return (
            <button
              key={item.question_id}
              type="button"
              aria-pressed={selected}
              onClick={() => setActiveId(item.question_id)}
              className={`rounded-md border px-2.5 py-1.5 text-left text-sm ${
                selected
                  ? "border-sky-600 bg-sky-50 text-sky-900"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              <span className="font-medium">Q{index + 1}</span>{" "}
              <span className="text-slate-600">{item.title}</span>
              {item.points !== null ? (
                <span className="ml-1 text-xs text-slate-400">{item.points} pts</span>
              ) : null}
              <span className="block text-xs text-slate-500">{summary}</span>
            </button>
          );
        })}
      </div>

      {activeItem && activeDraft ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <label className="flex items-center gap-1.5 text-sm text-slate-800">
            <input
              type="checkbox"
              checked={activeDraft.whole}
              disabled={!editable || saving}
              onChange={(e) =>
                setWholeDocument(activeItem.question_id, e.target.checked)
              }
            />
            Whole document
          </label>
          <p className="text-xs text-slate-500">
            {activeWhole
              ? "Every page is shown to graders — click a page to exclude it."
              : activeDraft.pages.length === 0
                ? "Select the pages that answer this question."
                : "Click pages to add or remove them for this question."}
          </p>
          {editable ? (
            <div className="ml-auto flex items-center gap-2">
              <button
                type="button"
                onClick={() => void save()}
                disabled={!dirty || saving}
                className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
              >
                {saving ? "Saving…" : "Save selections"}
              </button>
              {dirty ? (
                <button
                  type="button"
                  onClick={discard}
                  disabled={saving}
                  className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  Discard changes
                </button>
              ) : null}
              {savedFlash && !dirty ? (
                <span className="text-sm text-emerald-700">Saved.</span>
              ) : null}
              {error ? (
                <span role="alert" className="text-sm text-red-700">
                  {error}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      <Document
        key={pdfUrl}
        file={pdfUrl}
        // suspense=false keeps pdf.js load failures inside the
        // component (error prop) instead of the route error boundary.
        suspense={false}
        loading={
          <div className="flex h-48 w-full items-center justify-center rounded-md bg-slate-50 text-sm text-slate-500">
            Loading PDF pages…
          </div>
        }
        error={
          <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
            The PDF could not be loaded, so page thumbnails are
            unavailable. You can still use the file link above.
          </p>
        }
      >
        <div className="flex flex-wrap gap-3">
          {pages.map((page) => {
            const includedForActive = activeWhole
              ? true
              : (activeDraft?.pages.includes(page) ?? false);
            const chips = items
              .map((item, index) => ({ item, index, draft: drafts[item.question_id] }))
              .filter(
                ({ draft }) =>
                  draft !== undefined &&
                  !draft.whole &&
                  draft.pages.includes(page),
              );
            const stateLabel = activeWhole
              ? "included via whole document; activate to exclude"
              : includedForActive
                ? `selected for ${activeItem?.title ?? "this question"}; activate to remove`
                : `not selected for ${activeItem?.title ?? "this question"}; activate to include`;
            return (
              <button
                key={page}
                type="button"
                disabled={!editable || saving}
                aria-label={`Page ${page} — ${stateLabel}`}
                aria-pressed={includedForActive}
                onClick={() => {
                  if (activeItem) togglePage(activeItem.question_id, page);
                }}
                className={`relative block w-[144px] shrink-0 rounded-md border bg-white p-1 text-left focus-visible:outline-2 focus-visible:outline-sky-600 ${
                  includedForActive
                    ? "border-sky-500 ring-1 ring-sky-400"
                    : "border-slate-200 hover:border-sky-300"
                } ${editable ? "cursor-pointer" : "cursor-default"}`}
              >
                <Page
                  pageNumber={page}
                  width={THUMB_WIDTH - 8}
                  renderAnnotationLayer={false}
                  renderTextLayer={false}
                  loading={
                    <div className="h-40 w-full animate-pulse rounded bg-slate-100" />
                  }
                />
                <span className="absolute left-1.5 top-1.5 rounded bg-slate-900/70 px-1 py-0.5 text-[10px] font-medium text-white">
                  p{page}
                </span>
                {chips.length > 0 ? (
                  <span className="absolute bottom-1.5 left-1.5 flex flex-wrap gap-0.5">
                    {chips.map(({ item, index }) => (
                      <span
                        key={item.question_id}
                        title={item.title}
                        className={`rounded px-1 py-0.5 text-[10px] font-semibold leading-none text-white ${CHIP_COLORS[index % CHIP_COLORS.length]}`}
                      >
                        Q{index + 1}
                      </span>
                    ))}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
      </Document>
    </div>
  );
}

export default PageSelectionThumbEditor;
