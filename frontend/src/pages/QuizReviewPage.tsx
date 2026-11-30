import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getQuiz,
  getQuizRelease,
  type Quiz,
  type QuizReleaseState,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { QuizExportsPanel } from "../components/QuizExportsPanel";
import { QuizReleaseControl } from "../components/QuizReleaseControl";
import { QuizRegradeRequestsPanel } from "../components/QuizRegradeRequestsPanel";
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

export function QuizReviewPage() {
  usePageTitle("Quiz review & export");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [courseName, setCourseName] = useState("");
  const [isStaff, setIsStaff] = useState(false);
  const [isInstructor, setIsInstructor] = useState(false);
  const [release, setRelease] = useState<QuizReleaseState | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c, rel] = await Promise.all([
        getQuiz(courseId, qid),
        getCourse(courseId),
        getQuizRelease(courseId, qid),
      ]);
      setQuiz(q);
      setCourseName(c.name);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setIsInstructor(c.role === "instructor");
      setRelease(rel);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load review data."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !quiz) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz || release === null) {
    return <LoadingState label="Loading review…" />;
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
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">
          Review &amp; export
        </h1>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      <section
        aria-labelledby="quiz-release-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <h2 id="quiz-release-heading" className="text-lg font-semibold">
          Grade release
        </h2>
        {isStaff ? (
          <QuizReleaseControl
            courseId={courseId}
            quizId={quiz.id}
            release={release}
            onChange={setRelease}
          />
        ) : null}
        {!release.released ? (
          <p className="text-xs text-slate-500">
            Learners see no scores until grades are released. Release is
            permanent.
          </p>
        ) : null}
      </section>

      {isStaff ? (
        <section
          aria-labelledby="quiz-regrade-heading"
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 id="quiz-regrade-heading" className="text-lg font-semibold">
            Regrade requests
          </h2>
          <QuizRegradeRequestsPanel courseId={courseId} quizId={quiz.id} />
        </section>
      ) : null}

      {isStaff ? (
        <QuizExportsPanel courseId={courseId} quiz={quiz} isInstructor={isInstructor} />
      ) : null}
    </div>
  );
}
