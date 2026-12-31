import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigationType, useParams, useSearchParams } from "react-router";
import { InlineRouterLink } from "../components/InlineLink";

import {
  ApiError,
  getQuiz,
  getQuizQuestions,
  listQuizAttempts,
  type QuestionsDocument,
  type Quiz,
  type QuizQuestionNode,
  type QuizStaffAttemptView,
} from "../api/client";
import { MatrixPagination, MATRIX_PAGE_SIZE, totalMatrixPages } from "../components/MatrixPagination";
import { quizGradeSummary } from "../components/QuizGradeEditor";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { formatAttempts, formatCount } from "../lib/points";
import {
  compareStudentNames,
  parseStudentNameSort,
  studentNameDisplayValue,
  studentNameSortFormat,
  type StudentNameFormat,
} from "../lib/studentNameSort";
import { ScrollRegion } from "../components/ScrollRegion";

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

const STATE_FILTERS = [
  { value: "all", label: "All submissions" },
  { value: "submitted", label: "Submitted" },
  { value: "in_progress", label: "In progress" },
];

const RESULT_FILTERS = [
  { value: "all", label: "Any grading state" },
  { value: "ungraded", label: "Has ungraded work" },
  { value: "graded", label: "Has graded" },
  { value: "complete", label: "Fully graded" },
];

const GRADED_STATES = new Set(["graded", "excluded"]);

function gradingQuestionHref(courseId: string, quizId: number, questionId: number): string {
  return `/courses/${courseId}/quizzes/${quizId}/grading/${questionId}`;
}

export function QuizGradingPage() {
  usePageTitle("Quiz grading");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");
  const [searchParams, setSearchParams] = useSearchParams();
  const state = searchParams.get("state") ?? "all";
  const resultStatus = searchParams.get("result_status") ?? "all";
  const urlQuery = searchParams.get("q") ?? "";
  const enrollmentFilter = Number(searchParams.get("enrollment") ?? "") || null;
  const sort = parseStudentNameSort(searchParams.get("sort"));
  const page = Math.max(1, Number(searchParams.get("page") ?? "1") || 1);

  const [query, setQuery] = useState(urlQuery);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const navigationType = useNavigationType();
  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [attempts, setAttempts] = useState<QuizStaffAttemptView[] | null>(null);
  const [questions, setQuestions] = useState<QuestionsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (navigationType === "POP" || document.activeElement !== searchInputRef.current) {
      setQuery(urlQuery);
    }
  }, [navigationType, urlQuery]);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, att, doc] = await Promise.all([
        getQuiz(courseId, qid),
        listQuizAttempts(courseId, qid),
        getQuizQuestions(courseId, qid),
      ]);
      setQuiz(q);
      setAttempts(att.attempts);
      setQuestions(doc);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load grading data."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const leafQuestions = useMemo(
    () => (questions?.questions ?? []).filter((q) => q.kind === "leaf"),
    [questions],
  );

  const rows = useMemo(() => {
    const all = attempts ?? [];
    const stateFiltered =
      state === "all" ? all : all.filter((a) => a.state === state);
    const gradingFiltered = stateFiltered.filter((row) => {
      if (resultStatus === "ungraded") return (row.grade_totals?.ungraded ?? 0) > 0;
      if (resultStatus === "graded") {
        return Object.values(row.grades).some((grade) => GRADED_STATES.has(grade.state));
      }
      if (resultStatus === "complete") return row.grade_totals?.complete === true;
      return true;
    });
    const enrollmentFiltered = enrollmentFilter
      ? gradingFiltered.filter((row) => row.enrollment_id === enrollmentFilter)
      : gradingFiltered;
    const normalizedQuery = query.trim().toLowerCase();
    const nameFormat = studentNameSortFormat(sort);
    const searched = normalizedQuery
      ? enrollmentFiltered.filter((row) => {
          const rawName = row.student_name || `Learner #${row.enrollment_id}`;
          const isPersonName = Boolean(row.student_name) && row.student_name !== row.anon_id;
          const displayName = studentNameDisplayValue(rawName, nameFormat, isPersonName);
          return (
            rawName.toLowerCase().includes(normalizedQuery) ||
            displayName.toLowerCase().includes(normalizedQuery)
          );
        })
      : enrollmentFiltered;
    return [...searched].sort((a, b) => {
      const aName = a.student_name || `Learner #${a.enrollment_id}`;
      const bName = b.student_name || `Learner #${b.enrollment_id}`;
      return compareStudentNames(aName, bName, sort) || a.enrollment_id - b.enrollment_id;
    });
  }, [attempts, state, resultStatus, query, sort, enrollmentFilter]);

  const currentPage = Math.min(page, totalMatrixPages(rows.length));
  const pageRows = rows.slice(
    (currentPage - 1) * MATRIX_PAGE_SIZE,
    currentPage * MATRIX_PAGE_SIZE,
  );

  // Per-question graded progress over the visible attempts.
  const progressByQuestion = useMemo(() => {
    const map = new Map<number, { graded: number; total: number }>();
    for (const q of leafQuestions) map.set(q.id, { graded: 0, total: rows.length });
    for (const row of rows) {
      for (const q of leafQuestions) {
        const cell = map.get(q.id);
        if (!cell) continue;
        const grade = row.grades[String(q.id)];
        if (grade && GRADED_STATES.has(grade.state)) cell.graded += 1;
      }
    }
    return map;
  }, [leafQuestions, rows]);

  if (error && !quiz) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz || attempts === null || questions === null) {
    return <LoadingState label="Loading grading matrix…" />;
  }

  const updateParams = (patch: Record<string, string>) => {
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      for (const [key, value] of Object.entries(patch)) {
        const isDefault =
          !value ||
          ((key === "state" || key === "result_status") && value === "all") ||
          (key === "page" && value === "1") ||
          (key === "sort" && value === "first_last_asc");
        if (isDefault) next.delete(key);
        else next.set(key, value);
      }
      return next;
    }, { replace: true });
  };

  const fullyGraded = rows.filter(
    (a) =>
      a.grade_totals?.complete === true,
  ).length;

  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold text-slate-900">Grading</h1>
          <HelpLink {...STAFF_HELP.quizGrading} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {formatAttempts(rows.length)} · {fullyGraded} fully
          graded · {formatCount(leafQuestions.length, "question")}. Select a question column to
          grade by same-answer groups.
        </p>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="font-medium text-slate-700">Search student</span>
          <input
            type="search"
            className="mt-1 block w-56 max-w-full rounded border border-slate-300 px-2 py-1"
            ref={searchInputRef}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              updateParams({ q: e.target.value, page: "1", enrollment: "" });
            }}
          />
        </label>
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
        <label className="text-sm">
          <span className="font-medium text-slate-700">Sort students</span>
          <select
            className="mt-1 block rounded border border-slate-300 px-2 py-1"
            value={sort}
            onChange={(e) => updateParams({ sort: e.target.value, page: "1" })}
          >
            <option value="first_last_asc">First last A–Z</option>
            <option value="first_last_desc">First last Z–A</option>
            <option value="last_first_asc">Last, first A–Z</option>
            <option value="last_first_desc">Last, first Z–A</option>
          </select>
        </label>
        <p role="status" className="pb-1 text-sm text-slate-600">
          Showing {rows.length} of {(attempts ?? []).length} attempts.
          {enrollmentFilter ? " Exact student link applied." : ""}
        </p>
        {enrollmentFilter ? (
          <button
            type="button"
            className="pb-1 text-sm font-medium text-sky-700 underline underline-offset-2"
            onClick={() => updateParams({ enrollment: "", page: "1" })}
          >
            Clear exact student filter
          </button>
        ) : null}
      </div>

      {rows.length === 0 || leafQuestions.length === 0 ? (
        <EmptyState
          title={leafQuestions.length === 0 ? "No questions yet" : "No attempts"}
          description={
            leafQuestions.length === 0
              ? "Add questions on the Outline page before grading."
              : (attempts ?? []).length > 0
              ? "No attempts match the current search or filters."
              : "Learner attempts will appear here once students start the quiz."
          }
        />
      ) : (
        <ScrollRegion label="Quiz grading submissions table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Student
                </th>
                {leafQuestions.map((q) => {
                  const p = progressByQuestion.get(q.id);
                  const pct =
                    p && p.total > 0 ? (p.graded / p.total) * 100 : null;
                  return (
                    <th key={q.id} scope="col" className="px-3 py-2 text-left font-semibold">
                      <InlineRouterLink
                        to={gradingQuestionHref(courseId, quiz.id, q.id)}
                        className="block max-w-32 break-words"
                      >
                        {q.title}
                      </InlineRouterLink>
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
                            p
                              ? `${p.graded}/${p.total} attempts graded or excluded`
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
                          {p ? `${p.graded}/${p.total}` : "—"}
                        </span>
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {pageRows.map((row) => (
                <MatrixRow
                  key={row.id}
                  row={row}
                  questions={leafQuestions}
                  courseId={courseId}
                  quizId={quiz.id}
                  nameFormat={studentNameSortFormat(sort)}
                />
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}

      <MatrixPagination
        page={currentPage}
        count={rows.length}
        itemLabel="submissions"
        onPageChange={(nextPage) => updateParams({ page: String(nextPage) })}
      />
    </div>
  );
}

function MatrixRow({
  row,
  questions,
  courseId,
  quizId,
  nameFormat,
}: {
  row: QuizStaffAttemptView;
  questions: QuizQuestionNode[];
  courseId: string;
  quizId: number;
  nameFormat: StudentNameFormat;
}) {
  const rawName = row.student_name || `Learner #${row.enrollment_id}`;
  const isPersonName = Boolean(row.student_name) && row.student_name !== row.anon_id;
  const name = studentNameDisplayValue(rawName, nameFormat, isPersonName);
  return (
    <tr className="border-b border-slate-100 last:border-0 align-top">
      <th scope="row" className="px-3 py-2 text-left font-normal">
        <InlineRouterLink to={`/courses/${courseId}/quizzes/${quizId}/submissions`} className="font-medium">
          {name}
        </InlineRouterLink>
        <div className="text-xs text-slate-600">
          {row.state === "in_progress" ? "In progress" : "Submitted"}
          {row.grade_totals && !row.grade_totals.complete
            ? " · grading incomplete"
            : ""}
        </div>
      </th>
      {questions.map((q) => {
        const grade = row.grades[String(q.id)];
        const summary = quizGradeSummary(grade);
        const isGraded = grade && GRADED_STATES.has(grade.state);
        return (
          <td key={q.id} className="px-3 py-2 align-middle">
            <Link
              to={gradingQuestionHref(courseId, quizId, q.id)}
              className={`inline-block rounded px-2 py-0.5 text-xs font-medium underline underline-offset-2 ${
                isGraded
                  ? "bg-sky-100 text-sky-900"
                  : grade?.state === "ungraded"
                    ? "bg-red-100 text-red-900"
                    : "text-sky-800"
              }`}
              aria-label={`${q.title} grading — ${name} is currently ${summary}`}
            >
              {summary}
            </Link>
          </td>
        );
      })}
    </tr>
  );
}
