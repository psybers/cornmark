import { useState } from "react";

import {
  ApiError,
  releaseQuiz,
  type QuizReleaseState,
} from "../api/client";
import { formatDateTimeInTimeZone } from "../lib/timezone";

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
  onChange,
}: {
  courseId: string;
  quizId: number;
  release: QuizReleaseState | null;
  onChange: (r: QuizReleaseState) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (release?.released) {
    return (
      <p className="text-sm text-green-800">
        Grades released
        {release.released_at ? ` ${formatDateTimeInTimeZone(release.released_at, null)}` : ""}
        {release.released_by ? ` by ${release.released_by}` : ""} — learners can now see
        their scores. This cannot be undone.
      </p>
    );
  }

  const doRelease = async () => {
    setBusy(true);
    setError(null);
    try {
      onChange(await releaseQuiz(courseId, quizId));
      setConfirming(false);
    } catch (e) {
      setError(errorDetail(e, "Could not release grades."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      {confirming ? (
        <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm">
          <p className="mb-2">
            Release all current grades to learners? They will see per-question
            scores and comments. This cannot be undone.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void doRelease()}
              className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
            >
              {busy ? "Releasing…" : "Yes, release grades"}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setConfirming(true)}
          className="rounded border border-sky-700 px-3 py-1.5 text-sm font-medium text-sky-800 hover:bg-sky-50"
        >
          Release grades to learners
        </button>
      )}
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
    </div>
  );
}
