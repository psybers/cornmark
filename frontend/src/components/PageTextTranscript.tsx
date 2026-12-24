/**
 * Accessible per-page text alternative for a submission PDF (LA-01).
 *
 * Scanned and handwritten pages have no text layer, and some
 * born-digital pages have an undecodable one, so the visual PDF
 * is the only representation — screen-reader users get nothing. This
 * disclosure renders the extraction pipeline's per-page plain text
 * (embedded text layer for born-digital pages, OCR for scanned ones)
 * as ordinary navigable HTML, with per-page headings so assistive
 * technology can jump straight to a page.
 *
 * The extraction state machine is visible rather than silent: pending
 * extractions say so in a polite live region (and the caller re-polls
 * via ``usePageTextDocument``), failures say the text could not be
 * recovered, and OCR-sourced text is labelled as imperfect — OCR of
 * handwriting in particular is a best-effort reading-order
 * approximation, never a faithful transcript. Pages whose embedded
 * text layer is undecodable (fonts without a Unicode mapping) are
 * never shown as extracted noise: the pipeline discards that garbage
 * and the page reports the same honest no-text-recovered state as a
 * blank or handwritten one, with the cause acknowledged in the copy.
 */

import { useEffect, useId, useRef, useState } from "react";

import type { PageTextDocument } from "../api/client";
import { StatusText } from "./StatusText";

const POLL_INTERVAL_MS = 4000;

/** Fetch a file's page-text document, re-polling while extraction is
 * pending so the transcript appears without a reload. */
export function usePageTextDocument(
  fetcher: (() => Promise<PageTextDocument>) | null,
  deps: readonly unknown[],
): { doc: PageTextDocument | null; error: string | null } {
  const [doc, setDoc] = useState<PageTextDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!fetcher) {
      return;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = () => {
      fetcher()
        .then((result) => {
          if (cancelled) return;
          setDoc(result);
          setError(null);
          if (result.status === "pending" || result.status === "none") {
            timer = setTimeout(load, POLL_INTERVAL_MS);
          }
        })
        .catch(() => {
          if (!cancelled) setError("The text alternative could not be loaded.");
        });
    };
    load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetcher, ...deps]);
  return { doc: fetcher ? doc : null, error };
}

function pageNote(source: string): string | null {
  if (source === "ocr") {
    return "Recognized by OCR from the page image — reading order and wording are approximate, especially for handwriting.";
  }
  return null;
}

export function PageTextTranscript({
  doc,
  error,
  headingLevel: Heading = "h3",
  audience = "learner",
  onFirstOpen,
}: {
  doc: PageTextDocument | null;
  error: string | null;
  headingLevel?: "h2" | "h3" | "h4";
  /** Learner surfaces direct students to their instructor; staff need
   * no such instruction — they grade the work themselves. */
  audience?: "learner" | "staff";
  /** Called the first time the disclosure is opened — lets callers
   * defer the (potentially heavy) extraction fetch until a user
   * actually wants the transcript instead of fanning out on mount. */
  onFirstOpen?: () => void;
}) {
  // Instance-scoped id prefix: several transcripts can render on one
  // page (every file of every attempt on the submission detail page),
  // so a static `page-text-N` id would duplicate across instances.
  const idPrefix = useId();
  const [opened, setOpened] = useState(false);
  // Extraction completion is an asynchronous status transition and must
  // be perceivable without focus moving (WCAG 4.1.3): when the document
  // flips from pending/none to complete while the transcript is mounted,
  // a persistent polite live region announces it. The region stays
  // mounted (empty otherwise) so the announcement is not lost to a
  // re-mount, per the StatusText guidance.
  const [completionAnnounced, setCompletionAnnounced] = useState(false);
  const prevStatus = useRef<string | null>(null);
  useEffect(() => {
    const status = doc?.status ?? null;
    if (
      status === "complete" &&
      (prevStatus.current === "pending" || prevStatus.current === "none") &&
      !completionAnnounced
    ) {
      setCompletionAnnounced(true);
    }
    prevStatus.current = status;
  }, [doc, completionAnnounced]);
  return (
    <details
      className="rounded-lg border border-slate-200 bg-white p-4"
      onToggle={(event) => {
        if ((event.target as HTMLDetailsElement).open && !opened) {
          setOpened(true);
          onFirstOpen?.();
        }
      }}
    >
      <summary className="cursor-pointer py-1 text-sm font-medium text-slate-800">
        Text transcript of the PDF
      </summary>
      <div className="mt-3 space-y-4">
        <p className="text-sm text-slate-600">
          A plain-text alternative to the PDF pages, for screen readers and
          text-only reading.
        </p>
        <p role="status" className="sr-only">
          {completionAnnounced ? "Text extraction finished — the transcript is available." : ""}
        </p>
        {error ? (
          <StatusText tone="assertive" className="text-sm text-red-700">
            {error}
          </StatusText>
        ) : null}
        {!doc && !error ? (
          <StatusText tone="polite" className="text-sm text-slate-600">
            Loading text transcript…
          </StatusText>
        ) : null}
        {doc && (doc.status === "pending" || doc.status === "none") ? (
          <StatusText tone="polite" className="text-sm text-slate-600">
            Text extraction is in progress — the transcript will appear here
            shortly.
          </StatusText>
        ) : null}
        {doc && doc.status === "failed" ? (
          <StatusText tone="polite" className="text-sm text-slate-600">
            Text could not be extracted automatically for this document.
            {audience === "learner"
              ? " Ask your instructor for an accessible copy."
              : ""}
          </StatusText>
        ) : null}
        {doc && doc.status === "complete" && doc.pages.length === 0 ? (
          <p className="text-sm text-slate-600">
            No text could be recovered from this document.
          </p>
        ) : null}
        {doc && doc.status === "complete"
          ? doc.pages.map((page) => (
              <section key={page.page} aria-labelledby={`${idPrefix}-page-text-${page.page}`}>
                <Heading
                  id={`${idPrefix}-page-text-${page.page}`}
                  className="text-sm font-semibold text-slate-800"
                >
                  Page {page.page}
                </Heading>
                {page.source === "redacted" ? (
                  <p className="mt-1 text-sm text-slate-600">
                    This page&apos;s text is withheld because it contains the
                    student&apos;s handwritten name or ID, and this course
                    anonymizes grading. The rest of the page is visible in
                    the redacted page image, but is not available as text.
                  </p>
                ) : page.text ? (
                  <>
                    <p className="mt-1 whitespace-pre-wrap text-sm text-slate-700">
                      {page.text}
                    </p>
                    {pageNote(page.source) ? (
                      <p className="mt-1 text-xs text-slate-600">
                        {pageNote(page.source)}
                      </p>
                    ) : null}
                  </>
                ) : (
                  <p className="mt-1 text-sm text-slate-600">
                    No text could be recovered from this page — it may be blank
                    or entirely handwritten, or the document&apos;s text may be
                    encoded in a way that does not support extraction.
                  </p>
                )}
              </section>
            ))
          : null}
      </div>
    </details>
  );
}
