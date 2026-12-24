import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/Button";
import { useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getPdfAssignmentByAssignmentId,
  getPdfAssignmentSubmission,
  putPdfVersionSelection,
  submissionFileUrl,
  type PdfAssignment,
  type SelectionItem,
  type SubmissionDocument,
  type SubmissionVersionFile,
} from "../api/client";
import { PageSelectionThumbEditor } from "../components/PageSelectionThumbEditor";
import { StaffFileTranscript } from "../components/StaffFileTranscript";
import { PdfViewerDialog } from "../components/PdfViewerDialog";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { formatAttempts } from "../lib/points";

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
  const { courseId: courseIdParam, assignmentId, submissionId } = useParams<{
    courseId: string;
    assignmentId: string;
    submissionId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const aid = Number(assignmentId ?? "");
  const sid = Number(submissionId ?? "");

  const [pdf, setPdf] = useState<PdfAssignment | null>(null);
  const [submission, setSubmission] = useState<SubmissionDocument | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [viewing, setViewing] = useState<SubmissionVersionFile | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(aid) || Number.isNaN(sid)) return;
    try {
      const [p, c] = await Promise.all([
        getPdfAssignmentByAssignmentId(courseId, aid),
        getCourse(courseId),
      ]);
      const s = await getPdfAssignmentSubmission(courseId, p.id, sid);
      setPdf(p);
      setSubmission(s);
      setLmsTimeZone(c.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load submission."));
    }
  }, [courseId, aid, sid]);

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
      <div>
        <p className="text-sm font-medium text-slate-600">{pdf.assignment_name}</p>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="mt-1 text-2xl font-semibold text-slate-900">
            {submission.display_name}
          </h1>
          <HelpLink {...STAFF_HELP.pdfPageSelections} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          State: {submission.state} · {formatAttempts(submission.attempt_count)}
        </p>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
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
                        Selected for grade
                      </span>
                    ) : null}
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-600">
                    {v.submitted_at
                      ? formatDateTimeInTimeZone(v.submitted_at, lmsTimeZone)
                      : "—"}
                    {v.page_count !== null ? ` · ${v.page_count} pages` : ""}
                  </p>
                </div>
              </div>
              <ul className="mt-2 space-y-2">
                {v.files.map((f) => (
                  <li key={f.id} className="text-sm">
                    <div className="flex items-center gap-3">
                      <Button variant="text" size="sm"
                        type="button"
                        onClick={() => setViewing(f)}
                      >
                        {f.filename}
                      </Button>
                      <span className="text-xs text-slate-600">
                        {(f.size_bytes / 1024).toFixed(1)} KB
                        {f.page_count !== null ? ` · ${f.page_count} pages` : ""}
                      </span>
                    </div>
                    <div className="mt-1">
                      <StaffFileTranscript
                        courseId={courseId}
                        fileId={f.id}
                        headingLevel="h3"
                        lazy
                      />
                    </div>
                  </li>
                ))}
              </ul>
              {v.files.length > 0 && pdf.submission_format !== "fixed" ? (
                <div className="mt-3">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                    Question page selections
                  </h3>
                  <div className="mt-1">
                    <PageSelectionThumbEditor
                      items={v.selections ?? EMPTY_SELECTIONS}
                      pageCount={v.page_count ?? 0}
                      editable
                      wholeDocumentClickBehavior="exclude"
                      pdfUrl={submissionFileUrl(courseId, v.files[0].id)}
                      onSaveAll={async (changes) => {
                        // The API persists one question per PUT; fan out
                        // in order and keep the freshest selections.
                        let selections = v.selections ?? EMPTY_SELECTIONS;
                        for (const change of changes) {
                          const doc = await putPdfVersionSelection(
                            courseId,
                            pdf.id,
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
