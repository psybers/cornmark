import { useState } from "react";

import {
  ApiError,
  releaseQuiz,
  type QuizReleaseState,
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
  onChange,
}: {
  courseId: string;
  quizId: number;
  release: QuizReleaseState | null;
  timeZone?: string | null;
  courseLmsLinked: boolean;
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
        <p>
          {`Release all current grades to learners? They will see per-question scores and comments. ${courseLmsLinked ? "This does not send anything to the LMS and cannot be undone." : "This cannot be undone."}`}
        </p>
      }
      busy={busy}
      error={error}
      onConfirm={() => void doRelease()}
    />
  );
}
