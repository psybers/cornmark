import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router";

import { ApiError, getCourse, getQuiz, type Quiz } from "../api/client";
import { QuizAttemptsPanel } from "../components/QuizAttemptsPanel";
import { HelpLink } from "../components/HelpLink";
import { ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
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
  const [isStaff, setIsStaff] = useState(false);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c] = await Promise.all([getQuiz(courseId, qid), getCourse(courseId)]);
      setQuiz(q);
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
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold text-slate-900">Submissions</h1>
          <HelpLink {...STAFF_HELP.quizSubmissions} />
        </div>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      {isStaff ? (
        <QuizAttemptsPanel
          courseId={courseId}
          quizId={quiz.id}
          timeZone={lmsTimeZone}
          timeLimitMinutes={quiz.time_limit_minutes}
        />
      ) : (
        <p className="text-sm text-slate-600">
          Only course staff can review learner submissions.
        </p>
      )}
    </div>
  );
}
