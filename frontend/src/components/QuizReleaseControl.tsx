import { useState } from "react";

import {
  ApiError,
  releaseQuiz,
  type QuizReleaseState,
  type QuizReviewReadiness,
} from "../api/client";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { ConfirmAction } from "./ConfirmAction";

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

/** Finalize-and-publish control (permanent-open, ProjectRelease parity). */
export function QuizReleaseControl({
  courseId,
  quizId,
  release,
  timeZone = null,
  courseLmsLinked,
  readiness = null,
  onChange,
}: {
  courseId: string;
  quizId: number;
  release: QuizReleaseState | null;
  timeZone?: string | null;
  courseLmsLinked: boolean;
  readiness?: QuizReviewReadiness | null;
  onChange: (r: QuizReleaseState) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (release?.released) {
    return (
      <p className="text-sm text-green-800">
        Grades released to learners
        {release.released_at ? ` on ${formatDateTimeInTimeZone(release.released_at, timeZone)}` : ""}
        {release.released_by ? ` by ${release.released_by}` : ""}. Learners can now see
        their scores. Grades cannot be un-released.
      </p>
    );
  }

  const doRelease = async () => {
    setBusy(true);
    setError(null);
    try {
      onChange(await releaseQuiz(courseId, quizId));
    } catch (e) {
      setError(errorDetail(e, "Could not release grades."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ConfirmAction
      actionLabel="Release grades to learners"
      confirmLabel="Yes, release grades"
      busyLabel="Releasing…"
      description={
        <div className="space-y-2">
          <p>
            {`Release all current grades to learners? They will see per-question scores and comments. ${courseLmsLinked ? "This does not send anything to the LMS and cannot be undone." : "This cannot be undone."}`}
          </p>
          {readiness ? (
            <ul className="list-disc space-y-1 pl-5">
              <li>
                Submitted attempts: {readiness.submitted_attempts}; fully graded submitted attempts:{" "}
                {readiness.fully_graded_submitted_attempts}.
              </li>
              <li>
                In-progress attempts: {readiness.in_progress_attempts}; they become read-only
                and unsubmittable when release closes the quiz.
              </li>
              <li>
                Active roster learners with no attempt: {readiness.no_attempts}; they receive
                no score and nothing is zero-filled.
              </li>
              <li>
                Ungraded question items: {readiness.ungraded_items}; ungraded work is not treated
                as zero.
              </li>
            </ul>
          ) : null}
        </div>
      }
      busy={busy}
      error={error}
      onConfirm={() => void doRelease()}
    />
  );
}
