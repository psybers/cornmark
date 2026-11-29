import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  getLearnerPdfSelections,
  putLearnerPdfSelection,
  type PageSelectionsDocument,
} from "../api/client";
import { PageSelectionsEditor } from "./PageSelectionsEditor";

interface LearnerPdfSelectionsSectionProps {
  courseId: string;
  pdfId: number;
  /** Page count of the active attempt's PDF (null while processing). */
  pageCount: number | null;
}

/** Learner page pickers for the active attempt (P22-02, ADR 0074).
 * Renders nothing until an attempt exists; selections stay editable
 * until the effective due time (the API enforces and reports it). */
export function LearnerPdfSelectionsSection({
  courseId,
  pdfId,
  pageCount,
}: LearnerPdfSelectionsSectionProps) {
  const [doc, setDoc] = useState<PageSelectionsDocument | null>(null);
  const [missing, setMissing] = useState(false);

  const load = useCallback(async () => {
    try {
      setDoc(await getLearnerPdfSelections(courseId, pdfId));
      setMissing(false);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setDoc(null);
        setMissing(true);
      }
      // Other failures leave the previous document in place.
    }
  }, [courseId, pdfId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (missing || !doc || doc.version_id === null) {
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
        <PageSelectionsEditor
          items={doc.selections}
          pageCount={pageCount ?? 0}
          editable={doc.editable}
          onSave={async (questionId, pages) => {
            const next = await putLearnerPdfSelection(courseId, pdfId, questionId, pages);
            setDoc(next);
            return next.selections;
          }}
        />
      </div>
      {!doc.editable ? (
        <p className="mt-3 text-xs text-slate-500">
          Selections are frozen — the deadline has passed or this attempt was
          superseded.
        </p>
      ) : null}
    </section>
  );
}
