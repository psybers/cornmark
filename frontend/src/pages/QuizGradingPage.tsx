import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  getCourse,
  getQuiz,
  getQuizQuestions,
  listQuizAttempts,
  type QuestionsDocument,
  type Quiz,
  type QuizQuestionNode,
  type QuizStaffAttemptView,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { quizGradeSummary } from "../components/QuizGradeEditor";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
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

const STATE_FILTERS = [
  { value: "all", label: "All attempts" },
  { value: "submitted", label: "Submitted" },
  { value: "in_progress", label: "In progress" },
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

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [courseName, setCourseName] = useState("");
  const [attempts, setAttempts] = useState<QuizStaffAttemptView[] | null>(null);
  const [questions, setQuestions] = useState<QuestionsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c, att, doc] = await Promise.all([
        getQuiz(courseId, qid),
        getCourse(courseId),
        listQuizAttempts(courseId, qid),
        getQuizQuestions(courseId, qid),
      ]);
      setQuiz(q);
      setCourseName(c.name);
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
    const filtered =
      state === "all" ? all : all.filter((a) => a.state === state);
    return [...filtered].sort((a, b) =>
      (a.student_name || `#${a.enrollment_id}`).localeCompare(
        b.student_name || `#${b.enrollment_id}`,
      ),
    );
  }, [attempts, state]);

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

  const updateState = (value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value === "all") next.delete("state");
    else next.set("state", value);
    setSearchParams(next);
  };

  const fullyGraded = rows.filter(
    (a) =>
      a.grade_totals?.complete === true,
  ).length;

  return (
    <div className="space-y-4">
      <CourseTabs courseName={courseName} active="quizzes" />
      <div>
        <Link
          to={`/courses/${courseId}/quizzes/${quiz.id}`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← {quiz.assignment_name}
        </Link>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">Grading</h1>
        <p className="mt-1 text-sm text-slate-600">
          {rows.length} attempt{rows.length === 1 ? "" : "s"} · {fullyGraded} fully
          graded · {leafQuestions.length} question
          {leafQuestions.length === 1 ? "" : "s"}. Select a question column to
          grade by same-answer groups.
        </p>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="font-medium text-slate-700">Attempt state</span>
          <select
            className="mt-1 block rounded border border-slate-300 px-2 py-1"
            value={state}
            onChange={(e) => updateState(e.target.value)}
          >
            {STATE_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {rows.length === 0 || leafQuestions.length === 0 ? (
        <EmptyState
          title={leafQuestions.length === 0 ? "No questions yet" : "No attempts"}
          description={
            leafQuestions.length === 0
              ? "Add questions on the Rubric page before grading."
              : "Learner attempts will appear here once students start the quiz."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 font-semibold">
                  Student
                </th>
                {leafQuestions.map((q) => {
                  const p = progressByQuestion.get(q.id);
                  const pct =
                    p && p.total > 0 ? (p.graded / p.total) * 100 : null;
                  return (
                    <th key={q.id} scope="col" className="px-3 py-2 font-semibold">
                      <Link
                        to={gradingQuestionHref(courseId, quiz.id, q.id)}
                        className="block max-w-32 truncate text-sky-700 hover:underline"
                      >
                        {q.title}
                      </Link>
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
                            className="block h-full rounded bg-sky-600"
                            style={{ width: `${pct ?? 0}%` }}
                          />
                        </span>
                        <span className="text-[10px] font-normal tabular-nums text-slate-500">
                          {p ? `${p.graded}/${p.total}` : "—"}
                        </span>
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <MatrixRow
                  key={row.id}
                  row={row}
                  questions={leafQuestions}
                  courseId={courseId}
                  quizId={quiz.id}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function MatrixRow({
  row,
  questions,
  courseId,
  quizId,
}: {
  row: QuizStaffAttemptView;
  questions: QuizQuestionNode[];
  courseId: string;
  quizId: number;
}) {
  const name = row.student_name || `Learner #${row.enrollment_id}`;
  return (
    <tr className="border-b border-slate-100 last:border-0 align-top">
      <td className="px-3 py-2">
        <Link
          to={`/courses/${courseId}/quizzes/${quizId}/submissions`}
          className="font-medium text-sky-800 hover:underline"
        >
          {name}
        </Link>
        {row.anon_id ? (
          <span className="ml-1 text-xs text-slate-500">({row.anon_id})</span>
        ) : null}
        <div className="text-xs text-slate-500">
          {row.state === "in_progress" ? "In progress" : "Submitted"}
          {row.grade_totals && !row.grade_totals.complete
            ? " · grading incomplete"
            : ""}
        </div>
      </td>
      {questions.map((q) => {
        const grade = row.grades[String(q.id)];
        const summary = quizGradeSummary(grade);
        const isGraded = grade && GRADED_STATES.has(grade.state);
        return (
          <td key={q.id} className="px-3 py-2 align-middle">
            <Link
              to={gradingQuestionHref(courseId, quizId, q.id)}
              className={`inline-block rounded px-2 py-0.5 text-xs font-medium hover:underline ${
                isGraded
                  ? "bg-sky-100 text-sky-900"
                  : grade?.state === "ungraded"
                    ? "bg-red-100 text-red-900"
                    : "text-sky-800"
              }`}
              title={`${name} — ${q.title}: ${summary}`}
            >
              {summary}
            </Link>
          </td>
        );
      })}
    </tr>
  );
}
