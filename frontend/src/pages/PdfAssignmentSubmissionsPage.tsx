import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getPdfAssignmentByAssignmentId,
  listPdfAssignmentSubmissions,
  submitPdfAssignmentOnBehalf,
  type PdfAssignment,
  type StaffSubmissionListItem,
} from "../api/client";
import { InlineRouterLink } from "../components/InlineLink";
import { OnBehalfSubmitDialog } from "../components/OnBehalfSubmitDialog";
import { PdfAssignmentGroupsPanel } from "../components/PdfAssignmentGroupsPanel";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ScrollRegion } from "../components/ScrollRegion";
import { MATRIX_PAGE_SIZE, MatrixPagination, totalMatrixPages } from "../components/MatrixPagination";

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

const SUBJECT_FILTERS = [
  { value: "all", label: "Individuals and groups" },
  { value: "individual", label: "Individuals" },
  { value: "group", label: "Groups" },
];

export function PdfAssignmentSubmissionsPage() {
  usePageTitle("Submissions");
  const { courseId: courseIdParam, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const aid = Number(assignmentId ?? "");
  const navigate = useNavigate();

  const [pdf, setPdf] = useState<PdfAssignment | null>(null);
  const [submissions, setSubmissions] = useState<StaffSubmissionListItem[] | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [isStaff, setIsStaff] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [behalfOpen, setBehalfOpen] = useState(false);
  const [behalfBusy, setBehalfBusy] = useState(false);
  const [behalfError, setBehalfError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [subjectFilter, setSubjectFilter] = useState("all");
  const [stateFilter, setStateFilter] = useState("all");
  const [page, setPage] = useState(1);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(aid)) return;
    try {
      const [p, c] = await Promise.all([
        getPdfAssignmentByAssignmentId(courseId, aid),
        getCourse(courseId),
      ]);
      const s = await listPdfAssignmentSubmissions(courseId, p.id);
      setPdf(p);
      setSubmissions(s);
      setLmsTimeZone(c.lms_time_zone ?? null);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load submissions."));
    }
  }, [courseId, aid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function handleOnBehalf(values: {
    file: File;
    enrollmentId: number;
    applyLatePenalty: boolean;
  }) {
    if (!pdf) return;
    setBehalfBusy(true);
    setBehalfError(null);
    try {
      const doc = await submitPdfAssignmentOnBehalf(
        courseId,
        pdf.id,
        values.file,
        values.enrollmentId,
        values.applyLatePenalty,
      );
      navigate(
        `/courses/${courseId}/assignments/${aid}/submissions/${doc.id}`,
      );
    } catch (e) {
      setBehalfError(e);
    } finally {
      setBehalfBusy(false);
    }
  }


  const stateOptions = useMemo(
    () => [...new Set((submissions ?? []).map((s) => s.state))].sort(),
    [submissions],
  );
  const filteredSubmissions = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    return (submissions ?? []).filter((submission) => {
      if (subjectFilter !== "all" && submission.subject.kind !== subjectFilter) return false;
      if (stateFilter !== "all" && submission.state !== stateFilter) return false;
      return !normalizedQuery || submission.display_name.toLowerCase().includes(normalizedQuery);
    });
  }, [query, stateFilter, subjectFilter, submissions]);
  const currentPage = Math.min(page, totalMatrixPages(filteredSubmissions.length));
  const pageRows = filteredSubmissions.slice((currentPage - 1) * MATRIX_PAGE_SIZE, currentPage * MATRIX_PAGE_SIZE);

  function updateTableFilters(action: () => void) {
    action();
    setPage(1);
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
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold text-slate-900">Submissions</h1>
            <HelpLink {...STAFF_HELP.pdfSubmissions} />
          </div>
          {isStaff && (
            <Button
              variant="secondary"
              size="md"
              type="button"
              onClick={() => {
                setBehalfError(null);
                setBehalfOpen(true);
              }}
            >
              Submit on behalf of a student
            </Button>
          )}
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Every submission subject: individual learners and shared groups. The
          newest attempt is the one that gets graded.
        </p>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      {isStaff && pdf.group_submissions ? (
        <section
          aria-labelledby="pdf-groups-heading"
          className="rounded-lg border border-slate-200 bg-white p-6"
        >
          <h2 id="pdf-groups-heading" className="text-lg font-semibold">
            Groups
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Max group size {pdf.group_max_size ?? "—"}. Group members share
            submissions and the exported grade.
          </p>
          <PdfAssignmentGroupsPanel
            courseId={courseId}
            pdfId={pdf.id}
            maxSize={pdf.group_max_size}
            onChanged={() => void load()}
          />
        </section>
      ) : null}

      {submissions.length === 0 ? (
        <EmptyState
          title="No submissions yet"
          description="Submissions appear here once learners upload a PDF."
        />
      ) : (
        <>
          <div className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4">
            <label className="text-sm">
              <span className="font-medium text-slate-700">Search student or group</span>
              <input
                type="search"
                className="mt-1 block w-56 max-w-full rounded border border-slate-300 px-2 py-1"
                value={query}
                onChange={(e) => updateTableFilters(() => setQuery(e.target.value))}
              />
            </label>
            <label className="text-sm">
              <span className="font-medium text-slate-700">Subject</span>
              <select
                className="mt-1 block rounded border border-slate-300 px-2 py-1"
                value={subjectFilter}
                onChange={(e) => updateTableFilters(() => setSubjectFilter(e.target.value))}
              >
                {SUBJECT_FILTERS.map((filter) => (
                  <option key={filter.value} value={filter.value}>{filter.label}</option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="font-medium text-slate-700">State</span>
              <select
                className="mt-1 block rounded border border-slate-300 px-2 py-1"
                value={stateFilter}
                onChange={(e) => updateTableFilters(() => setStateFilter(e.target.value))}
              >
                <option value="all">Any state</option>
                {stateOptions.map((state) => (
                  <option key={state} value={state}>{state.replaceAll("_", " ")}</option>
                ))}
              </select>
            </label>
            <p role="status" className="pb-1 text-sm text-slate-600">
              Showing {filteredSubmissions.length} of {submissions.length} subjects.
            </p>
          </div>
          {filteredSubmissions.length === 0 ? (
            <EmptyState
              title="No submissions match"
              description="Adjust the search or filters to see submission subjects."
            />
          ) : (
            <>
              <ScrollRegion label="Submissions table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Student / group
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Subject
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  State
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Attempts
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Last attempt
                </th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((s) => (
                <tr key={s.id} className="border-b border-slate-100 last:border-0">
                  <th scope="row" className="px-3 py-2 text-left font-normal">
                    <InlineRouterLink
                      to={`/courses/${courseId}/assignments/${aid}/submissions/${s.id}`}
                    >
                      {s.display_name}
                    </InlineRouterLink>
                  </th>
                  <td className="px-3 py-2 text-slate-600">{subjectKind(s.subject)}</td>
                  <td className="px-3 py-2 text-slate-600">{s.state}</td>
                  <td className="px-3 py-2">{s.attempt_count}</td>
                  <td className="px-3 py-2 text-slate-600">
                    {s.last_attempt_at
                      ? formatDateTimeInTimeZone(s.last_attempt_at, lmsTimeZone)
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
              </ScrollRegion>
              <div className="mt-3">
                <MatrixPagination
                  page={currentPage}
                  count={filteredSubmissions.length}
                  itemLabel="subjects"
                  onPageChange={setPage}
                />
              </div>
            </>
          )}
        </>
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
