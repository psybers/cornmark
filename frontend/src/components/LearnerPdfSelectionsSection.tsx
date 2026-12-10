import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  getLearnerPdfSelections,
  learnerPdfSubmissionFileUrl,
  putLearnerPdfSelection,
  type PageSelectionsDocument,
} from "../api/client";
import { PageSelectionThumbEditor } from "./PageSelectionThumbEditor";

interface LearnerPdfSelectionsSectionProps {
  courseId: string;
  pdfId: number;
  /** Page count of the active attempt's PDF (null while processing). */
  pageCount: number | null;
  /** First file of the active attempt — thumbnails render from it. */
  fileId: number | null;
}

/** Learner page pickers for the active attempt (P22-02, ADR 0074).
 * Renders nothing until an attempt exists; selections stay editable
 * until the effective due time (the API enforces and reports it). */
export function LearnerPdfSelectionsSection({
  courseId,
  pdfId,
  pageCount,
  fileId,
}: LearnerPdfSelectionsSectionProps) {
  const [doc, setDoc] = useState<PageSelectionsDocument | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDoc(await getLearnerPdfSelections(courseId, pdfId));
      setMissing(false);
      setLoadError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setDoc(null);
        setMissing(true);
      } else {
        setLoadError(
          e instanceof Error ? e.message : "Could not load page selections.",
        );
      }
    }
  }, [courseId, pdfId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (loadError) {
    return (
      <section
        aria-labelledby="pdf-selections-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="pdf-selections-heading" className="text-lg font-semibold">
          Page selections
        </h2>
        <p role="alert" className="mt-2 text-sm text-red-700">
          {loadError}
        </p>
        <button
          type="button"
          onClick={() => void load()}
          className="mt-2 rounded border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Retry
        </button>
      </section>
    );
  }
  if (missing || !doc || doc.version_id === null || fileId === null) {
    return null;
  }

  return (
    <section
      aria-labelledby="pdf-selections-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <h2 id="pdf-selections-heading" className="text-lg font-semibold">
        Page selections
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        For each graded question, choose which pages of your latest PDF
        contain the answer. Leaving a question on &ldquo;Whole document&rdquo;
        means graders see every page. You can change these until the deadline.
      </p>
      <div className="mt-4">
        <PageSelectionThumbEditor
          items={doc.selections}
          pageCount={pageCount ?? 0}
          editable={doc.editable}
          pdfUrl={learnerPdfSubmissionFileUrl(courseId, pdfId, fileId)}
          onSaveAll={async (changes) => {
            // The API persists one question per PUT; fan out in order
            // and keep the freshest document for resync. The fan-out is
            // non-transactional: a mid-sequence failure leaves earlier
            // questions saved — the PUTs are idempotent, so retrying is
            // safe and resyncs from the last successful document.
            let latest = doc;
            for (const change of changes) {
              latest = await putLearnerPdfSelection(
                courseId,
                pdfId,
                change.question_id,
                change.pages,
              );
            }
            setDoc(latest);
            return latest.selections;
          }}
        />
      </div>
      {!doc.editable ? (
        <p className="mt-3 text-xs text-slate-500">
          Selections are frozen — grades were released, the deadline has passed,
          or this attempt was superseded.
        </p>
      ) : null}
    </section>
  );
}
