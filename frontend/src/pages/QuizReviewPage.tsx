import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getQuiz,
  getQuizRelease,
  type Quiz,
  type QuizReleaseState,
} from "../api/client";
import { QuizExportsPanel } from "../components/QuizExportsPanel";
import { QuizReleaseControl } from "../components/QuizReleaseControl";
import { QuizRegradeRequestsPanel } from "../components/QuizRegradeRequestsPanel";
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

export function QuizReviewPage() {
  usePageTitle("Quiz review & export");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [isStaff, setIsStaff] = useState(false);
  const [canReleaseGrades, setCanReleaseGrades] = useState(false);
  const [canExportGrades, setCanExportGrades] = useState(false);
  const [courseLmsLinked, setCourseLmsLinked] = useState(false);
  const [timeZone, setTimeZone] = useState<string | null>(null);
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
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setCanReleaseGrades(c.can_release_grades);
      setCanExportGrades(c.can_export_grades);
      setCourseLmsLinked(c.has_lms);
      setTimeZone(c.lms_time_zone ?? null);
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
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold text-slate-900">
            Review &amp; export
          </h1>
          <HelpLink {...STAFF_HELP.quizReview} />
        </div>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      <section
        aria-labelledby="quiz-release-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <h2 id="quiz-release-heading" className="text-lg font-semibold">
          Learner grade release
        </h2>
        {canReleaseGrades ? (
          <QuizReleaseControl
            courseId={courseId}
            quizId={quiz.id}
            release={release}
            timeZone={timeZone}
            courseLmsLinked={courseLmsLinked}
            onChange={setRelease}
          />
        ) : null}
        {!release.released ? (
          <p className="text-xs text-slate-600">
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
          <QuizRegradeRequestsPanel courseId={courseId} quizId={quiz.id} timeZone={timeZone} />
        </section>
      ) : null}

      {isStaff ? (
        <QuizExportsPanel
          courseId={courseId}
          quiz={quiz}
          canExport={canExportGrades}
          courseLmsLinked={courseLmsLinked}
        />
      ) : null}
    </div>
  );
}
