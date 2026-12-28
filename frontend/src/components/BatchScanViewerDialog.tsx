/**
 * Full-window zoom viewer for individual batch scan page renders.
 *
 * Batch correction thumbnails are raster page renders (not a packet
 * PDF), so this dialog mirrors the PdfViewerDialog chrome — close
 * button, edge page buttons, page indicator, zoom controls — over the
 * authenticated per-page render endpoint. That endpoint already applies
 * anonymous-grading identity redaction and optional ink enhancement, so
 * the viewer never handles raw scan bytes. Left/Right arrow keys step
 * through the batch's source pages and +/- zoom, matching the PDF
 * viewer's keyboard model; Escape, the close button, or a click on the
 * gray backdrop dismisses it.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { batchPageImageUrl, type InkVariant } from "../api/client";
import { useDialogFocus } from "../lib/useDialogFocus";
import { NewTabLink } from "./NewTabLink";
import { MAX_ZOOM, MIN_ZOOM } from "./PdfPane";
import { isInsideScrollRegion, ScrollRegion } from "./ScrollRegion";
import { RetryableImage } from "./RetryableImage";
import { StatusText } from "./StatusText";

const ZOOM_STEP = 0.25;

export interface BatchScanViewerDialogProps {
  courseId: string;
  aid: number;
  batchId: number;
  /** Total source pages in the batch scan. */
  pageCount: number;
  /** Source page to open on (0-based). */
  initialPage: number;
  ink: InkVariant;
  /** Layout version for cache-busting correction-state alignments. */
  pageOrderVersion: number;
  /** Accessible name for the dialog, e.g. "Batch 3". */
  label?: string;
  /** Staged ignored source pages — the viewer's ignore/restore button
   * reflects and edits this staged state through ``onToggleIgnore``. */
  ignoredPages: number[];
  /** Toggle one source page's staged ignored state (0-based page). */
  onToggleIgnore: (page: number) => void;
  /** Disable the ignore/restore action while a save is in flight or the
   * user cannot edit. */
  ignoreDisabled: boolean;
  onClose: () => void;
}

export function BatchScanViewerDialog({
  courseId,
  aid,
  batchId,
  pageCount,
  initialPage,
  ink,
  pageOrderVersion,
  label,
  ignoredPages,
  onToggleIgnore,
  ignoreDisabled,
  onClose,
}: BatchScanViewerDialogProps) {
  const [page, setPage] = useState(Math.max(0, initialPage));
  const [zoom, setZoom] = useState(1);
  const [rotation, setRotation] = useState(0);
  const [aspect, setAspect] = useState<number | null>(null);
  const [actionNote, setActionNote] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);

  const goToPage = useCallback(
    (n: number) => {
      setPage(Math.max(0, Math.min(n, pageCount - 1)));
    },
    [pageCount],
  );

  const rotate = useCallback(() => {
    setRotation((r) => (r + 90) % 360);
  }, []);

  const zoomBy = useCallback((delta: number) => {
    setZoom((z) =>
      Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round((z + delta) * 100) / 100)),
    );
  }, []);

  // The dialog mounts only while open, so the shared hook handles focus
  // (move inside, trap Tab, Escape closes, restore to opener on close)
  // with `open` always true.
  useDialogFocus(true, dialogRef, { onEscape: onClose });

  // Keyboard: Left/Right arrow keys step pages; +/- zoom, matching the
  // PdfViewerDialog/PdfPane keyboard model. (Escape is handled by the
  // shared dialog-focus hook above.)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const editable =
        e.target instanceof HTMLElement &&
        (e.target instanceof HTMLInputElement ||
          e.target instanceof HTMLTextAreaElement ||
          e.target instanceof HTMLSelectElement ||
          e.target.isContentEditable);
      if (editable) return;
      // Arrow keys inside the focused scroll region must scroll the
      // zoomed page image — stepping pages there would defeat keyboard
      // panning. +/- don't scroll anything, so they always zoom.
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

  // Lock page scroll so wheel events over the backdrop can't move the
  // page underneath the dialog.
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  const imageUrl = batchPageImageUrl(courseId, aid, batchId, page, ink, pageOrderVersion);
  const canPrev = page > 0;
  const canNext = page < pageCount - 1;
  // Letter-portrait fallback until the first render reports its real
  // aspect ratio; only the rotated bounding box depends on it.
  const aspectValue = aspect ?? 0.7727;
  const widthCss = `${zoom * 80}vw`;
  const heightCss = `calc(${zoom * 80}vw / ${aspectValue})`;

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-300/90"
      onClick={onClose}
      data-testid="scan-viewer-backdrop"
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={label ? `Scan viewer — ${label}` : "Scan viewer"}
        className="relative h-full w-full"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          aria-label="Close scan viewer"
          onClick={onClose}
          className="absolute right-3 top-3 z-10 rounded-full bg-white/90 px-3 py-1.5 text-lg leading-none text-slate-600 shadow hover:bg-white hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          ×
        </button>

        <div
          className="absolute left-3 top-3 z-10 rounded bg-white/90 px-2 py-1 text-sm text-slate-700 shadow"
          aria-live="polite"
        >
          {page + 1} / {pageCount}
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

        <div className="absolute bottom-3 left-3 z-10 rounded-lg bg-white/90 p-1.5 text-sm shadow">
          <button
            type="button"
            disabled={ignoreDisabled}
            onClick={() => {
              // The editor's staged-layout live region sits behind this
              // modal, so the outcome is announced by the dialog-local
              // status below instead.
              setActionNote(
                ignoredPages.includes(page)
                  ? `Source page ${page + 1} staged back in original order among the included pages.`
                  : `Source page ${page + 1} staged as ignored.`,
              );
              onToggleIgnore(page);
            }}
            className="rounded px-2 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            {ignoredPages.includes(page) ? "Restore this page" : "Ignore this page"}
          </button>
        </div>

        <StatusText tone="polite" className="sr-only">
          {actionNote}
        </StatusText>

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
            onClick={rotate}
            className="rounded px-2 py-1 text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            Rotate
          </button>
          <NewTabLink
            href={imageUrl}
            aria-label="Open page render in a new tab — your browser's built-in image zoom may be more accessible for some assistive technology"
            className="text-xs"
          >
            Open render
          </NewTabLink>
        </div>

        <ScrollRegion label="Batch scan page image" className="h-full overflow-auto p-8 pt-14">
          <div className="flex min-h-full min-w-full items-start justify-center">
            {/* Width scales with zoom in viewport units so no intrinsic-size
                measurement is needed; the scroll region pans any overflow.
                The wrapper takes the rotated bounding box — quarter turns
                swap width/height using the loaded page's aspect ratio — so
                rotated pages stay fully reachable by scrolling. */}
            <div
              className="relative shrink-0"
              style={{
                width: rotation % 180 !== 0 ? heightCss : widthCss,
                height: rotation % 180 !== 0 ? widthCss : heightCss,
              }}
            >
              <RetryableImage
                key={imageUrl}
                src={imageUrl}
                alt={`Batch scan source page ${page + 1}`}
                loading="eager"
                className="absolute left-1/2 top-1/2 h-auto rounded bg-white shadow"
                style={{
                  width: widthCss,
                  maxWidth: "none",
                  transform: `translate(-50%, -50%) rotate(${rotation}deg)`,
                }}
                onLoad={(event) => {
                  const img = event.currentTarget;
                  if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                    setAspect(img.naturalWidth / img.naturalHeight);
                  }
                }}
              />
            </div>
          </div>
        </ScrollRegion>
      </div>
    </div>
  );
}

export default BatchScanViewerDialog;
