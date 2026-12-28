/**
 * Full-window PDF viewer dialog for exam packet scans (batches /
 * verify-matches pages).
 *
 * A light gray layer covers the window with a full-height viewer
 * centered inside: an "x" close button top-right, "‹"/"›" page
 * buttons on the left/right edges, a page indicator top-left, and
 * zoom/rotate controls pinned bottom-right. Escape, the close button,
 * or a click on the gray backdrop (not the PDF area) dismisses it.
 *
 * The document loads through react-pdf/pdf.js against the
 * authenticated packet file endpoint; ``suspense={false}`` keeps load
 * failures inside the component so the inline error state renders
 * instead of hitting the route error boundary.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

import { useDialogFocus } from "../lib/useDialogFocus";
import { NewTabLink } from "./NewTabLink";
import { MAX_ZOOM, MIN_ZOOM, rotateRegionRect } from "./PdfPane";
import { isInsideScrollRegion, ScrollRegion } from "./ScrollRegion";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

const ZOOM_STEP = 0.25;
const ROTATION_STEP = 90;

export interface PdfViewerDialogProps {
  /** Authenticated URL for the PDF bytes (private endpoint). */
  url: string;
  /** Page to open on (1-based). */
  initialPage?: number;
  /** Initial zoom factor, clamped to the viewer bounds (default: 1). */
  initialZoom?: number;
  /**
   * Known page count (e.g. the packet's page map length). Lets
   * prev/next bounds apply before the document finishes loading;
   * the loaded document's own count takes over once known.
   */
  pageCount?: number;
  /** Accessible name for the dialog, e.g. "Packet 3". */
  label?: string;
  /**
   * Optional normalized page-space rectangle (``[x, y, w, h]`` in
   * unrotated page coordinates, 0..1) outlined while the displayed
   * page equals ``highlight.page`` — a 1-based page number like
   * ``initialPage``. Used to frame a specific answer region.
   */
  highlight?: {
    page: number;
    rect: readonly [number, number, number, number];
  };
  /** Render the Rotate control disabled (default: enabled). */
  allowRotate?: boolean;
  onClose: () => void;
}

export function PdfViewerDialog({
  url,
  initialPage = 1,
  initialZoom = 1,
  pageCount,
  label,
  highlight,
  allowRotate = true,
  onClose,
}: PdfViewerDialogProps) {
  const [page, setPage] = useState(Math.max(1, initialPage));
  const [numPages, setNumPages] = useState<number | null>(null);
  const [zoom, setZoom] = useState(() =>
    Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, initialZoom)),
  );
  const [rotation, setRotation] = useState(0);
  const [pageRenderTick, setPageRenderTick] = useState(0);
  const dialogRef = useRef<HTMLDivElement>(null);
  const highlightRef = useRef<HTMLDivElement>(null);

  const goToPage = useCallback(
    (n: number) => {
      const total = numPages ?? pageCount ?? null;
      const next = Math.max(1, n);
      setPage(total === null ? next : Math.min(next, total));
    },
    [numPages, pageCount],
  );

  const zoomBy = useCallback((delta: number) => {
    setZoom((z) =>
      Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round((z + delta) * 100) / 100)),
    );
  }, []);

  const rotate = useCallback(() => {
    setRotation((r) => (r + ROTATION_STEP) % 360);
  }, []);

  // The dialog mounts only while open, so the shared hook handles focus
  // (move inside, trap Tab, Escape closes, restore to opener on close)
  // with `open` always true.
  useDialogFocus(true, dialogRef, { onEscape: onClose });

  // Keyboard: Left/Right arrow keys step pages; +/- zoom, matching the
  // main PdfPane keyboard model. (Escape is handled by the shared
  // dialog-focus hook above.)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const editable =
        e.target instanceof HTMLElement &&
        (e.target instanceof HTMLInputElement ||
          e.target instanceof HTMLTextAreaElement ||
          e.target instanceof HTMLSelectElement ||
          e.target.isContentEditable);
      if (editable) return;
      // A11Y-20: arrow keys inside the focused PDF document scroll region
      // must scroll the document — stepping pages here (with preventDefault)
      // would defeat horizontal keyboard scrolling. The bailout is scoped
      // to the arrow keys only: +/- don't scroll anything, so they must
      // still zoom when focus is inside the scrollable PDF region — the
      // exact analogue of PdfPane's focused-viewport zoom shortcuts.
      const inScrollRegion = isInsideScrollRegion(e.target);
      if (e.key === "ArrowLeft") {
        if (inScrollRegion) return;
        e.preventDefault();
        goToPage(page - 1);
      } else if (e.key === "ArrowRight") {
        if (inScrollRegion) return;
        e.preventDefault();
        goToPage(page + 1);
      } else if (!e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "+" || e.key === "=")) {
        // Match the main PdfPane zoom keyboard model; never hijack
        // browser zoom (Ctrl/⌘+±).
        e.preventDefault();
        zoomBy(ZOOM_STEP);
      } else if (!e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "-" || e.key === "_")) {
        e.preventDefault();
        zoomBy(-ZOOM_STEP);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [goToPage, page, zoomBy]);

  // Lock page scroll so wheel events over the backdrop (or past the
  // end of the PDF pane) can't move the page underneath the dialog.
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  const canPrev = page > 1;
  const totalPages = numPages ?? pageCount ?? null;
  const canNext = totalPages === null ? false : page < totalPages;
  // Region rects are stored in unrotated page space; map into the
  // rotated render space the same way PdfPane does for its outlines.
  const highlightRect = useMemo(
    () =>
      highlight && highlight.page === page
        ? rotateRegionRect(highlight.rect, rotation)
        : null,
    [highlight, page, rotation],
  );

  // A zoomed region outline is only useful when it is actually visible.
  // Re-center it after the first render and after zoom/rotation/page changes;
  // ordinary manual scrolling does not retrigger this effect.
  useEffect(() => {
    if (!highlightRect) return;
    const frame = window.requestAnimationFrame(() => {
      highlightRef.current?.scrollIntoView?.({ block: "center", inline: "center" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [highlightRect, zoom, pageRenderTick]);

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-300/90"
      onClick={onClose}
      data-testid="pdf-viewer-backdrop"
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={label ? `PDF viewer — ${label}` : "PDF viewer"}
        className="relative h-full w-full"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          aria-label="Close PDF viewer"
          onClick={onClose}
          className="absolute right-3 top-3 z-10 rounded-full bg-white/90 px-3 py-1.5 text-lg leading-none text-slate-600 shadow hover:bg-white hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          ×
        </button>

        <div
          className="absolute left-3 top-3 z-10 rounded bg-white/90 px-2 py-1 text-sm text-slate-700 shadow"
          aria-live="polite"
        >
          {page} / {totalPages ?? "…"}
        </div>

        <button
          type="button"
          aria-label="Previous page"
          disabled={!canPrev}
          onClick={() => goToPage(page - 1)}
          className="absolute left-3 top-1/2 z-10 -translate-y-1/2 rounded-full bg-white/90 px-3 py-2 text-xl leading-none text-slate-600 shadow hover:bg-white hover:text-slate-900 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          ‹
        </button>
        <button
          type="button"
          aria-label="Next page"
          disabled={!canNext}
          onClick={() => goToPage(page + 1)}
          className="absolute right-3 top-1/2 z-10 -translate-y-1/2 rounded-full bg-white/90 px-3 py-2 text-xl leading-none text-slate-600 shadow hover:bg-white hover:text-slate-900 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          ›
        </button>

        <div className="absolute bottom-3 right-3 z-10 flex items-center gap-1 rounded-lg bg-white/90 p-1.5 text-sm shadow">
          <button
            type="button"
            aria-label="Zoom out"
            disabled={zoom <= MIN_ZOOM}
            onClick={() => zoomBy(-ZOOM_STEP)}
            className="rounded px-2 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            −
          </button>
          <span className="w-12 text-center text-slate-600" aria-live="polite">
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            aria-label="Zoom in"
            disabled={zoom >= MAX_ZOOM}
            onClick={() => zoomBy(ZOOM_STEP)}
            className="rounded px-2 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            +
          </button>
          <span className="mx-1 h-5 w-px bg-slate-200" aria-hidden="true" />
          <button
            type="button"
            aria-label="Rotate 90 degrees"
            disabled={!allowRotate}
            onClick={rotate}
            className="rounded px-2 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            Rotate
          </button>
          <NewTabLink
            href={url}
            aria-label="Open PDF in a new tab — your browser's built-in viewer may be more accessible for reading document text"
            className="text-xs"
          >
            Open PDF
          </NewTabLink>
        </div>

        <ScrollRegion label="PDF document pages" className="h-full overflow-auto p-8 pt-14">
          <div className="flex min-h-full min-w-full items-center justify-center">
            <Document
              key={url}
              file={url}
              // suspense=false keeps pdf.js load failures inside the
              // component (error prop) instead of rethrowing during
              // render to the route error boundary.
              suspense={false}
              onLoadSuccess={(doc) => {
                setNumPages(doc.numPages);
                setPage((p) => Math.min(p, doc.numPages));
              }}
              loading={
                <div className="flex h-40 w-64 items-center justify-center text-sm text-slate-600">
                  Loading PDF…
                </div>
              }
              error={
                <div className="flex h-40 w-64 items-center justify-center rounded bg-white/80 p-6 text-center text-sm text-red-700">
                  The PDF could not be loaded. It may be missing or corrupt.
                </div>
              }
            >
            <div className="relative inline-block align-top">
              <Page
                pageNumber={page}
                scale={zoom}
                rotate={rotation}
                renderAnnotationLayer={false}
                onRenderSuccess={() => setPageRenderTick((tick) => tick + 1)}
                // Text layer enabled for screen-reader access to
                // embedded PDF text (see A11Y-01).
                loading={
                  <div className="flex h-40 w-64 items-center justify-center text-sm text-slate-600">
                    Rendering page…
                  </div>
                }
                error={
                  <div className="flex h-40 w-64 items-center justify-center rounded bg-white/80 p-4 text-center text-sm text-red-700">
                    This page could not be rendered.
                  </div>
                }
              />
              {highlightRect ? (
                <div
                  ref={highlightRef}
                  data-testid="pdf-highlight"
                  className="pointer-events-none absolute border-2 border-sky-500 bg-sky-400/10"
                  style={{
                    left: `${highlightRect[0] * 100}%`,
                    top: `${highlightRect[1] * 100}%`,
                    width: `${highlightRect[2] * 100}%`,
                    height: `${highlightRect[3] * 100}%`,
                  }}
                />
              ) : null}
            </div>
            </Document>
          </div>
        </ScrollRegion>
      </div>
    </div>
  );
}

export default PdfViewerDialog;
