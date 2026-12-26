import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { InlineRouterLink } from "../components/InlineLink";

import {
  ApiError,
  getProjectGradingMatrix,
  type ProjectGradingMatrix,
  type ProjectMatrixManualCell,
  type ProjectMatrixRow,
  type ProjectMatrixTestCell,
} from "../api/client";
import { MatrixPagination, MATRIX_PAGE_SIZE, totalMatrixPages } from "../components/MatrixPagination";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { formatPoints } from "../lib/points";
import { ScrollRegion } from "../components/ScrollRegion";

function errorDetail(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

const STATE_FILTERS = [
  { value: "all", label: "All submissions" },
  { value: "submitted", label: "Submitted" },
  { value: "missing", label: "Missing" },
];

const RESULT_FILTERS = [
  { value: "all", label: "Any grading state" },
  { value: "needs_manual", label: "Needs manual grading" },
  { value: "complete", label: "Fully graded" },
  { value: "regrade_pending", label: "Regrade pending" },
];

function manualCellClass(cell: ProjectMatrixManualCell | undefined): string {
  if (!cell) return "text-slate-600";
  switch (cell.state) {
    case "graded":
      return "bg-sky-100 text-sky-900";
    case "ungraded":
      return "bg-red-100 text-red-900";
    case "needs_regrade":
      return "bg-amber-100 text-amber-900";
    case "regrade_pending":
      return "bg-amber-50 text-amber-800";
    default:
      return "text-slate-600";
  }
}

function manualCellLabel(cell: ProjectMatrixManualCell | undefined): string {
  if (!cell || cell.state === "missing") return "—";
  if (cell.state === "graded") return cell.score ?? "—";
  if (cell.state === "needs_regrade") return "Regrade";
  if (cell.state === "regrade_pending") return "Pending";
  return "Ungraded";
}

function testCellClass(cell: ProjectMatrixTestCell | undefined): string {
  if (!cell) return "text-slate-600";
  if (cell.status === "passed") return "bg-emerald-100 text-emerald-900";
  if (cell.status === "failed") return "bg-red-100 text-red-900";
  if (cell.status === "error") return "bg-amber-100 text-amber-900";
  if (cell.state === "regrade_pending") return "bg-amber-50 text-amber-800";
  return "text-slate-600";
}

function testCellLabel(cell: ProjectMatrixTestCell | undefined): string {
  if (!cell || cell.state === "missing") return "—";
  if (cell.state === "regrade_pending") return "Pending";
  if (cell.state === "ungraded") return "No run";
  return cell.score ?? "0.00";
}

function attemptHref(courseId: string, projectId: number, row: ProjectMatrixRow): string {
  return `/courses/${courseId}/code-projects/${projectId}/submissions/${row.selected_attempt_id}`;
}

function manualHref(
  courseId: string,
  projectId: number,
  row: ProjectMatrixRow,
  criterionKey: string,
): string {
  return `/courses/${courseId}/code-projects/${projectId}/grading/criteria/${criterionKey}/attempts/${row.selected_attempt_id}`;
}

function needsManual(row: ProjectMatrixRow): boolean {
  return row.manual_cells.some((c) => c.state === "ungraded" || c.state === "needs_regrade");
}

export function CodeProjectGradingPage() {
  usePageTitle("Project grading");
  const { courseId: courseIdParam, projectId } = useParams<{
    courseId: string;
    projectId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(projectId ?? "");
  const [searchParams, setSearchParams] = useSearchParams();
  const state = searchParams.get("state") ?? "all";
  const resultStatus = searchParams.get("result_status") ?? "all";
  const page = Math.max(1, Number(searchParams.get("page") ?? "1") || 1);

  const [matrix, setMatrix] = useState<ProjectGradingMatrix | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      setMatrix(await getProjectGradingMatrix(courseId, pid));
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load the grading matrix."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const rows = useMemo(() => {
    const all = matrix?.rows ?? [];
    const stateFiltered = all.filter((row) => {
      if (state === "submitted") return row.state !== "missing" && row.selected_attempt_id != null;
      if (state === "missing") return row.state === "missing";
      return true;
    });
    return stateFiltered.filter((row) => {
      if (resultStatus === "needs_manual") return needsManual(row);
      if (resultStatus === "complete") return row.state === "complete";
      if (resultStatus === "regrade_pending") return row.state === "regrade_pending";
      return true;
    });
  }, [matrix, state, resultStatus]);

  const currentPage = Math.min(page, totalMatrixPages(rows.length));
  const pageRows = rows.slice(
    (currentPage - 1) * MATRIX_PAGE_SIZE,
    currentPage * MATRIX_PAGE_SIZE,
  );

  const manualProgress = useMemo(() => {
    const progress = new Map<string, { graded: number; total: number }>();
    for (const criterion of matrix?.criteria ?? []) {
      progress.set(criterion.criterion_key, { graded: 0, total: 0 });
    }
    for (const row of matrix?.rows ?? []) {
      if (!row.selected_attempt_id) continue;
      for (const cell of row.manual_cells) {
        const item = progress.get(cell.criterion_key);
        if (!item) continue;
        item.total += 1;
        if (cell.state === "graded") item.graded += 1;
      }
    }
    return progress;
  }, [matrix]);

  if (error && !matrix) return <ErrorState detail={error} onRetry={() => void load()} />;
  if (!matrix) return <LoadingState label="Loading grading matrix…" />;

  const summary = matrix.summary as Record<string, unknown>;
  const num = (key: string) => Number(summary[key] ?? 0);
  const updateParams = (patch: Record<string, string>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(patch)) {
      if (value === "all" || value === "1") next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next);
  };

  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold text-slate-900">Grading</h1>
          <HelpLink {...STAFF_HELP.projectGrading} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {num("complete")} fully graded · {num("incomplete")} incomplete ·{" "}
          {num("missing")} missing · {num("regrade_pending")} regrade pending ·{" "}
          {matrix.tests.length} automated test{matrix.tests.length === 1 ? "" : "s"} ·{" "}
          {matrix.criteria.length} manual entr{matrix.criteria.length === 1 ? "y" : "ies"}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          Select a student or automated cell to view the whole project. Select a
          manual-entry cell to grade that entry one student at a time.
        </p>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="font-medium text-slate-700">Submission state</span>
          <select
            className="mt-1 block rounded border border-slate-300 px-2 py-1"
            value={state}
            onChange={(e) => updateParams({ state: e.target.value, page: "1" })}
          >
            {STATE_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="font-medium text-slate-700">Grading state</span>
          <select
            className="mt-1 block rounded border border-slate-300 px-2 py-1"
            value={resultStatus}
            onChange={(e) => updateParams({ result_status: e.target.value, page: "1" })}
          >
            {RESULT_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {!matrix.version ? (
        <EmptyState
          title="No published version"
          description="Publish the project before grading submissions."
        />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No students match"
          description="Adjust the filter or wait for submissions to arrive."
        />
      ) : (
        <ScrollRegion label="Code project submissions table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold min-w-44">
                  Student
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Automated
                </th>
                {matrix.tests.map((test) => (
                  <th key={test.test_ref} scope="col" className="px-3 py-2 text-left font-semibold">
                    <span className="block max-w-32 break-words" title={test.name}>
                      {test.name}
                    </span>
                    <span className="text-xs font-normal text-slate-600">
                      {formatPoints(test.points)}
                    </span>
                  </th>
                ))}
                {matrix.criteria.map((criterion) => {
                  const progress = manualProgress.get(criterion.criterion_key);
                  const pct = progress?.total
                    ? (progress.graded / progress.total) * 100
                    : 0;
                  return (
                    <th
                      key={criterion.criterion_key}
                      scope="col"
                      className="px-3 py-2 text-left font-semibold border-l border-slate-200"
                    >
                      <span className="block max-w-32 break-words" title={criterion.name}>
                        {criterion.name}
                      </span>
                      <span className="mt-1 flex items-center gap-1">
                        <span
                          role="progressbar"
                          aria-label={`${criterion.name} graded progress`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.round(pct)}
                          title={
                            progress
                              ? `${progress.graded}/${progress.total} manual entries graded`
                              : "Progress unavailable"
                          }
                          className="block h-1.5 min-w-8 flex-1 overflow-hidden rounded bg-slate-200"
                        >
                          <span
                            className="block h-full rounded bg-sky-700"
                            style={{ width: `${pct}%` }}
                          />
                        </span>
                        <span className="text-[10px] font-normal tabular-nums text-slate-600">
                          {progress ? `${progress.graded}/${progress.total}` : "—"}
                        </span>
                      </span>
                    </th>
                  );
                })}
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Total
                </th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((row) => {
                const testCells = new Map(row.test_cells.map((c) => [c.test_ref, c]));
                const manualCells = new Map(
                  row.manual_cells.map((c) => [c.criterion_key, c]),
                );
                const wholeProject = row.selected_attempt_id
                  ? attemptHref(courseId, pid, row)
                  : null;
                return (
                  <tr key={row.enrollment_id} className="border-b border-slate-100 align-top last:border-0">
                    <th scope="row" className="px-3 py-2 text-left font-normal">
                      {wholeProject ? (
                        <InlineRouterLink to={wholeProject} className="font-medium">
                          {row.student_name}
                        </InlineRouterLink>
                      ) : (
                        <span className="font-medium text-slate-700">{row.student_name}</span>
                      )}
                      <div className="text-xs text-slate-600">
                        {row.state.replaceAll("_", " ")}
                        {row.group_id !== null ? ` · group #${row.group_id}` : ""}
                        {row.attempt_number ? ` · attempt ${row.attempt_number}` : ""}
                      </div>
                    </th>
                    <td className="px-3 py-2 tabular-nums">
                      {row.automated_total !== null ? formatPoints(row.automated_total) : "—"}
                    </td>
                    {matrix.tests.map((test) => {
                      const cell = testCells.get(test.test_ref);
                      const label = testCellLabel(cell);
                      return (
                        <td key={test.test_ref} className="px-3 py-2 align-middle">
                          {wholeProject ? (
                            <Link
                              to={wholeProject}
                              className={`inline-block rounded px-2 py-0.5 text-xs font-medium underline underline-offset-2 ${testCellClass(cell)}`}
                              aria-label={`Grade ${row.student_name}, ${test.name} — currently ${label}`}
                            >
                              {label}
                            </Link>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>
                      );
                    })}
                    {matrix.criteria.map((criterion) => {
                      const cell = manualCells.get(criterion.criterion_key);
                      const label = manualCellLabel(cell);
                      return (
                        <td
                          key={criterion.criterion_key}
                          className="px-3 py-2 border-l border-slate-100 align-middle"
                        >
                          {row.selected_attempt_id && cell && cell.state !== "missing" ? (
                            <Link
                              to={manualHref(courseId, pid, row, criterion.criterion_key)}
                              className={`inline-block rounded px-2 py-0.5 text-xs font-medium underline underline-offset-2 ${manualCellClass(cell)}`}
                              aria-label={`Grade ${row.student_name}, ${criterion.name} — currently ${label}`}
                            >
                              {label}
                            </Link>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>
                      );
                    })}
                    <td className="px-3 py-2 tabular-nums">
                      {row.adjusted_total !== null ? formatPoints(row.adjusted_total) : row.combined_total !== null ? formatPoints(row.combined_total) : "—"}
                      {row.complete ? null : row.selected_attempt_id ? (
                        <span className="ml-1 text-xs text-amber-700">incomplete</span>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollRegion>
      )}

      <MatrixPagination
        page={currentPage}
        count={rows.length}
        itemLabel="submissions"
        focusOnPageChange={false}
        onPageChange={(nextPage) => updateParams({ page: String(nextPage) })}
      />
    </div>
  );
}
