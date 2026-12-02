import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError, getCourse, getQuiz, type Quiz } from "../api/client";
import { QuizQuestionEditor } from "../components/QuizQuestionEditor";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { ErrorState, LoadingState } from "../components/states";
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

const STATE_LABELS: Record<string, string> = {
  draft: "Draft",
  published: "Published",
};

export function QuizRubricPage() {
  usePageTitle("Quiz rubric");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [isStaff, setIsStaff] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c] = await Promise.all([getQuiz(courseId, qid), getCourse(courseId)]);
      setQuiz(q);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load quiz."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !quiz) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz) {
    return <LoadingState label="Loading quiz…" />;
  }

  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-slate-500">{quiz.assignment_name}</p>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">Rubric</h1>
          <span className="text-sm text-slate-500">{quiz.points_possible} pts</span>
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
            {STATE_LABELS[quiz.state] ?? quiz.state}
          </span>
          {isStaff ? (
            <Link
              to={`/courses/${courseId}/quizzes/${quiz.id}/preview`}
              className="ml-auto rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800"
            >
              Preview as student
            </Link>
          ) : null}
        </div>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {isStaff ? (
        <QuizQuestionEditor courseId={courseId} quiz={quiz} onQuizChange={setQuiz} />
      ) : (
        <AnnotationMarkdown text={quiz.description} />
      )}
    </div>
  );
}
