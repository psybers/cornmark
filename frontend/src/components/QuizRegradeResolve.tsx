/**
 * Shared quiz regrade-request resolution control (ADR 0085).
 *
 * Used by both the staff regrade queue (``QuizRegradeRequestsPanel``)
 * and the quiz question grading view banner (``QuizQuestionGradePage``
 * via ``RegradeRequestContext``). ``adjusted`` re-saves the grade
 * through the same CAS path as the grading UI — expected_revision
 * comes from the request's current grade snapshot and a stale save
 * surfaces the server's conflict message via ``onStale``.
 */

import { useState } from "react";

import {
  ApiError,
  resolveQuizRegradeRequest,
  type QuizRegradeRequestDetail,
  type QuizRegradeRequestResolveBody,
  type QuizRegradeResolutionOutcome,
} from "../api/client";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function ResolveForm({
  detail,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  detail: QuizRegradeRequestDetail;
  busy: boolean;
  error: string | null;
  onSubmit: (body: QuizRegradeRequestResolveBody) => void;
  onCancel: () => void;
}) {
  const [outcome, setOutcome] = useState<QuizRegradeResolutionOutcome>("upheld");
  const [note, setNote] = useState("");
  const [points, setPoints] = useState("");
  const [comment, setComment] = useState(detail.target.grade?.comment ?? "");
  const [excluded, setExcluded] = useState<boolean | null>(null);
  const grade = detail.target.grade;
  const expectedRevision = grade?.revision ?? 0;
  // The checkbox shows the effective state (untouched = current grade);
  // only an actual change is sent so absent still preserves server-side.
  const initialExcluded = grade?.state === "excluded";
  const excludedChanged = excluded !== null && excluded !== initialExcluded;

  const pointsChanged = points.trim() !== "";
  const commentChanged = comment.trim() !== (grade?.comment ?? "").trim();
  const hasGradingInput = pointsChanged || commentChanged || excludedChanged;

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !note.trim()) return;
    if (outcome === "adjusted" && !hasGradingInput) return;
    const body: QuizRegradeRequestResolveBody = {
      outcome,
      note: note.trim(),
      ...(outcome === "adjusted"
        ? {
            expected_revision: expectedRevision,
            ...(pointsChanged ? { points: points.trim() } : {}),
            ...(commentChanged ? { comment: comment.trim() } : {}),
            ...(excludedChanged ? { excluded: excluded === true } : {}),
          }
        : {}),
    };
    onSubmit(body);
  }

  const adjustedMissingInput =
    outcome === "adjusted" && !hasGradingInput ? "Add at least one grading change." : null;

  return (
    <form
      onSubmit={handleSubmit}
      className="mt-3 space-y-2 rounded border border-slate-200 bg-slate-50 p-3"
      aria-label={`Resolve regrade request ${detail.id}`}
    >
      <div className="flex flex-wrap items-center gap-3">
        <label className="text-xs font-medium text-slate-700">
          Outcome{" "}
          <select
            value={outcome}
            onChange={(e) => setOutcome(e.target.value as QuizRegradeResolutionOutcome)}
            className="rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            <option value="upheld">Upheld — original grade stands</option>
            <option value="adjusted">Adjusted — change the grade</option>
            <option value="denied">Denied — request is not eligible</option>
          </select>
        </label>
      </div>
      {outcome === "adjusted" ? (
        <div className="flex flex-wrap gap-3">
          <label className="text-xs font-medium text-slate-700">
            Points{" "}
            <input
              type="text"
              inputMode="decimal"
              value={points}
              onChange={(e) => setPoints(e.target.value)}
              placeholder={grade?.points ?? "keep current"}
              className="w-24 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
          </label>
          <label className="min-w-48 flex-1 text-xs font-medium text-slate-700">
            Student comment{" "}
            <input
              type="text"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={excluded ?? initialExcluded}
              onChange={(e) => setExcluded(e.target.checked)}
            />
            Exclude question
          </label>
        </div>
      ) : null}
      <label className="block text-xs font-medium text-slate-700">
        Resolution note (required — visible to the student)
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          rows={2}
          maxLength={4000}
          required
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
        />
      </label>
      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : null}
      {adjustedMissingInput ? (
        <p className="text-xs text-amber-700">{adjustedMissingInput}</p>
      ) : null}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !note.trim() || Boolean(adjustedMissingInput)}
          className="rounded bg-sky-700 px-3 py-1 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {busy ? "Resolving…" : "Resolve request"}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={busy}
          className="rounded border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-100 disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}

/**
 * Resolve button + form for a pending request, or the stored resolution
 * note for a settled one. ``onResolved`` receives the updated detail;
 * ``onStale`` fires after a failed submit so the parent can refresh the
 * request snapshot (a stale ``expected_revision`` 409 means the grade
 * moved).
 */
export function QuizRegradeResolveControls({
  courseId,
  quizId,
  detail,
  onResolved,
  onStale,
  showResolutionNote = true,
}: {
  courseId: string;
  quizId: number;
  detail: QuizRegradeRequestDetail;
  onResolved: (updated: QuizRegradeRequestDetail) => void;
  onStale?: () => void;
  /** Set false when the surrounding banner already shows the note. */
  showResolutionNote?: boolean;
}) {
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState<string | null>(null);
  const [showResolve, setShowResolve] = useState(false);

  async function submitResolve(body: QuizRegradeRequestResolveBody) {
    setResolving(true);
    setResolveError(null);
    try {
      const updated = await resolveQuizRegradeRequest(
        courseId,
        quizId,
        detail.id,
        body,
      );
      setShowResolve(false);
      onResolved(updated);
    } catch (e) {
      setResolveError(errorMessage(e, "Resolution failed."));
      onStale?.();
    } finally {
      setResolving(false);
    }
  }

  if (detail.status !== "pending") {
    return showResolutionNote && detail.resolution_note ? (
      <p className="text-xs text-slate-600">
        <span className="font-medium">Resolution note:</span>{" "}
        {detail.resolution_note}
      </p>
    ) : null;
  }

  // Remount the form whenever the target grade snapshot moves so the
  // CAS revision and initialized fields never diverge.
  const formKey = `${detail.id}:${detail.target.grade?.id ?? "none"}:${detail.target.grade?.revision ?? 0}`;

  return showResolve ? (
    <ResolveForm
      key={formKey}
      detail={detail}
      busy={resolving}
      error={resolveError}
      onSubmit={(body) => void submitResolve(body)}
      onCancel={() => setShowResolve(false)}
    />
  ) : (
    <button
      type="button"
      onClick={() => setShowResolve(true)}
      className="rounded border border-sky-600 px-3 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600"
    >
      Resolve
    </button>
  );
}
