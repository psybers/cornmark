import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getQuiz,
  getQuizRelease,
  getQuizReviewReadiness,
  type Quiz,
  type QuizReleaseState,
  type QuizReviewReadiness,
} from "../api/client";
import { QuizExportsPanel } from "../components/QuizExportsPanel";
import { QuizReleaseControl } from "../components/QuizReleaseControl";
import { QuizRegradeRequestsPanel } from "../components/QuizRegradeRequestsPanel";
import { HelpLink } from "../components/HelpLink";
import { InlineRouterLink } from "../components/InlineLink";
import { ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { formatCount } from "../lib/points";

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

function ReadinessCard({
  to,
  count,
  label,
  detail,
}: {
  to: string;
  count: number;
  label: string;
  detail: string;
}) {
  const className =
    "flex h-full min-h-28 flex-col rounded-md border border-slate-200 bg-slate-50 px-3 py-2 no-underline hover:border-sky-300 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600";
  const content = (
    <>
      <span className="text-xs font-semibold uppercase tracking-wide text-slate-600">
        {label}
      </span>
      <span className="mt-1 text-2xl font-semibold text-slate-900">{count}</span>
      <span className="mt-auto pt-1 text-xs text-slate-600">{detail}</span>
    </>
  );
  return (
    <li>
      {to.startsWith("#") ? (
        <a href={to} className={className}>
          {content}
        </a>
      ) : (
        <Link to={to} className={className}>
          {content}
        </Link>
      )}
    </li>
  );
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
  const [readiness, setReadiness] = useState<QuizReviewReadiness | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) return;
    try {
      const [q, c, rel, ready] = await Promise.all([
        getQuiz(courseId, qid),
        getCourse(courseId),
        getQuizRelease(courseId, qid),
        getQuizReviewReadiness(courseId, qid),
      ]);
      setQuiz(q);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setCanReleaseGrades(c.can_release_grades);
      setCanExportGrades(c.can_export_grades);
      setCourseLmsLinked(c.has_lms);
      setTimeZone(c.lms_time_zone ?? null);
      setRelease(rel);
      setReadiness(ready);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load review data."));
    }
  }, [courseId, qid]);

  const refreshReadiness = useCallback(() => {
    getQuizReviewReadiness(courseId, qid)
      .then(setReadiness)
      .catch((e) => setError(errorDetail(e, "Failed to refresh readiness counts.")));
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !quiz) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz || release === null || readiness === null) {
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
        aria-labelledby="quiz-readiness-heading"
        className="rounded-lg border border-slate-200 bg-white p-4"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 id="quiz-readiness-heading" className="text-lg font-semibold">
              Release and export readiness
            </h2>
            <p className="mt-1 max-w-3xl text-sm text-slate-600">
              {formatCount(
                readiness.fully_graded_submitted_attempts,
                "active roster learner currently has",
                "active roster learners currently have",
              )}{" "}
              a complete submitted total. Incomplete submitted attempts block
              export; in-progress work and learners without attempts are never exported or zero-filled.
            </p>
          </div>
          <p className="text-sm text-slate-600">
            <InlineRouterLink to={`/courses/${courseId}/quizzes/${quiz.id}/submissions`}>
              {formatCount(readiness.active_enrollments, "active roster learner")}
            </InlineRouterLink>{" "}
            in scope
          </p>
        </div>
        <ul className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <ReadinessCard
            to={`/courses/${courseId}/quizzes/${quiz.id}/grading?state=submitted`}
            count={readiness.submitted_attempts}
            label="Submitted attempts"
            detail="Review all submitted quiz work."
          />
          <ReadinessCard
            to={`/courses/${courseId}/quizzes/${quiz.id}/grading?state=submitted&result_status=complete`}
            count={readiness.fully_graded_submitted_attempts}
            label="Fully graded"
            detail="Complete submitted totals in export scope."
          />
          <ReadinessCard
            to={`/courses/${courseId}/quizzes/${quiz.id}/grading?state=submitted&result_status=ungraded`}
            count={readiness.incomplete_submitted_attempts}
            label="Needs manual grading"
            detail={`${formatCount(readiness.ungraded_items, "question item")} still ungraded.`}
          />
          <ReadinessCard
            to={`/courses/${courseId}/quizzes/${quiz.id}/submissions?state=in_progress`}
            count={readiness.in_progress_attempts}
            label="In progress"
            detail="Unsubmitted work becomes read-only at release."
          />
          <ReadinessCard
            to={`/courses/${courseId}/quizzes/${quiz.id}/submissions?state=no_attempt`}
            count={readiness.no_attempts}
            label="No attempt"
            detail="Active learners with no quiz attempt."
          />
          <ReadinessCard
            to="#quiz-regrade-heading"
            count={readiness.open_regrade_requests}
            label="Open regrade requests"
            detail="Pending learner requests on this quiz."
          />
        </ul>
        {courseLmsLinked && readiness.provider_ineligible_exportable_totals > 0 ? (
          <p className="mt-3 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            {formatCount(
              readiness.provider_ineligible_exportable_totals,
              "otherwise complete total is",
              "otherwise complete totals are",
            )}{" "}
            tied to a roster row that is not exportable through this course's provider identity.{" "}
            <InlineRouterLink to={`/courses/${courseId}/roster?role=student&state=active`}>
              Review active roster rows
            </InlineRouterLink>{" "}
            before relying on the LMS write.
          </p>
        ) : null}
      </section>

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
            readiness={readiness}
            onChange={(nextRelease) => {
              setRelease(nextRelease);
              void load();
            }}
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
          <QuizRegradeRequestsPanel
            courseId={courseId}
            quizId={quiz.id}
            timeZone={timeZone}
            onRequestResolved={refreshReadiness}
          />
        </section>
      ) : null}

      {isStaff ? (
        <QuizExportsPanel
          courseId={courseId}
          quiz={quiz}
          canExport={canExportGrades}
          courseLmsLinked={courseLmsLinked}
          readiness={readiness}
        />
      ) : null}
    </div>
  );
}
