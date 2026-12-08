import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getGradeRelease,
  getPdfAssignment,
  listPdfAssignmentSubmissions,
  releaseExamGrades,
  submitPdfAssignmentOnBehalf,
  type GradeRelease,
  type PdfAssignment,
  type StaffSubmissionListItem,
} from "../api/client";
import { OnBehalfSubmitDialog } from "../components/OnBehalfSubmitDialog";
import { PdfRegradeRequestsPanel } from "../components/PdfRegradeRequestsPanel";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";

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

function subjectKind(subject: { [key: string]: unknown }): string {
  return subject.kind === "group" ? "Group" : "Individual";
}

export function PdfAssignmentSubmissionsPage() {
  usePageTitle("Submissions");
  const { courseId: courseIdParam, pdfId } = useParams<{
    courseId: string;
    pdfId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(pdfId ?? "");
  const navigate = useNavigate();

  const [pdf, setPdf] = useState<PdfAssignment | null>(null);
  const [submissions, setSubmissions] = useState<StaffSubmissionListItem[] | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [isStaff, setIsStaff] = useState(false);
  const [release, setRelease] = useState<GradeRelease | null>(null);
  const [releaseBusy, setReleaseBusy] = useState(false);
  const [releaseError, setReleaseError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [behalfOpen, setBehalfOpen] = useState(false);
  const [behalfBusy, setBehalfBusy] = useState(false);
  const [behalfError, setBehalfError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [p, s, c] = await Promise.all([
        getPdfAssignment(courseId, pid),
        listPdfAssignmentSubmissions(courseId, pid),
        getCourse(courseId),
      ]);
      setPdf(p);
      setSubmissions(s);
      setLmsTimeZone(c.lms_time_zone ?? null);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      // The release endpoint is assignment-scoped and dispatches on
      // kind server-side (ADR 0115); pdf_id identifies this profile.
      // Auxiliary fetch — a failure hides the control, not the page.
      getGradeRelease(courseId, p.assignment_id)
        .then(setRelease)
        .catch(() => setRelease(null));
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load submissions."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function handleReleaseGrades() {
    if (!pdf || releaseBusy) return;
    setReleaseBusy(true);
    setReleaseError(null);
    try {
      setRelease(await releaseExamGrades(courseId, pdf.assignment_id));
    } catch (e) {
      setReleaseError(errorDetail(e, "Release failed."));
    } finally {
      setReleaseBusy(false);
    }
  }

  async function handleOnBehalf(values: {
    file: File;
    enrollmentId: number;
    applyLatePenalty: boolean;
  }) {
    setBehalfBusy(true);
    setBehalfError(null);
    try {
      const doc = await submitPdfAssignmentOnBehalf(
        courseId,
        pid,
        values.file,
        values.enrollmentId,
        values.applyLatePenalty,
      );
      navigate(
        `/courses/${courseId}/pdf-assignments/${pid}/submissions/${doc.id}`,
      );
    } catch (e) {
      setBehalfError(errorDetail(e, "Submission failed."));
    } finally {
      setBehalfBusy(false);
    }
  }

  if (error && (!pdf || !submissions)) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!pdf || !submissions) {
    return <LoadingState label="Loading submissions…" />;
  }

  const penaltyConfigured =
    pdf.allow_late_submissions &&
    !!pdf.late_penalty &&
    typeof pdf.late_penalty === "object" &&
    (pdf.late_penalty as Record<string, unknown>).preset !== "none" &&
    (pdf.late_penalty as Record<string, unknown>).preset !== undefined;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-900">
          Submissions — {pdf.assignment_name}
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          Every submission subject: individual learners and shared groups. The
          newest attempt is the one that gets graded.
        </p>
        {isStaff && (
          <button
            type="button"
            onClick={() => {
              setBehalfError(null);
              setBehalfOpen(true);
            }}
            className="mt-3 rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Submit on behalf of a student
          </button>
        )}
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {/* Learner grade release (ADR 0115): a separate, permanent
          control — independent of LMS export — that exposes each
          learner's own per-question results, rubric selections, and
          feedback on the learner assignment page. */}
      {release !== null && release.supported !== false && (
        <section
          aria-labelledby="pdf-release-heading"
          className="rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2
            id="pdf-release-heading"
            className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500"
          >
            Learner grade release
          </h2>
          {release.released ? (
            <p className="text-sm text-slate-700">
              <span className="rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 text-xs text-emerald-800">
                Released to learners
              </span>{" "}
              {release.released_at
                ? `on ${new Date(release.released_at).toLocaleString()}`
                : ""}
              {release.released_by_email
                ? ` by ${release.released_by_email}`
                : ""}
              . Grades cannot be un-released.
            </p>
          ) : (
            <>
              <p className="text-sm text-slate-700">
                Releasing makes each learner's own per-question scores,
                applied rubric items, and comments visible on their
                assignment page, and opens regrade requests. This does not
                send anything to the LMS and cannot be undone.
              </p>
              {isStaff && (
                <button
                  type="button"
                  onClick={() => void handleReleaseGrades()}
                  disabled={releaseBusy}
                  className="mt-2 rounded border border-sky-600 bg-sky-600 px-3 py-1 text-sm text-white hover:bg-sky-700 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-sky-600"
                >
                  {releaseBusy ? "Releasing…" : "Release grades to learners"}
                </button>
              )}
            </>
          )}
          {releaseError && (
            <p role="alert" className="mt-2 text-sm text-red-700">
              {releaseError}
            </p>
          )}
        </section>
      )}

      {/* Learner regrade requests (ADR 0115): course members work the
          dispute queue here — resolution re-saves through the same
          grading path as the workspace. */}
      <section
        aria-labelledby="pdf-regrade-requests-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <div className="flex items-center gap-2">
          <h2
            id="pdf-regrade-requests-heading"
            className="text-sm font-semibold text-slate-800"
          >
            Regrade requests
          </h2>
        </div>
        <PdfRegradeRequestsPanel
          courseId={courseId}
          pdfId={pid}
          assignmentId={pdf.assignment_id}
        />
      </section>

      {submissions.length === 0 ? (
        <EmptyState
          title="No submissions yet"
          description="Submissions appear here once learners upload a PDF."
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Student / group
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Subject
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  State
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Attempts
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Last attempt
                </th>
              </tr>
            </thead>
            <tbody>
              {submissions.map((s) => (
                <tr key={s.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-3">
                    <Link
                      to={`/courses/${courseId}/pdf-assignments/${pdf.id}/submissions/${s.id}`}
                      className="text-sky-700 hover:underline"
                    >
                      {s.display_name}
                    </Link>
                  </td>
                  <td className="px-4 py-3 text-slate-600">{subjectKind(s.subject)}</td>
                  <td className="px-4 py-3 text-slate-600">{s.state}</td>
                  <td className="px-4 py-3">{s.attempt_count}</td>
                  <td className="px-4 py-3 text-slate-600">
                    {s.last_attempt_at
                      ? formatDateTimeInTimeZone(s.last_attempt_at, lmsTimeZone)
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <OnBehalfSubmitDialog
        courseId={courseId}
        open={behalfOpen}
        title="Submit on behalf of a student"
        helpText="Upload a PDF as this student's submission. It is graded exactly like a student upload and is marked as staff-submitted."
        accept="application/pdf,.pdf"
        showPenaltyOption={penaltyConfigured}
        busy={behalfBusy}
        error={behalfError}
        onSubmit={(v) => void handleOnBehalf(v)}
        onClose={() => setBehalfOpen(false)}
      />
    </div>
  );
}
