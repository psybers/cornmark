/**
 * Thumbnail-grid page-selection editor for PDF assignments (P22-02).
 *
 * Shows every page of the attempt's PDF as a small react-pdf render.
 * The instructor picks which leaf question they are marking, then
 * clicks page thumbnails to toggle membership. Each thumbnail carries
 * a chip per question with an explicit page selection containing that
 * page (whole-document questions are summarized on their tab instead
 * of chipping every page). A "Whole document" toggle per question
 * maps to the backend's empty page list; callers choose whether clicking
 * a thumb while it is on starts an explicit selection containing only
 * that page or excludes only that page. Selecting every page collapses
 * back to whole document.
 *
 * One Save button persists every changed question through the caller's
 * ``onSaveAll`` (which may fan out to the per-question API).
 *
 * The pdf.js ``Document`` mounts lazily on first viewport intersection
 * so pages that render one editor per attempt (staff submission
 * history) do not all parse their PDF up front; the thumb buttons,
 * chips, and pressed states render immediately either way.
 */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

import type { SelectionItem } from "../api/client";
import { ApiError } from "../api/client";
import { Button } from "./Button";
import { StatusText } from "./StatusText";
import { formatPoints } from "../lib/points";
import { applyRangeToggle } from "../lib/rangeSelection";
import { ScrollablePre } from "./ScrollRegion";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

const THUMB_WIDTH = 144;

// Chip colors cycle per question so multiple chips on one page stay
// distinguishable; the question number is always the text.
const CHIP_COLORS = [
  "bg-sky-700",
  "bg-emerald-700",
  "bg-amber-700",
  "bg-rose-700",
  "bg-violet-600",
  "bg-cyan-700",
  "bg-orange-700",
  "bg-teal-700",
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
  /** Whether the first click in whole-document mode selects one page or excludes one page. */
  wholeDocumentClickBehavior: "select-only" | "exclude";
  /** Authenticated URL of the attempt's PDF for thumbnails. */
  pdfUrl: string;
  /** Persists all changed questions at once; resolves to the updated items. */
  onSaveAll: (changes: PageSelectionChange[]) => Promise<SelectionItem[]>;
  /** Per-page extracted text (LA-09): exposed as a digest in each
   * thumbnail's accessible description and an expandable disclosure
   * beneath it, so page content can be identified without reading the
   * thumbnail visually. */
  pageTexts?: { page: number; text: string; source: string }[];
}

interface QuestionDraft {
  /** Whole document (empty page list) vs an explicit page subset. */
  whole: boolean;
  /** Sorted 1-based pages; only meaningful while ``whole`` is false. */
  pages: number[];
}

interface PageChip {
  questionId: number;
  /** 1-based outline position — the chip's "question number". */
  number: number;
  title: string;
  colorClass: string;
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

interface PageThumbProps {
  page: number;
  pressed: boolean;
  stateLabel: string;
  chips: PageChip[];
  disabled: boolean;
  onToggle: (shiftKey: boolean) => void;
  /** Extracted page text for the LA-09 digest + disclosure. */
  pageText?: string;
  children: ReactNode;
}

function PageThumb({
  page,
  pressed,
  stateLabel,
  chips,
  disabled,
  onToggle,
  pageText,
  children,
}: PageThumbProps) {
  const chipLabel =
    chips.length > 0
      ? `; also marked for ${chips
          .map((c) => `Q${c.number} (${c.title})`)
          .join(", ")}`
      : "";
  // LA-09: the thumbnail image is the only way to tell what a page
  // contains visually — expose the extracted text as a screen-reader
  // digest on the toggle itself and as an expandable disclosure below
  // it (native <details> is keyboard/AT operable). Interactive content
  // cannot nest inside the toggle button, so the two are siblings in a
  // fixed-width container.
  const digest =
    pageText && pageText.trim()
      ? pageText.trim().slice(0, 200) + (pageText.trim().length > 200 ? "…" : "")
      : "";
  const digestId = `page-thumb-digest-${page}`;
  return (
    <div className="w-[144px] shrink-0">
      {/* Visual page/chip badges are siblings rather than button text: the
          button's aria-label already carries the same state in sentence form,
          and nested visible labels otherwise make the accessible name fail
          WCAG 2.5.3 label-in-name. pointer-events-none preserves the single
          large thumbnail activation target underneath the overlays, and the
          overlays are aria-hidden since the aria-label already states the
          same information. */}
      <div className="relative">
        <button
          type="button"
          disabled={disabled}
          aria-label={`Page ${page} — ${stateLabel}${chipLabel}`}
          aria-describedby={digest ? digestId : undefined}
          aria-pressed={pressed}
          onClick={(e) => onToggle(e.shiftKey)}
          className={`block w-full rounded-md border bg-white p-1 text-left focus-visible:outline-2 focus-visible:outline-sky-600 ${
            pressed ? "border-sky-500 ring-1 ring-sky-400" : "border-slate-200 hover:border-sky-300"
          } ${disabled ? "cursor-default" : "cursor-pointer"}`}
        >
          {children}
        </button>
        <span aria-hidden="true" data-thumb-page-badge className="pointer-events-none absolute left-1.5 top-1.5 rounded bg-slate-900/70 px-1 py-0.5 text-[10px] font-medium text-white">
          p{page}
        </span>
        {chips.length > 0 ? (
          <span aria-hidden="true" className="pointer-events-none absolute bottom-1.5 left-1.5 flex flex-wrap gap-0.5">
            {chips.map((chip) => (
              <span
                key={chip.questionId}
                className={`rounded px-1 py-0.5 text-[10px] font-semibold leading-none text-white ${chip.colorClass}`}
              >
                Q{chip.number}
              </span>
            ))}
          </span>
        ) : null}
      </div>
      {pageText !== undefined ? (
        <>
          <span id={digestId} className="sr-only">
            {digest ? `Page content: ${digest}` : ""}
          </span>
          <details className="mt-0.5">
            <summary className="cursor-pointer py-1.5 text-[11px] text-slate-600 hover:text-slate-800">
              Page text
            </summary>
            <ScrollablePre
              label="Recovered page text"
              className="mt-0.5 max-h-40 overflow-y-auto whitespace-pre-wrap rounded border border-slate-100 bg-slate-50 p-1 text-[11px] text-slate-700"
            >
              {pageText.trim()
                ? pageText.trim()
                : "No text could be recovered from this page — it may be blank or handwritten."}
            </ScrollablePre>
          </details>
        </>
      ) : null}
    </div>
  );
}

export function PageSelectionThumbEditor({
  items,
  pageCount,
  editable,
  wholeDocumentClickBehavior,
  pdfUrl,
  onSaveAll,
  pageTexts,
}: PageSelectionThumbEditorProps) {
  const [{ drafts }, setSelection] = useState<{
    drafts: Record<number, QuestionDraft>;
    anchors: Record<number, number>;
  }>(() => ({ drafts: buildDrafts(items, pageCount), anchors: {} }));
  const [prevItems, setPrevItems] = useState(items);
  const [activeId, setActiveId] = useState<number | null>(
    items[0]?.question_id ?? null,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedFlash, setSavedFlash] = useState(false);
  const gridRef = useRef<HTMLDivElement>(null);
  // pdf.js only mounts once the grid nears the viewport; environments
  // without IntersectionObserver (jsdom) render immediately.
  const [nearViewport, setNearViewport] = useState(
    () => typeof IntersectionObserver === "undefined",
  );

  useEffect(() => {
    if (nearViewport) return;
    const el = gridRef.current;
    if (!el) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setNearViewport(true);
          observer.disconnect();
        }
      },
      { rootMargin: "200px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [nearViewport]);

  // Resync drafts only when the persisted items actually change
  // (adjust-state-during-render; preserves in-progress edits otherwise).
  if (prevItems !== items) {
    setPrevItems(items);
    setSelection({ drafts: buildDrafts(items, pageCount), anchors: {} });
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

  function togglePage(questionId: number, page: number, shiftKey = false) {
    setSelection((prev) => {
      const draft = prev.drafts[questionId];
      if (!draft) return prev;

      const orderedPages = allPages(pageCount);
      const anchor = prev.anchors[questionId];
      let next: QuestionDraft;
      let nextAnchor = page;

      if (shiftKey && anchor !== undefined && orderedPages.includes(anchor)) {
        const selectedPages = new Set(draft.whole ? orderedPages : draft.pages);
        const range = applyRangeToggle(orderedPages, selectedPages, anchor, page, true);
        const pages = normalizePages([...range.next], pageCount);
        next = pages.length === 0 ? { whole: true, pages: [] } : { whole: false, pages };
        if (range.anchor !== null) nextAnchor = range.anchor;
      } else if (draft.whole) {
        if (wholeDocumentClickBehavior === "select-only") {
          // For learners, the first click starts an explicit selection
          // containing only the clicked page.
          next =
            pageCount === 1
              ? { whole: true, pages: [] }
              : { whole: false, pages: [page] };
        } else {
          // Staff can exclude one page from the current whole-document
          // selection without first rebuilding the included page set.
          const pages = orderedPages.filter((p) => p !== page);
          next =
            pages.length === 0
              ? { whole: true, pages: [] }
              : { whole: false, pages };
        }
      } else if (draft.pages.length === 0) {
        // "Picking" state: the first click selects only that page —
        // unless it is the document's only page, which is whole
        // document by definition.
        next =
          pageCount === 1
            ? { whole: true, pages: [] }
            : { whole: false, pages: [page] };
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

      return {
        drafts: { ...prev.drafts, [questionId]: next },
        anchors: { ...prev.anchors, [questionId]: nextAnchor },
      };
    });
    setSavedFlash(false);
  }

  function setWholeDocument(questionId: number, whole: boolean) {
    setSelection((prev) => {
      const draft = prev.drafts[questionId];
      if (!draft) return prev;
      // Unchecking enters a "picking" state: still an empty page list
      // (whole document on save) until the first thumb click.
      const anchors = { ...prev.anchors };
      delete anchors[questionId];
      return {
        drafts: { ...prev.drafts, [questionId]: { whole, pages: [] } },
        anchors,
      };
    });
    setSavedFlash(false);
  }

  function discard() {
    setSelection({ drafts: buildDrafts(items, pageCount), anchors: {} });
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

  const pages = allPages(pageCount);
  const activeWhole = activeDraft?.whole ?? true;
  const activeTitle = activeItem?.title ?? "this question";
  const thumbDisabled = !editable || saving;

  function renderThumb(page: number, visual: ReactNode) {
    const includedForActive = activeWhole
      ? true
      : (activeDraft?.pages.includes(page) ?? false);
    const chips: PageChip[] = items
      .map((item, index) => ({
        item,
        index,
        draft: drafts[item.question_id],
      }))
      .filter(
        ({ draft }) =>
          draft !== undefined && !draft.whole && draft.pages.includes(page),
      )
      .map(({ item, index }) => ({
        questionId: item.question_id,
        number: index + 1,
        title: item.title,
        colorClass: CHIP_COLORS[index % CHIP_COLORS.length],
      }));
    const stateLabel = activeWhole
      ? wholeDocumentClickBehavior === "select-only"
        ? "included via whole document; activate to select only this page"
        : "included via whole document; activate to exclude"
      : includedForActive
        ? `selected for ${activeTitle}; activate to remove`
        : `not selected for ${activeTitle}; activate to include`;
    return (
      <PageThumb
        key={page}
        page={page}
        pressed={includedForActive}
        stateLabel={stateLabel}
        chips={chips}
        disabled={thumbDisabled}
        pageText={
          pageTexts ? (pageTexts.find((t) => t.page === page)?.text ?? "") : undefined
        }
        onToggle={(shiftKey) => {
          if (activeItem) togglePage(activeItem.question_id, page, shiftKey);
        }}
      >
        {visual}
      </PageThumb>
    );
  }

  const skeletonVisual = (
    <div className="h-48 w-full animate-pulse rounded bg-slate-100" />
  );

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
                <span className="ml-1 text-xs text-slate-600">{formatPoints(item.points)}</span>
              ) : null}
              <span className="block text-xs text-slate-600">{summary}</span>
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
              disabled={thumbDisabled}
              onChange={(e) =>
                setWholeDocument(activeItem.question_id, e.target.checked)
              }
            />
            Whole document
          </label>
          <p className="text-xs text-slate-600">
            {activeWhole
              ? wholeDocumentClickBehavior === "select-only"
                ? "Every page is shown to graders — click a page to select only that page."
                : "Every page is shown to graders — click a page to exclude it."
              : activeDraft.pages.length === 0
                ? "Select the pages that answer this question."
                : "Click pages to add or remove them for this question."}
          </p>
          {editable ? (
            <div className="ml-auto flex items-center gap-2">
              {dirty ? (
                <span className="text-sm text-amber-700">
                  Not saved — use Save selections.
                </span>
              ) : null}
              {dirty ? (
                <Button
                  variant="secondary"
                  size="md"
                  type="button"
                  onClick={discard}
                  disabled={saving}
                >
                  Discard changes
                </Button>
              ) : null}
              <Button
                variant="primary"
                size="md"
                type="button"
                onClick={() => void save()}
                disabled={!dirty || saving}
              >
                {saving ? "Saving…" : "Save selections"}
              </Button>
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
      {activeItem && activeDraft && editable ? (
        <p className="text-xs text-slate-600">
          Click one page, then Shift+click another page to select or
          deselect every page in that range. On a focused page, Shift+Enter
          or Shift+Space does the same.
        </p>
      ) : null}

      <div ref={gridRef}>
        {nearViewport ? (
          <Document
            key={pdfUrl}
            file={pdfUrl}
            // suspense=false keeps pdf.js load failures inside the
            // component (error prop) instead of the route error boundary.
            suspense={false}
            loading={
              <div className="flex h-48 w-full items-center justify-center rounded-md bg-slate-50 text-sm text-slate-600">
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
              {pages.map((page) =>
                renderThumb(
                  page,
                  <Page
                    pageNumber={page}
                    width={THUMB_WIDTH - 8}
                    renderAnnotationLayer={false}
                    renderTextLayer={false}
                    loading={
                      <div className="h-40 w-full animate-pulse rounded bg-slate-100" />
                    }
                    error={
                      <div className="flex h-40 w-full items-center justify-center rounded bg-red-50 p-2 text-center text-[10px] text-red-700">
                        Page unavailable
                      </div>
                    }
                  />,
                ),
              )}
            </div>
          </Document>
        ) : (
          <div className="flex flex-wrap gap-3">
            {pages.map((page) => renderThumb(page, skeletonVisual))}
          </div>
        )}
      </div>
    </div>
  );
}

export default PageSelectionThumbEditor;
