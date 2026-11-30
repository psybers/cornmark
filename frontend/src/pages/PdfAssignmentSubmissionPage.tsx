import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getPdfAssignment,
  getPdfAssignmentSubmission,
  putPdfVersionSelection,
  submissionFileUrl,
  type PdfAssignment,
  type SelectionItem,
  type SubmissionDocument,
  type SubmissionVersionFile,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { PageSelectionThumbEditor } from "../components/PageSelectionThumbEditor";
import { PdfViewerDialog } from "../components/PdfViewerDialog";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";

// Stable empty list: a fresh `[]` per render would retrigger the editor's
// resync-on-identity-change logic forever.
const EMPTY_SELECTIONS: SelectionItem[] = [];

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

export function PdfAssignmentSubmissionPage() {
  usePageTitle("Submission");
  const { courseId: courseIdParam, pdfId, submissionId } = useParams<{
    courseId: string;
    pdfId: string;
    submissionId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(pdfId ?? "");
  const sid = Number(submissionId ?? "");

  const [pdf, setPdf] = useState<PdfAssignment | null>(null);
  const [submission, setSubmission] = useState<SubmissionDocument | null>(null);
  const [courseName, setCourseName] = useState("");
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [viewing, setViewing] = useState<SubmissionVersionFile | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid) || Number.isNaN(sid)) return;
    try {
      const [p, s, c] = await Promise.all([
        getPdfAssignment(courseId, pid),
        getPdfAssignmentSubmission(courseId, pid, sid),
        getCourse(courseId),
      ]);
      setPdf(p);
      setSubmission(s);
      setCourseName(c.name);
      setLmsTimeZone(c.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load submission."));
    }
  }, [courseId, pid, sid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && (!pdf || !submission)) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!pdf || !submission) {
    return <LoadingState label="Loading submission…" />;
  }

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="assignments" helpSlug="pdf-assignments-staff" />
      <div>
        <Link
          to={`/courses/${courseId}/pdf-assignments/${pdf.id}/submissions`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← Submissions — {pdf.assignment_name}
        </Link>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">
          {submission.display_name}
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          State: {submission.state} · {submission.attempt_count} attempt
          {submission.attempt_count === 1 ? "" : "s"}
        </p>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {submission.versions.length === 0 ? (
        <EmptyState
          title="No attempts yet"
          description="This subject has not uploaded a PDF."
        />
      ) : (
        <ol className="space-y-3">
          {submission.versions.map((v) => (
            <li
              key={v.id}
              className="rounded-lg border border-slate-200 bg-white p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold">
                    Attempt {v.attempt}
                    {v.attempt === submission.versions[0]?.attempt &&
                    submission.state !== "excluded" ? (
                      <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 text-xs font-medium text-emerald-800">
                        latest — graded
                      </span>
                    ) : null}
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    {v.submitted_at
                      ? formatDateTimeInTimeZone(v.submitted_at, lmsTimeZone)
                      : "—"}
                    {v.page_count !== null ? ` · ${v.page_count} pages` : ""}
                  </p>
                </div>
              </div>
              <ul className="mt-2 space-y-1">
                {v.files.map((f) => (
                  <li key={f.id} className="flex items-center gap-3 text-sm">
                    <button
                      type="button"
                      onClick={() => setViewing(f)}
                      className="text-sky-700 hover:underline"
                    >
                      {f.filename}
                    </button>
                    <span className="text-xs text-slate-500">
                      {(f.size_bytes / 1024).toFixed(1)} KB
                      {f.page_count !== null ? ` · ${f.page_count} pages` : ""}
                    </span>
                  </li>
                ))}
              </ul>
              {v.files.length > 0 ? (
                <div className="mt-3">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Question page selections
                  </h3>
                  <div className="mt-1">
                    <PageSelectionThumbEditor
                      items={v.selections ?? EMPTY_SELECTIONS}
                      pageCount={v.page_count ?? 0}
                      editable
                      pdfUrl={submissionFileUrl(courseId, v.files[0].id)}
                      onSaveAll={async (changes) => {
                        // The API persists one question per PUT; fan out
                        // in order and keep the freshest selections.
                        let selections = v.selections ?? EMPTY_SELECTIONS;
                        for (const change of changes) {
                          const doc = await putPdfVersionSelection(
                            courseId,
                            pid,
                            sid,
                            v.id,
                            change.question_id,
                            change.pages,
                          );
                          selections = doc.selections;
                        }
                        // Keep the embedded per-version selections in sync
                        // so a later reload cannot resync the editor to
                        // stale data.
                        setSubmission((prev) =>
                          prev === null
                            ? prev
                            : {
                                ...prev,
                                versions: prev.versions.map((ver) =>
                                  ver.id === v.id
                                    ? { ...ver, selections }
                                    : ver,
                                ),
                              },
                        );
                        return selections;
                      }}
                    />
                  </div>
                </div>
              ) : null}
            </li>
          ))}
        </ol>
      )}

      {viewing ? (
        <PdfViewerDialog
          url={submissionFileUrl(courseId, viewing.id)}
          pageCount={viewing.page_count ?? undefined}
          label={`${submission.display_name} — attempt file ${viewing.filename}`}
          onClose={() => setViewing(null)}
        />
      ) : null}
    </div>
  );
}
