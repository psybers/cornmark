/**
 * Staff-facing per-page text transcript of a submission file (A11Y-01).
 *
 * Grading and review surfaces render scans as page images, which are
 * opaque to screen readers. This wires the shared extraction pipeline's
 * per-page text (embedded text layer, OCR otherwise) into staff
 * surfaces through the staff-authorized endpoint, with the same honest
 * state machine as the learner transcript: pending extractions poll,
 * failures say so, OCR text is labelled as a best-effort reading-order
 * approximation, and pages redacted under anonymous grading (ADR 0066)
 * explain the gap instead of rendering withheld identity text.
 */

import { useCallback, useState } from "react";

import { getStaffFilePageText } from "../api/client";
import { PageTextTranscript, usePageTextDocument } from "./PageTextTranscript";

export function StaffFileTranscript({
  courseId,
  fileId,
  headingLevel = "h3",
  lazy = false,
}: {
  courseId: string;
  fileId: number;
  headingLevel?: "h2" | "h3" | "h4";
  /** When true, the first fetch is deferred until the transcript
   * disclosure is actually opened. Pages listing many files (the
   * submission detail page mounts one transcript per file of every
   * attempt) must use this — otherwise every mount lazy-dispatches a
   * heavy-queue OCR extraction nobody asked for. */
  lazy?: boolean;
}) {
  const [opened, setOpened] = useState(false);
  const active = !lazy || opened;
  const fetcher = useCallback(
    () => getStaffFilePageText(courseId, fileId),
    [courseId, fileId],
  );
  const { doc, error } = usePageTextDocument(active ? fetcher : null, [
    courseId,
    fileId,
    active,
  ]);
  return (
    <PageTextTranscript
      doc={doc}
      error={error}
      audience="staff"
      headingLevel={headingLevel}
      onFirstOpen={() => setOpened(true)}
    />
  );
}
