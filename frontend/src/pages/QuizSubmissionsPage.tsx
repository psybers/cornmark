import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError, getCourse, getQuiz, type Quiz } from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { QuizAttemptsPanel } from "../components/QuizAttemptsPanel";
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

export function QuizSubmissionsPage() {
  usePageTitle("Quiz submissions");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [courseName, setCourseName] = useState("");
  const [isStaff, setIsStaff] = useState(false);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c] = await Promise.all([getQuiz(courseId, qid), getCourse(courseId)]);
      setQuiz(q);
      setCourseName(c.name);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setLmsTimeZone(c.lms_time_zone ?? null);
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
      <CourseTabs courseName={courseName} active="quizzes" helpSlug="quizzes-staff" />
      <div>
        <Link
          to={`/courses/${courseId}/quizzes/${quiz.id}`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← {quiz.assignment_name}
        </Link>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">Submissions</h1>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {isStaff ? (
        <QuizAttemptsPanel courseId={courseId} quizId={quiz.id} timeZone={lmsTimeZone} />
      ) : (
        <p className="text-sm text-slate-600">
          Only course staff can review learner submissions.
        </p>
      )}
    </div>
  );
}
