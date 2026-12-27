import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";

import {
  ApiError,
  getQuizQuestions,
  listQuizAttempts,
  type QuestionsDocument,
  type QuizQuestionNode,
  type QuizNonAttempt,
  type QuizStaffAttemptView,
} from "../api/client";
import { QuizAutoGradedResponse } from "./QuizAutoGradedResponse";
import { QuizGradeEditor } from "./QuizGradeEditor";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { EmptyState, ErrorState, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { formatPoints, formatScoreOutOf } from "../lib/points";
import { MATRIX_PAGE_SIZE, MatrixPagination, totalMatrixPages } from "./MatrixPagination";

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

function AttemptReview({
  courseId,
  quizId,
  attempt,
  questionsById,
  timeZone,
  onSaved,
}: {
  courseId: string;
  quizId: number;
  attempt: QuizStaffAttemptView;
  questionsById: Map<number, QuizQuestionNode>;
  timeZone: string | null;
  onSaved: () => void;
}) {
  const [open, setOpen] = useState(false);
  const responseByQuestion = useMemo(
    () => new Map(attempt.responses.map((r) => [r.question_id, r])),
    [attempt.responses],
  );
  // The question document is already depth-first in authored order;
  // `position` is sibling-scoped, so re-sorting would scramble nested
  // quizzes. Preserve document order and show leaves only.
  const orderedQuestions = useMemo(
    () => [...questionsById.values()].filter((q) => q.kind === "leaf"),
    [questionsById],
  );

  return (
    <li className="rounded-lg border border-slate-200 bg-white">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left"
      >
        <span>
          <span className="font-medium">
            {attempt.student_name || `Learner #${attempt.enrollment_id}`}
          </span>
        </span>
        <span className="text-sm text-slate-600">
          {attempt.state === "submitted" ? "Submitted" : "In progress"}
          {attempt.submitted_at
            ? ` · ${formatDateTimeInTimeZone(attempt.submitted_at, timeZone)}`
            : ""}
          {attempt.grade_totals
            ? ` · ${formatScoreOutOf(attempt.grade_totals.earned, attempt.grade_totals.possible)}`
            : ""}
          {attempt.grade_totals?.late_penalty &&
          Number(attempt.grade_totals.late_penalty) > 0
            ? ` · late −${formatPoints(attempt.grade_totals.late_penalty)}` +
              (attempt.grade_totals.adjusted
                ? ` → ${formatPoints(attempt.grade_totals.adjusted)}`
                : "")
            : ""}
          {attempt.grade_totals && !attempt.grade_totals.complete
            ? " (incomplete)"
            : ""}
          {" · "}
          {open ? "Hide responses" : "Review responses"}
        </span>
      </button>
      {(attempt.extra_time_minutes ?? 0) > 0 || attempt.auto_submit_at ? (
        <div className="border-t border-slate-100 px-4 py-2 text-sm text-slate-600">
          {(attempt.extra_time_minutes ?? 0) > 0
            ? `${attempt.extra_time_minutes} min extra time granted`
            : "No extra time granted"}
          {attempt.auto_submit_at
            ? ` · auto-submit ${formatDateTimeInTimeZone(attempt.auto_submit_at, timeZone)}`
            : ""}
        </div>
      ) : null}
      {open ? (
        <div className="border-t border-slate-200 px-4 py-3">
          {orderedQuestions.length === 0 ? (
            <p className="text-sm text-slate-600">No questions.</p>
          ) : (
            <ol className="space-y-4">
              {orderedQuestions.map((q) => {
                const response = responseByQuestion.get(q.id);
                return (
                  <li key={q.id} className="space-y-1">
                    <p className="text-sm font-medium">{q.title}</p>
                    {q.body ? (
                      <div className="text-sm text-slate-600">
                        <AnnotationMarkdown text={q.body} />
                      </div>
                    ) : null}
                    <QuizAutoGradedResponse
                      node={q}
                      response={response}
                      feedback={attempt.answer_feedback?.[String(q.id)]}
                    />
                    <QuizGradeEditor
                      key={`${attempt.id}:${q.id}:${attempt.grades[String(q.id)]?.revision ?? 0}`}
                      courseId={courseId}
                      quizId={quizId}
                      attemptId={attempt.id}
                      questionId={q.id}
                      maxPoints={q.points}
                      grade={attempt.grades[String(q.id)]}
                      onSaved={onSaved}
                    />
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      ) : null}
    </li>
  );
}

type AttemptListRow = {
  kind: "attempt";
  key: string;
  enrollment_id: number;
  student_name: string;
  attempt: QuizStaffAttemptView;
};

type NoAttemptListRow = {
  kind: "no_attempt";
  key: string;
  enrollment_id: number;
  student_name: string;
};

type SubmissionListRow = AttemptListRow | NoAttemptListRow;

const SUBMISSION_STATES = new Set(["all", "submitted", "in_progress", "no_attempt"]);

function NoAttemptRow({ row }: { row: SubmissionListRow }) {
  return (
    <li className="rounded-lg border border-slate-200 bg-white px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-slate-900">{row.student_name}</span>
        <span className="text-sm text-slate-600">No attempt started</span>
      </div>
    </li>
  );
}

export function QuizAttemptsPanel({
  courseId,
  quizId,
  timeZone,
}: {
  courseId: string;
  quizId: number;
  timeZone: string | null;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const stateParam = searchParams.get("state") ?? "all";
  const stateFilter = SUBMISSION_STATES.has(stateParam) ? stateParam : "all";
  const [attempts, setAttempts] = useState<QuizStaffAttemptView[] | null>(null);
  const [nonAttempts, setNonAttempts] = useState<QuizNonAttempt[]>([]);
  const [questions, setQuestions] = useState<QuestionsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);

  function updateFilters(action: () => void) {
    action();
    setPage(1);
  }

  function updateStateFilter(value: string) {
    updateFilters(() => {
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        if (value === "all") next.delete("state");
        else next.set("state", value);
        return next;
      }, { replace: true });
    });
  }

  const load = useCallback(async () => {
    try {
      const [att, doc] = await Promise.all([
        listQuizAttempts(courseId, quizId),
        getQuizQuestions(courseId, quizId),
      ]);
      setAttempts(att.attempts);
      setNonAttempts(att.non_attempts ?? []);
      setQuestions(doc);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load attempts."));
    }
  }, [courseId, quizId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const questionsById = useMemo(() => {
    const map = new Map<number, QuizQuestionNode>();
    for (const q of questions?.questions ?? []) map.set(q.id, q);
    return map;
  }, [questions]);

  const rows = useMemo<SubmissionListRow[]>(() => {
    const attemptRows: AttemptListRow[] = (attempts ?? []).map((attempt) => ({
      kind: "attempt",
      key: `attempt-${attempt.id}`,
      enrollment_id: attempt.enrollment_id,
      student_name: attempt.student_name || `Learner #${attempt.enrollment_id}`,
      attempt,
    }));
    const nonAttemptRows: NoAttemptListRow[] = nonAttempts.map((enrollment) => ({
      kind: "no_attempt",
      key: `non-attempt-${enrollment.enrollment_id}`,
      enrollment_id: enrollment.enrollment_id,
      student_name: enrollment.student_name || `Learner #${enrollment.enrollment_id}`,
    }));
    const base =
      stateFilter === "no_attempt"
        ? nonAttemptRows
        : stateFilter === "all"
          ? [...attemptRows, ...nonAttemptRows]
          : attemptRows.filter((row) => row.attempt.state === stateFilter);
    const normalizedQuery = query.trim().toLowerCase();
    return base
      .filter((row) => !normalizedQuery || row.student_name.toLowerCase().includes(normalizedQuery))
      .sort((a, b) => {
        const diff = a.student_name.localeCompare(b.student_name);
        return diff || a.enrollment_id - b.enrollment_id;
      });
  }, [attempts, nonAttempts, query, stateFilter]);
  const currentPage = Math.min(page, totalMatrixPages(rows.length));
  const pageRows = rows.slice((currentPage - 1) * MATRIX_PAGE_SIZE, currentPage * MATRIX_PAGE_SIZE);
  const totalRowCount = (attempts?.length ?? 0) + nonAttempts.length;

  return (
    <section className="space-y-3" aria-label="Quiz attempts">
      <h2 className="text-lg font-semibold">Learner attempts</h2>
      {error ? (
        <ErrorState detail={error} onRetry={() => void load()} />
      ) : attempts === null || questions === null ? (
        <LoadingState label="Loading attempts…" />
      ) : totalRowCount === 0 ? (
        <EmptyState
          title="No roster learners"
          description="Active roster learners and their quiz attempts will appear here."
        />
      ) : (
        <>
          <div className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4">
            <label className="text-sm">
              <span className="font-medium text-slate-700">Search student</span>
              <input
                type="search"
                className="mt-1 block w-56 max-w-full rounded border border-slate-300 px-2 py-1"
                value={query}
                onChange={(e) => updateFilters(() => setQuery(e.target.value))}
              />
            </label>
            <label className="text-sm">
              <span className="font-medium text-slate-700">Submission state</span>
              <select
                className="mt-1 block rounded border border-slate-300 px-2 py-1"
                value={stateFilter}
                onChange={(e) => updateStateFilter(e.target.value)}
              >
                <option value="all">All roster learners</option>
                <option value="submitted">Submitted</option>
                <option value="in_progress">In progress</option>
                <option value="no_attempt">No attempt started</option>
              </select>
            </label>
            <p role="status" className="pb-1 text-sm text-slate-600">
              Showing {rows.length} of {stateFilter === "all" ? totalRowCount : stateFilter === "no_attempt" ? nonAttempts.length : attempts.length}{" "}
              {stateFilter === "all" ? "roster learners" : stateFilter === "no_attempt" ? "learners without attempts" : "attempts"}.
            </p>
          </div>
          {rows.length === 0 ? (
            <EmptyState
              title={stateFilter === "no_attempt" ? "No learners without attempts" : "No rows match"}
              description="Adjust the search or submission-state filter to see learner submission state."
            />
          ) : (
            <>
              <ul className="space-y-3">
                {pageRows.map((row) =>
                  row.kind === "attempt" ? (
                    <AttemptReview
                      key={row.key}
                      courseId={courseId}
                      quizId={quizId}
                      attempt={row.attempt}
                      questionsById={questionsById}
                      timeZone={timeZone}
                      onSaved={() => void load()}
                    />
                  ) : (
                    <NoAttemptRow key={row.key} row={row} />
                  ),
                )}
              </ul>
              <MatrixPagination
                page={currentPage}
                count={rows.length}
                itemLabel={
                  stateFilter === "all"
                    ? "roster learners"
                    : stateFilter === "no_attempt"
                      ? "learners without attempts"
                      : "attempts"
                }
                onPageChange={setPage}
              />
            </>
          )}
        </>
      )}
      <p className="text-xs text-slate-600">
        For question-by-question grading with same-answer groups, use the
        Grading section. Learners cannot see scores until grades are released
        on the Review &amp; export page.
      </p>
    </section>
  );
}
