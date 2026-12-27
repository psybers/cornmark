/**
 * Clickable PDF page thumbnail for the scan-batch / verify-matches
 * pages. Hovering (or keyboard-focusing) shows a subtle highlight with
 * a centered zoom icon; activating it opens the full-window PDF viewer
 * at that page via the parent's ``onOpen`` callback.
 */

import { RetryableImage } from "./RetryableImage";

export interface PdfPageThumbProps {
  /** Rendered page image URL (session-cookie authenticated). */
  src: string;
  /** Accessible name, e.g. "Packet 1 page 2". */
  label: string;
  onOpen: () => void;
  /** Classes sizing the thumbnail image (e.g. "h-20" or "w-full"). */
  imgClassName?: string;
  /** Viewer noun for the accessible name (default "PDF viewer"). Batch
   * scan renders open the scan image viewer instead of a PDF. */
  viewerName?: string;
}

export function PdfPageThumb({
  src,
  label,
  onOpen,
  imgClassName = "",
  viewerName = "PDF viewer",
}: PdfPageThumbProps) {
  return (
    <button
      type="button"
      onClick={(e) => {
        onOpen();
        // Drop focus so the focus-visible zoom overlay doesn't linger
        // and make the thumbnail look selected after the dialog closes.
        e.currentTarget.blur();
      }}
      aria-label={`View ${label} in ${viewerName}`}
      className="group relative block shrink-0 cursor-zoom-in rounded focus-visible:outline-2 focus-visible:outline-sky-600"
    >
      <RetryableImage
        src={src}
        alt=""
        className={`${imgClassName} rounded border border-slate-200 bg-slate-50 transition group-hover:border-sky-400 group-hover:shadow-md group-focus-visible:border-sky-400`}
      />
      <span
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 flex items-center justify-center rounded bg-slate-900/0 opacity-0 transition group-hover:bg-slate-900/20 group-hover:opacity-100 group-focus-visible:bg-slate-900/20 group-focus-visible:opacity-100"
      >
        <svg
          viewBox="0 0 24 24"
          className="h-8 w-8 text-white drop-shadow"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="m21 21-4.3-4.3" />
          <path d="M11 8v6M8 11h6" />
        </svg>
      </span>
    </button>
  );
}

export default PdfPageThumb;
