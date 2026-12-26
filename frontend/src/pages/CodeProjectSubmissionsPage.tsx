import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  ApiError,
  getCodeProject,
  getCourse,
  listProjectAttempts,
  submitProjectOnBehalf,
  type CodeProject,
  type StaffAttempt,
} from "../api/client";
import { InlineRouterLink } from "../components/InlineLink";
import { OnBehalfSubmitDialog } from "../components/OnBehalfSubmitDialog";
import { ProjectGroupsPanel } from "../components/ProjectGroupsPanel";
import { AttemptStateBadge } from "../components/StatusBadge";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { formatPoints } from "../lib/points";
import { formatDateTimeInTimeZone, formatLocalDateTime } from "../lib/timezone";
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


function attemptStateLabel(attempt: StaffAttempt): string {
  if (attempt.state === "failed" && attempt.failure_kind) {
    return `failed (${attempt.failure_kind.replaceAll("_", " ")})`;
  }
  return attempt.state;
}

function manualGradingNeeded(attempt: StaffAttempt): boolean {
  return attempt.selected_for_grade && attempt.manual_complete === false;
}

function gradingStateLabel(attempt: StaffAttempt): string {
  const manualIncomplete = attempt.manual_complete === false;
  const manualNeeded = manualGradingNeeded(attempt);
  if (attempt.grading_state === "automated_pending") {
    const automated = attempt.needs_regrade ? "Regrade pending" : "Automated results incomplete";
    if (manualNeeded) return `${automated}; manual grading also needed`;
    return manualIncomplete ? `${automated}; manual component also incomplete` : automated;
  }
  if (manualNeeded) return "Manual grading needed";
  if (manualIncomplete) return "Manual component incomplete (not selected)";
  if (attempt.grading_state === "graded") return "Fully graded";
  return attempt.state === "completed" ? "Not gradable" : "No gradable result";
}

function totalText(value: string | null): string {
  return value === null ? "—" : formatPoints(value);
}

const PROCESSING_FILTERS = [
  { value: "all", label: "Any processing state" },
  { value: "pending", label: "Pending" },
  { value: "failed", label: "Failed" },
  { value: "completed", label: "Completed" },
  { value: "cancelled", label: "Cancelled" },
];

const GRADING_FILTERS = [
  { value: "all", label: "Any grading state" },
  { value: "selected_manual_needed", label: "Selected: manual grading needed" },
  { value: "automated_pending", label: "Automated/regrade pending" },
  { value: "graded", label: "Fully graded" },
  { value: "not_gradable", label: "Not gradable" },
];

export function CodeProjectSubmissionsPage() {
  usePageTitle("Project submissions");
  const { courseId, projectId } = useParams<{ courseId: string; projectId: string }>();
  const pid = projectId ? Number(projectId) : NaN;
  const navigate = useNavigate();

  const [role, setRole] = useState<string | null>(null);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [project, setProject] = useState<CodeProject | null>(null);
  const [attempts, setAttempts] = useState<StaffAttempt[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [behalfOpen, setBehalfOpen] = useState(false);
  const [behalfBusy, setBehalfBusy] = useState(false);
  const [behalfError, setBehalfError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [processingFilter, setProcessingFilter] = useState("all");
  const [gradingFilter, setGradingFilter] = useState("all");
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [attemptPage, setAttemptPage] = useState(1);

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid)) return;
    try {
      const [course, proj, att] = await Promise.all([
        getCourse(courseId),
        getCodeProject(courseId, pid),
        listProjectAttempts(courseId, pid),
      ]);
      setRole(course.role);
      setTimeZone(course.lms_time_zone ?? null);
      setProject(proj);
      setAttempts(att);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load submissions."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const filteredAttempts = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    return (attempts ?? []).filter((attempt) => {
      if (processingFilter !== "all" && attempt.state !== processingFilter) return false;
      if (selectedOnly && !attempt.selected_for_grade) return false;
      if (
        gradingFilter !== "all" &&
        (gradingFilter === "selected_manual_needed"
          ? !manualGradingNeeded(attempt)
          : attempt.grading_state !== gradingFilter)
      ) {
        return false;
      }
      if (!normalizedQuery) return true;
      const groupNames = (attempt.group?.members ?? []).map((m) => m.name).join(" ");
      return `${attempt.student_name} ${groupNames}`.toLowerCase().includes(normalizedQuery);
    });
  }, [attempts, gradingFilter, processingFilter, query, selectedOnly]);

  const currentAttemptPage = Math.min(attemptPage, totalMatrixPages(filteredAttempts.length));
  const pageAttempts = filteredAttempts.slice(
    (currentAttemptPage - 1) * MATRIX_PAGE_SIZE,
    currentAttemptPage * MATRIX_PAGE_SIZE,
  );

  function updateAttemptFilters(action: () => void) {
    action();
    setAttemptPage(1);
  }

  const hasActiveAttempts = (attempts ?? []).some((a) => a.state === "pending");
  useEffect(() => {
    if (!hasActiveAttempts) return;
    const timer = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(timer);
  }, [hasActiveAttempts, load]);

  if (error && !project) return <ErrorState detail={error} onRetry={() => void load()} />;
  if (!project || !attempts) return <LoadingState label="Loading submissions…" />;

  const isStaff = role === "instructor" || role === "ta";
  const penaltyConfigured =
    !!project.allow_late_submissions &&
    !!project.late_penalty &&
    typeof project.late_penalty === "object" &&
    (project.late_penalty as Record<string, unknown>).preset !== "none" &&
    (project.late_penalty as Record<string, unknown>).preset !== undefined;

  async function handleOnBehalf(values: {
    file: File;
    enrollmentId: number;
    applyLatePenalty: boolean;
    requirements?: string;
  }) {
    setBehalfBusy(true);
    setBehalfError(null);
    try {
      const attempt = await submitProjectOnBehalf(
        courseId!,
        pid,
        values.file,
        values.enrollmentId,
        values.applyLatePenalty,
        values.requirements,
      );
      navigate(`/courses/${courseId}/code-projects/${pid}/submissions/${attempt.id}`);
    } catch (e) {
      setBehalfError(e);
    } finally {
      setBehalfBusy(false);
    }
  }

  return (
    <div className="space-y-8">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-bold">Submissions</h1>
            <HelpLink {...STAFF_HELP.projectSubmissions} />
          </div>
          {isStaff ? (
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
          ) : null}
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Inspect submission processing and manage groups here. Grade selected
          work from the Grading tab, then approve and export it from Review
          &amp; export.
        </p>
      </div>

      {project.group_submissions ? (
        <section
          aria-labelledby="groups-heading"
          className="rounded-lg border border-slate-200 bg-white p-6"
        >
          <h2 id="groups-heading" className="text-lg font-semibold">
            Groups
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Max group size {project.group_max_size ?? "—"}. Group members share
            submissions and the exported grade.
          </p>
          <ProjectGroupsPanel
            courseId={courseId!}
            projectId={pid}
            maxSize={project.group_max_size}
            onChanged={() => void load()}
          />
        </section>
      ) : null}

      <section
        aria-labelledby="attempts-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="attempts-heading" className="text-lg font-semibold">
              Attempts
            </h2>
            <p className="mt-1 text-sm text-slate-600" role="status" aria-live="polite">
              {`Showing ${filteredAttempts.length} of ${attempts.length} attempts. Totals use the current published version; a missing manual or automated result is never treated as zero.`}
            </p>
          </div>
          <div className="flex w-full flex-col gap-3 sm:w-auto sm:flex-row sm:flex-wrap sm:items-end">
            <label className="w-full text-sm sm:w-auto">
              <span className="font-medium text-slate-700">Search student or group</span>
              <input
                type="search"
                className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 sm:w-auto"
                value={query}
                onChange={(e) => updateAttemptFilters(() => setQuery(e.target.value))}
              />
            </label>
            <label className="w-full text-sm sm:w-auto">
              <span className="font-medium text-slate-700">Processing state</span>
              <select
                className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 sm:w-auto sm:max-w-xs"
                value={processingFilter}
                onChange={(e) => updateAttemptFilters(() => setProcessingFilter(e.target.value))}
              >
                {PROCESSING_FILTERS.map((filter) => (
                  <option key={filter.value} value={filter.value}>
                    {filter.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2 pb-1 text-sm font-medium text-slate-700">
              <input
                type="checkbox"
                checked={selectedOnly}
                onChange={(e) => updateAttemptFilters(() => setSelectedOnly(e.target.checked))}
              />
              Selected for grading only
            </label>
            <label className="w-full text-sm sm:w-auto">
              <span className="font-medium text-slate-700">Grading state</span>
              <select
                className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 sm:w-auto sm:max-w-xs"
                value={gradingFilter}
                onChange={(e) => updateAttemptFilters(() => setGradingFilter(e.target.value))}
              >
                {GRADING_FILTERS.map((filter) => (
                  <option key={filter.value} value={filter.value}>
                    {filter.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
        {attempts.length === 0 ? (
          <div className="mt-3">
            <EmptyState
              title="No submissions yet"
              description="Student code submissions will appear here once the project is published and students submit archives."
            />
          </div>
        ) : filteredAttempts.length === 0 ? (
          <div className="mt-3">
            <EmptyState
              title="No attempts match the filters"
              description="Adjust the search or filters to see retained attempt history. Attempts are never hidden destructively."
            />
          </div>
        ) : (
          <>
            <ScrollRegion label="Submissions table" className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">#</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Student</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">State</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Grading</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Automated</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Manual</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Combined</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Version</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Submitted</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Finished</th>
                </tr>
              </thead>
              <tbody>
                {pageAttempts.map((a) => (
                  <tr key={a.id} className="border-b border-slate-100">
                    <th scope="row" className="px-3 py-2 text-left font-normal">
                      <InlineRouterLink
                        to={`/courses/${courseId}/code-projects/${pid}/submissions/${a.id}`}
                        className="font-medium"
                        aria-label={`Attempt ${a.attempt_number} for ${a.student_name}`}
                      >
                        {a.attempt_number}
                      </InlineRouterLink>
                    </th>
                    <td className="px-3 py-2">
                      {a.student_name}
                      {a.submitted_by_email ? (
                        <span className="ml-1 text-xs text-slate-600">
                          ({a.submitted_by_email})
                        </span>
                      ) : null}
                      {a.submitted_on_behalf ? (
                        <span className="block text-xs font-medium text-slate-700">
                          Staff-submitted
                        </span>
                      ) : null}
                      {!a.consumes_attempt ? (
                        <span className="block text-xs text-slate-600">
                          Staff-retried: does not consume an attempt
                        </span>
                      ) : null}
                      {a.late_penalty_exempt ? (
                        <span className="block text-xs text-slate-600">Late penalty waived</span>
                      ) : null}
                      {a.group ? (
                        <span className="block text-xs text-slate-600">
                          Group: {a.group.members.map((m) => m.name).join(", ")}
                        </span>
                      ) : null}
                    </td>
                    <td className="px-3 py-2">
                      <AttemptStateBadge state={a.state}>
                        {attemptStateLabel(a)}
                      </AttemptStateBadge>
                    </td>
                    <td className="px-3 py-2">
                      {a.selected_for_grade ? (
                        <span className="inline-block rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-900">
                          Selected for grading
                        </span>
                      ) : (
                        <span className="text-xs text-slate-600">
                          {a.state === "completed" ? "Not selected" : "—"}
                        </span>
                      )}
                      <span className="mt-1 block text-xs text-slate-600">
                        {gradingStateLabel(a)}
                      </span>
                    </td>
                    <td className="px-3 py-2">{totalText(a.automated_total)}</td>
                    <td className="px-3 py-2">{totalText(a.manual_total)}</td>
                    <td className="px-3 py-2 font-medium">{totalText(a.combined_total)}</td>
                    <td className="px-3 py-2">v{a.project_version}</td>
                    <td className="px-3 py-2">{formatDateTimeInTimeZone(a.submitted_at, timeZone)}</td>
                    <td className="px-3 py-2">
                      {a.finished_at ? formatLocalDateTime(a.finished_at) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </ScrollRegion>
            <div className="mt-3">
              <MatrixPagination
                page={currentAttemptPage}
                count={filteredAttempts.length}
                itemLabel="attempts"
                onPageChange={setAttemptPage}
              />
            </div>
          </>
        )}
      </section>

      <OnBehalfSubmitDialog
        courseId={courseId!}
        open={behalfOpen}
        title="Submit on behalf of a student"
        helpText="Upload source as this student's submission. It runs the normal test pipeline and is marked as staff-submitted."
        accept=".zip,.py"
        showPenaltyOption={penaltyConfigured}
        showRequirements={project.allow_student_dependencies !== false}
        busy={behalfBusy}
        error={behalfError}
        onSubmit={(v) => void handleOnBehalf(v)}
        onClose={() => setBehalfOpen(false)}
      />
    </div>
  );
}
