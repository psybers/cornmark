import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { InlineRouterLink } from "../components/InlineLink";

import {
  acknowledgeAttempt,
  ApiError,
  getCourse,
  getGradingMatrix,
  getGradingProgress,
  getNextUngraded,
  reinstateSubmission,
  type GradingMatrix,
  type GradingProgress,
  type MatrixResultFilter,
  type MatrixRow,
  type MatrixSort,
  type MatrixStateFilter,
  type NextUngraded,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { MatrixPagination } from "../components/MatrixPagination";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import {
  sharedGradingPath,
  useSharedGradingRouteKind,
  type SharedGradingRouteKind,
} from "../lib/sharedGradingPaths";
import { Button } from "../components/Button";
import { ScrollRegion } from "../components/ScrollRegion";
import { StatusText } from "../components/StatusText";
import { formatCompactPointValue, formatCompactScoreOutOf } from "../lib/points";
import {
  ColumnSortArrow,
  StudentNameSortHeaderControls,
} from "../components/StudentNameSortControls";
import {
  parseStudentNameSort,
  studentNameDisplayValue,
  studentNameSortDescending,
  studentNameSortFormat,
  type StudentNameFormat,
  type StudentNameSort,
} from "../lib/studentNameSort";

function errorMessage(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

const STATE_FILTERS = [
  { value: "all", label: "All submissions" },
  { value: "submitted", label: "Submitted" },
  { value: "missing", label: "Missing" },
  { value: "excluded", label: "Excluded" },
  { value: "import_failed", label: "Import failed" },
  { value: "pending_replacement", label: "Pending replacement" },
];

const RESULT_FILTERS = [
  { value: "all", label: "Any grading state" },
  { value: "ungraded", label: "Has ungraded work" },
  { value: "graded", label: "Has graded" },
  { value: "complete", label: "Fully graded" },
];

const CONTROL_INPUT_CLASS =
  "mt-1.5 block h-9 w-full rounded-md border border-slate-300 bg-white px-3 text-sm text-slate-900";

const CELL_LABELS: Record<string, string> = {
  graded: "Graded",
  draft: "Draft",
  ungraded: "Ungraded",
  "n/a": "N/A",
};

// Light tints so the matrix scans at a glance: graded work blue,
// outstanding work red, anything else neutral.
const CELL_TINTS: Record<string, string> = {
  graded: "bg-sky-100 text-sky-900",
  ungraded: "bg-red-100 text-red-900",
};

function cellScoreText(
  cell: string | undefined,
  score: string | undefined,
  maxPoints: string | null,
): { visible: string; accessible: string } | null {
  const compactMax = maxPoints === null ? null : formatCompactPointValue(maxPoints);
  if (cell === "graded" && score !== undefined) {
    const earned = formatCompactPointValue(score);
    return {
      visible: formatCompactScoreOutOf(score, maxPoints),
      accessible:
        compactMax === null ? `score ${earned}` : `score ${earned} out of ${compactMax}`,
    };
  }
  if (cell === "ungraded" || cell === "draft") {
    return {
      visible: compactMax === null ? "-" : `-/${compactMax}`,
      accessible:
        compactMax === null ? "no score recorded" : `no score recorded out of ${compactMax}`,
    };
  }
  return null;
}

function parseMatrixSort(value: string | null): MatrixSort {
  if (value && /^(status|question_[1-9][0-9]{0,18})_(asc|desc)$/.test(value)) {
    return value as MatrixSort;
  }
  return parseStudentNameSort(value);
}

function isStatusSort(sort: MatrixSort): boolean {
  return sort === "status_asc" || sort === "status_desc";
}

function questionSortId(sort: MatrixSort): number | null {
  const match = /^question_([1-9][0-9]{0,18})_(asc|desc)$/.exec(sort);
  return match ? Number(match[1]) : null;
}

function matrixSortDirection(sort: MatrixSort): "ascending" | "descending" {
  return sort.endsWith("_desc") ? "descending" : "ascending";
}

function studentSortValue(sort: MatrixSort): StudentNameSort {
  return sort.startsWith("first_last") || sort.startsWith("last_first")
    ? (sort as StudentNameSort)
    : "first_last_asc";
}

function MatrixColumnSortButton({
  label,
  accessibleLabel,
  active,
  direction,
  onClick,
  className,
}: {
  label: string;
  accessibleLabel?: string;
  active: boolean;
  direction: "ascending" | "descending";
  onClick: () => void;
  className?: string;
}) {
  const nextDirection = active && direction === "ascending" ? "descending" : "ascending";
  return (
    <Button
      variant="text"
      size="xs"
      type="button"
      aria-label={`${accessibleLabel ?? label}, ${active ? `sorted ${direction}` : "not sorted"}. Activate to sort ${nextDirection}`}
      className={className}
      onClick={onClick}
    >
      <span>{label}</span>
      <ColumnSortArrow direction={active ? direction : "none"} />
    </Button>
  );
}

function gradingHref(
  courseId: string,
  aid: number,
  routeKind: SharedGradingRouteKind,
  row: MatrixRow,
  questionId: number | null,
): string {
  const base = sharedGradingPath(courseId, aid, routeKind, `grading/${row.version_id}`);
  return questionId ? `${base}?question=${questionId}` : base;
}

function StudentSearchForm({
  initialSearch,
  onSearch,
  onClear,
}: {
  initialSearch: string;
  onSearch: (value: string) => void;
  onClear: () => void;
}) {
  const [draft, setDraft] = useState(initialSearch);
  const [draftBase, setDraftBase] = useState(initialSearch);
  if (draftBase !== initialSearch) {
    setDraftBase(initialSearch);
    setDraft(initialSearch);
  }

  return (
    <form
      className="sm:col-span-2"
      onSubmit={(e) => {
        e.preventDefault();
        onSearch(draft.trim());
      }}
    >
      <label htmlFor="matrix-student-search" className="text-sm font-medium text-slate-700">
        Student search
      </label>
      <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
        <input
          id="matrix-student-search"
          type="search"
          maxLength={100}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          aria-describedby="matrix-student-search-help"
          placeholder="Name, group, or anonymous ID"
          className="h-9 min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-3 text-sm text-slate-900 placeholder:text-slate-600"
        />
        <div className="flex gap-2">
          <Button type="submit" variant="secondary" size="md" className="h-9 flex-1 sm:flex-none">
            Search
          </Button>
          {initialSearch ? (
            <Button
              type="button"
              variant="subtle"
              size="md"
              className="h-9 flex-1 sm:flex-none"
              onClick={onClear}
            >
              Clear search
            </Button>
          ) : null}
        </div>
      </div>
      <p id="matrix-student-search-help" className="mt-1.5 text-xs leading-5 text-slate-600">
        Searches all matrix pages using visible names, group labels, or anonymous IDs.
      </p>
    </form>
  );
}

export function GradingMatrixPage() {
  usePageTitle("Grading");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const navigate = useNavigate();
  const routeKind = useSharedGradingRouteKind();
  const [searchParams, setSearchParams] = useSearchParams();

  const state = (searchParams.get("state") ?? "all") as MatrixStateFilter;
  const resultStatus = (searchParams.get("result_status") ??
    "all") as MatrixResultFilter;
  const page = Math.max(1, Number(searchParams.get("page") ?? "1") || 1);
  const search = (searchParams.get("search") ?? "").trim();
  const sort: MatrixSort = parseMatrixSort(searchParams.get("sort"));

  const routeKey = `${courseId ?? ""}:${aid}`;
  const requestSeq = useRef(0);
  const [matrixState, setMatrixState] = useState<{
    key: string;
    matrix: GradingMatrix;
  } | null>(null);
  const matrix = matrixState?.key === routeKey ? matrixState.matrix : null;
  const [progress, setProgress] = useState<GradingProgress | null>(null);
  const [canManage, setCanManage] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ n: number; text: string }>({
    n: 0,
    text: "",
  });
  const announce = useCallback((text: string) => {
    setNotice((a) => ({ n: a.n + 1, text }));
  }, []);

  const [busyId, setBusyId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [nextExhaustion, setNextExhaustion] = useState<string | null>(null);
  const [questionJump, setQuestionJump] = useState("");

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    const request = ++requestSeq.current;
    try {
      const [m, course, p] = await Promise.all([
        getGradingMatrix(courseId, aid, {
          state,
          result_status: resultStatus,
          search,
          sort,
          page,
        }),
        getCourse(courseId),
        // Progress is advisory — a failure must not block the matrix.
        getGradingProgress(courseId, aid).catch(() => null),
      ]);
      if (request !== requestSeq.current) return;
      setMatrixState({ key: routeKey, matrix: m });
      setProgress(p);
      setCanManage(course.role === "instructor");
      setError(null);
    } catch (e) {
      if (request === requestSeq.current) {
        setError(errorMessage(e, "Failed to load the grading matrix."));
      }
    }
  }, [courseId, aid, routeKey, state, resultStatus, search, sort, page]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  function updateParams(patch: Record<string, string | null>) {
    const next = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === "" || v === "all") next.delete(k);
      else next.set(k, v);
    }
    setSearchParams(next);
  }

  function jumpToQuestion(questionId: string) {
    if (!questionId) return;
    const header = document.getElementById(`matrix-question-${questionId}`);
    header?.scrollIntoView?.({ block: "nearest", inline: "start" });
    header?.focus({ preventScroll: true });
  }

  async function goNextUngraded(questionId?: number) {
    if (!courseId || !aid) return;
    setNextExhaustion(null);
    try {
      const target: NextUngraded = await getNextUngraded(courseId, aid, questionId);
      if (target.exhausted) {
        const claimed = target.claimed_ungraded_count ?? 0;
        setNextExhaustion(
          claimed > 0
            ? `No unclaimed ungraded work remains. ${claimed} ungraded ${
                claimed === 1 ? "cell is" : "cells are"
              } currently claimed by other graders.`
            : questionId
              ? "All submissions are graded for this question."
              : "All submissions are fully graded.",
        );
        return;
      }
      const label = questionId
        ? `Next ungraded for this question: ${target.student_name}`
        : `Next ungraded: ${target.student_name} — ${target.question_title}`;
      announce(label);
      navigate(
        `${sharedGradingPath(courseId, aid, routeKind, `grading/${target.version_id}`)}?question=${target.question_id}`,
      );
    } catch (e) {
      setActionError(errorMessage(e, "Failed to find the next ungraded submission."));
    }
  }

  async function mutate(row: MatrixRow, action: "reinstate" | "acknowledge") {
    if (!courseId || !aid) return;
    setBusyId(row.submission_id);
    setActionError(null);
    try {
      if (action === "reinstate") {
        await reinstateSubmission(courseId, aid, row.submission_id);
      } else {
        await acknowledgeAttempt(courseId, aid, row.submission_id);
      }
      announce(`${row.student_name}: ${action} applied.`);
      await load();
    } catch (e) {
      setActionError(
        e instanceof ApiError ? e.message : `${action} failed.`,
      );
    } finally {
      setBusyId(null);
    }
  }

  if (error && !matrix) return <ErrorState detail={error} onRetry={() => void load()} />;
  if (!matrix) return <LoadingState label="Loading grading matrix…" />;

  const s = matrix.summary;
  const activeQuestionSortId = questionSortId(sort);
  const statusSortActive = isStatusSort(sort);
  const studentSortActive = activeQuestionSortId === null && !statusSortActive;
  const studentSort = studentSortValue(sort);
  const updateSort = (nextSort: MatrixSort) => {
    updateParams({
      sort: nextSort === "first_last_asc" ? null : nextSort,
      page: "1",
    });
  };
  const progressByQuestion = new Map(
    progress?.per_question.map((q) => [q.question_id, q]) ?? [],
  );
  const hasActiveClaims = matrix.questions.some(
    (q) => (matrix.active_claimant_names[String(q.id)] ?? []).length > 0,
  );

  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="mt-1 text-2xl font-bold">Grading</h1>
          <HelpLink {...STAFF_HELP.gradingMatrix} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {s.eligible} gradable · {s.missing} missing · {s.excluded} excluded ·{" "}
          {s.import_failed} import failed · {s.pending_replacement} pending
          replacement · {s.leaf_question_count} questions
        </p>
        <p className="mt-1 text-xs text-slate-600">
          Next-ungraded skips questions with another grader’s active soft
          claim. Active claims appear above their question columns while
          applicable ungraded answers remain; claims are advisory and never
          lock direct grading.
        </p>
      </div>

      <div className="grid items-start gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <section
          aria-labelledby="matrix-navigation-heading"
          className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
        >
          <div className="sm:grid sm:grid-cols-2 sm:gap-4 lg:block">
            <div>
              <h2 id="matrix-navigation-heading" className="text-sm font-semibold text-slate-900">
                Grading navigation
              </h2>
              <p
                id="matrix-next-ungraded-scope"
                className="mt-1 text-xs leading-5 text-slate-600"
              >
                Next ungraded searches the whole assignment, not only the current
                search or filters.
              </p>
              <Button
                variant="primary"
                size="md"
                type="button"
                aria-describedby="matrix-next-ungraded-scope"
                className="mt-3 h-9 w-full"
                onClick={() => void goNextUngraded()}
              >
                Next ungraded →
              </Button>
            </div>
            {matrix.results.length > 0 && matrix.questions.length > 0 ? (
              <div className="mt-4 border-t border-slate-200 pt-4 sm:mt-0 sm:border-l sm:border-t-0 sm:pl-4 sm:pt-0 lg:mt-4 lg:border-l-0 lg:border-t lg:pl-0 lg:pt-4">
                <label
                  htmlFor="matrix-question-jump"
                  className="text-sm font-medium text-slate-700"
                >
                  Question
                </label>
                <select
                  id="matrix-question-jump"
                  className={CONTROL_INPUT_CLASS}
                  value={questionJump}
                  onChange={(e) => setQuestionJump(e.target.value)}
                >
                  <option value="" disabled>
                    Choose a question
                  </option>
                  {matrix.questions.map((q) => (
                    <option key={q.id} value={String(q.id)}>
                      {q.title}
                    </option>
                  ))}
                </select>
                <Button
                  variant="secondary"
                  size="md"
                  type="button"
                  className="mt-2 h-9 w-full"
                  disabled={!questionJump}
                  onClick={() => jumpToQuestion(questionJump)}
                >
                  Jump to question
                </Button>
              </div>
            ) : null}
          </div>
        </section>

        <section
          aria-labelledby="matrix-filter-heading"
          className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
        >
          <h2 id="matrix-filter-heading" className="text-sm font-semibold text-slate-900">
            Filter submissions
          </h2>
          <p className="mt-1 text-xs leading-5 text-slate-600">
            Search and filters change which rows are shown; use column headers to change ordering.
          </p>
          <div className="mt-4 grid gap-x-3 gap-y-4 sm:grid-cols-2">
            <label className="block text-sm font-medium text-slate-700">
              Submission state
              <select
                className={CONTROL_INPUT_CLASS}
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
            <label className="block text-sm font-medium text-slate-700">
              Grading state
              <select
                className={CONTROL_INPUT_CLASS}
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
            <StudentSearchForm
              initialSearch={search}
              onSearch={(value) => updateParams({ search: value || null, page: "1" })}
              onClear={() => updateParams({ search: null, page: "1" })}
            />
          </div>
        </section>
      </div>

      {actionError ? (
        <InlineError>{actionError}</InlineError>
      ) : null}
      <StatusText className="text-sm text-amber-800">{nextExhaustion}</StatusText>
      <p aria-live="polite" className="sr-only" data-testid="matrix-announcement">
        {notice.text}
      </p>

      {matrix.results.length === 0 ? (
        <EmptyState
          title="No submissions match"
          description="Adjust the search or filters, or wait for submissions to arrive."
        />
      ) : (
        <ScrollRegion
          label="Grading matrix table"
          className="scroll-pl-40 max-h-[70vh] [@media(max-width:26.667rem)]:max-h-[105vh] overflow-x-auto overflow-y-auto rounded-lg border border-slate-200 bg-white"
        >
          <table className="w-full border-separate border-spacing-0 text-left text-sm tabular-nums">
            <thead className="bg-slate-50">
              {hasActiveClaims ? (
                <tr>
                  <th
                    scope="row"
                    className="sticky left-0 z-30 w-48 min-w-48 max-w-48 border-r border-slate-200 bg-slate-50 px-3 py-2"
                  >
                    <span className="sr-only">Active grading claims</span>
                  </th>
                  <td className="px-3 py-2" />
                  {matrix.questions.map((q) => {
                    const claimantNames = matrix.active_claimant_names[String(q.id)] ?? [];
                    return (
                      <td key={q.id} className="min-w-40 px-3 py-2 align-top">
                        {claimantNames.length > 0 ? (
                          <span className="flex max-w-44 flex-wrap gap-1">
                            {claimantNames.map((name, index) => (
                              <span
                                key={`${name}-${index}`}
                                className="min-w-0 max-w-full break-words rounded border border-amber-300 bg-amber-100 px-1.5 py-0.5 text-xs font-medium leading-4 text-amber-950"
                              >
                                <span className="sr-only">{q.title}: </span>
                                {name} currently grading
                              </span>
                            ))}
                          </span>
                        ) : null}
                      </td>
                    );
                  })}
                </tr>
              ) : null}
              <tr>
                <th
                  scope="col"
                  aria-sort={
                    studentSortActive
                      ? studentNameSortDescending(studentSort)
                        ? "descending"
                        : "ascending"
                      : undefined
                  }
                  className="sticky left-0 top-0 z-30 w-48 min-w-48 max-w-48 border-b border-r border-slate-200 bg-slate-50 px-3 py-2 text-left align-bottom font-semibold"
                >
                  <StudentNameSortHeaderControls
                    label="Student"
                    sort={studentSort}
                    active={studentSortActive}
                    className="inline-flex flex-nowrap items-center gap-1"
                    buttonClassName="gap-1 whitespace-nowrap px-1 py-1 text-sm font-semibold text-slate-900"
                    onSortChange={updateSort}
                  />
                </th>
                <th
                  scope="col"
                  aria-sort={statusSortActive ? matrixSortDirection(sort) : undefined}
                  className="sticky top-0 z-20 border-b border-slate-200 bg-slate-50 px-3 py-2 text-left align-bottom font-semibold"
                >
                  <MatrixColumnSortButton
                    label="Status"
                    accessibleLabel="Status by graded completion"
                    active={statusSortActive}
                    direction={statusSortActive ? matrixSortDirection(sort) : "ascending"}
                    className="gap-1 whitespace-nowrap px-1 py-1 text-sm font-semibold text-slate-900"
                    onClick={() =>
                      updateSort(sort === "status_asc" ? "status_desc" : "status_asc")
                    }
                  />
                </th>
                {matrix.questions.map((q) => {
                  const pq = progressByQuestion.get(q.id);
                  const applicableCount = pq?.applicable ?? 0;
                  const pct =
                    pq && applicableCount > 0
                      ? (pq.graded / applicableCount) * 100
                      : null;
                  const fullyGraded =
                    pq !== undefined && applicableCount > 0 && pq.graded >= applicableCount;
                  return (
                    <th
                      key={q.id}
                      id={`matrix-question-${q.id}`}
                      scope="col"
                      aria-sort={
                        activeQuestionSortId === q.id ? matrixSortDirection(sort) : undefined
                      }
                      tabIndex={-1}
                      className="sticky top-0 z-20 min-w-40 border-b border-slate-200 bg-slate-50 px-3 py-2 text-left align-bottom font-semibold focus-visible:outline-2 focus-visible:outline-sky-600"
                    >
                      <MatrixColumnSortButton
                        label={q.title}
                        accessibleLabel={`${q.title} score`}
                        active={activeQuestionSortId === q.id}
                        direction={
                          activeQuestionSortId === q.id ? matrixSortDirection(sort) : "ascending"
                        }
                        className="max-w-44 gap-1 whitespace-normal break-words px-1 py-1 text-left text-sm font-semibold text-slate-900"
                        onClick={() =>
                          updateSort(
                            sort === `question_${q.id}_asc`
                              ? `question_${q.id}_desc`
                              : `question_${q.id}_asc`,
                          )
                        }
                      />
                      {fullyGraded ? null : (
                        <span className="mt-1 flex flex-nowrap items-center gap-1">
                          <Button
                            variant="text"
                            size="xs"
                            aria-label={`Grade next ungraded for ${q.title}`}
                            onClick={() => void goNextUngraded(q.id)}
                            className="whitespace-nowrap"
                          >
                            Grade
                          </Button>
                          {matrix.supports_answer_groups ? (
                            <Link
                              to={`${sharedGradingPath(courseId ?? "", aid, routeKind, "answer-groups")}?question=${q.id}`}
                              aria-label={`Grouping for ${q.title}`}
                              className="inline-flex min-h-6 min-w-6 items-center justify-center whitespace-nowrap rounded px-2 py-0.5 text-xs font-medium text-sky-700 hover:bg-sky-100 focus-visible:outline-2 focus-visible:outline-sky-600"
                            >
                              Grouping
                            </Link>
                          ) : null}
                        </span>
                      )}
                      <span className="mt-1 flex items-center gap-1">
                        <span
                          role="progressbar"
                          aria-label={`${q.title} graded progress`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={
                            pct === null ? undefined : Math.round(pct)
                          }
                          title={
                            pq
                              ? `${pq.graded}/${applicableCount} submissions graded`
                              : "Progress unavailable"
                          }
                          className="block h-1.5 min-w-8 flex-1 overflow-hidden rounded bg-slate-200"
                        >
                          <span
                            className="block h-full rounded bg-sky-700"
                            style={{ width: `${pct ?? 0}%` }}
                          />
                        </span>
                        <span className="text-[10px] font-normal tabular-nums text-slate-600">
                          {pq ? `${pq.graded}/${applicableCount}` : "—"}
                        </span>
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {matrix.results.map((row) => (
                <MatrixRowView
                  key={row.submission_id}
                  row={row}
                  questions={matrix.questions}
                  courseId={courseId!}
                  aid={aid}
                  routeKind={routeKind}
                  nameFormat={studentNameSortFormat(studentSort)}
                  canManage={canManage}
                  busy={busyId === row.submission_id}
                  onAction={(action) => void mutate(row, action)}
                />
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}

      <MatrixPagination
        page={page}
        count={matrix.count}
        itemLabel="submissions"
        pageSize={matrix.page_size}
        onPageChange={(nextPage) => updateParams({ page: String(nextPage) })}
      />
    </div>
  );
}

function MatrixRowView({
  row,
  questions,
  courseId,
  aid,
  routeKind,
  nameFormat,
  canManage,
  busy,
  onAction,
}: {
  row: MatrixRow;
  questions: GradingMatrix["questions"];
  courseId: string;
  aid: number;
  routeKind: SharedGradingRouteKind;
  nameFormat: StudentNameFormat;
  canManage: boolean;
  busy: boolean;
  onAction: (action: "reinstate" | "acknowledge") => void;
}) {
  const badges: string[] = [];
  if (row.state === "missing") badges.push("Missing");
  if (row.state === "excluded") badges.push("Excluded");
  if (row.import_error) badges.push("Import failed");
  if (row.pending_replacement) badges.push("Pending attempt");

  // Per-student graded fraction over the questions applicable to this
  // student's exam version (ADR 0058): "n/a" cells are excluded from
  // both numerator and denominator. Rows with no display version
  // (e.g. missing) have no cells — no bar.
  const cellValues = Object.values(row.cells);
  const gradedCount = cellValues.filter((c) => c === "graded").length;
  const applicableCount = cellValues.filter((c) => c !== "n/a").length;
  const hasCells = cellValues.length > 0;
  const rowPct =
    hasCells && applicableCount > 0 ? (gradedCount / applicableCount) * 100 : null;
  const displayName = studentNameDisplayValue(
    row.student_name,
    nameFormat,
    row.student_name_is_person,
  );

  return (
    <tr className="border-b border-slate-100 last:border-0 align-top">
      <th
        scope="row"
        className="sticky left-0 z-10 w-48 min-w-48 max-w-48 border-r border-slate-200 bg-white px-3 py-2 text-left font-normal"
      >
        <div className="break-words font-medium">
          {row.gradable && row.version_id !== null ? (
            <InlineRouterLink to={gradingHref(
                courseId,
                aid,
                routeKind,
                row,
                row.first_ungraded_question_id,
              )}>
              {displayName}
            </InlineRouterLink>
          ) : (
            displayName
          )}
        </div>
      </th>
      <td className="px-3 py-2">
        {rowPct !== null ? (
          <span className="mt-1 flex items-center gap-1">
            <span
              role="progressbar"
              aria-label={`${displayName} graded progress`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(rowPct)}
              title={`${gradedCount}/${applicableCount} applicable questions graded`}
              className="block h-1.5 w-20 overflow-hidden rounded bg-slate-200"
            >
              <span
                className="block h-full rounded bg-sky-700"
                style={{ width: `${rowPct}%` }}
              />
            </span>
            <span className="text-[10px] tabular-nums text-slate-600">
              {gradedCount}/{applicableCount}
            </span>
          </span>
        ) : null}
        <div className="text-xs text-slate-600">
          {badges.map((b) => (
            <span
              key={b}
              className="mr-1 inline-block rounded bg-slate-100 px-1.5 py-0.5"
            >
              {b}
            </span>
          ))}
          {row.attempt !== null && row.attempt > 1
            ? `attempt ${row.attempt}`
            : ""}
        </div>
        {row.state === "excluded" && row.excluded_reason ? (
          <div className="text-xs text-slate-600">
            Reason: {row.excluded_reason}
            {row.excluded_by_email ? ` — ${row.excluded_by_email}` : ""}
          </div>
        ) : null}
        {!row.gradable && row.ungradable_reason ? (
          <div className="text-xs text-slate-600">
            Not gradable: {row.ungradable_reason.replaceAll("_", " ")}
          </div>
        ) : null}
        {row.import_error ? (
          <div className="text-xs text-red-700">{row.import_error}</div>
        ) : null}
        {canManage &&
        (row.pending_replacement || row.state === "excluded") ? (
          <div className="mt-1 flex flex-wrap gap-1">
            {row.pending_replacement ? (
              <Button variant="secondary" size="xs" className="border-sky-300 text-sky-800 hover:bg-sky-50"
                disabled={busy}
                onClick={() => onAction("acknowledge")}
              >
                Acknowledge attempt
              </Button>
            ) : null}
            {row.state === "excluded" ? (
              <Button variant="secondary" size="xs"
                disabled={busy}
                onClick={() => onAction("reinstate")}
              >
                Reinstate
              </Button>
            ) : null}
          </div>
        ) : null}
      </td>
      {questions.map((q) => {
        const cell = row.cells[String(q.id)];
        // "n/a" marks a question absent from this student's exam version
        // (ADR 0058): rendered read-only, never linked into the workspace.
        const isNA = cell === "n/a";
        // Preserved history (e.g. excluded rows) renders read-only;
        // only gradable rows link into the workspace.
        const notApplicable = cell === undefined || isNA;
        const linked =
          !notApplicable && row.gradable && row.version_id !== null;
        const tint = isNA ? "text-slate-600" : (CELL_TINTS[cell ?? ""] ?? "");
        const statusLabel = CELL_LABELS[cell ?? "ungraded"] ?? cell;
        const scoreText = cellScoreText(cell, row.cell_scores[String(q.id)], q.points);
        const scorePrefix = scoreText ? (
          <span className="mr-1 whitespace-nowrap text-xs font-semibold text-slate-800">
            {scoreText.visible}
          </span>
        ) : null;
        return (
          <td key={q.id} className="px-3 py-2 align-middle">
            {notApplicable ? (
              <span
                className="inline-block rounded px-2 py-0.5 text-xs font-medium text-slate-600"
                data-cell-status={cell}
              >
                N/A
              </span>
            ) : linked ? (
              <>
                {scorePrefix}
                <Link
                  to={gradingHref(courseId, aid, routeKind, row, q.id)}
                  aria-label={`Grade ${displayName}, ${q.title} — currently ${statusLabel}${scoreText ? `, ${scoreText.accessible}` : ""}`}
                  className={`inline-block rounded px-2 py-0.5 text-xs font-medium underline underline-offset-2 ${tint || "text-sky-800"}`}
                  data-cell-status={cell}
                >
                  {statusLabel}
                </Link>
              </>
            ) : (
              <>
                {scorePrefix}
                <span
                  className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${tint || "text-slate-600"}`}
                  data-cell-status={cell}
                  title="Historical result — this submission is not gradable"
                >
                  {statusLabel}
                </span>
                <div className="mt-0.5 text-[10px] text-slate-600">
                  historical — not gradable
                </div>
              </>
            )}
          </td>
        );
      })}
    </tr>
  );
}
