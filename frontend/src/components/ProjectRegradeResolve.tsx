/**
 * Shared code-project regrade-request resolution control (P19, ADR 0071).
 *
 * Used by both the staff regrade queue (``ProjectRegradeRequestsPanel``)
 * and the attempt grading view banner (``CodeProjectAttemptPage`` via
 * ``RegradeRequestContext``). Criterion disputes resolve by re-saving
 * the ManualScore (CAS on expected_revision, same path as the attempt
 * page); test disputes resolve by triggering a forced re-execution
 * (P19-03) or denial — the request stays pending until the re-run
 * settles it.
 */

import { useEffect, useId, useMemo, useState } from "react";

import {
  resolveProjectRegradeRequest,
  type ProjectRegradeRequestDetail,
  type ProjectRegradeRequestResolveBody,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";


export interface CriterionScoreContext {
  id?: number;
  score?: string | null;
  comment?: string;
  revision?: number;
  last_grader_email?: string | null;
}

export interface TestRunContext {
  id?: number;
  status?: string;
  score?: string;
  points?: string | null;
}

function ResolveForm({
  detail,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  detail: ProjectRegradeRequestDetail;
  busy: boolean;
  error: unknown;
  onSubmit: (body: ProjectRegradeRequestResolveBody) => void;
  onCancel: () => void;
}) {
  const isTest = detail.target_kind === "test";
  const [outcome, setOutcome] = useState<
    "upheld" | "adjusted" | "denied" | "reexecute"
  >(isTest ? "reexecute" : "upheld");
  const [note, setNote] = useState("");
  const [score, setScore] = useState("");
  const [comment, setComment] = useState("");

  const scoreContext = detail.target.score as CriterionScoreContext | null;
  const expectedRevision = scoreContext?.revision ?? 0;

  const uid = useId();
  const ids = useMemo(
    () => ({
      outcome: `${uid}-outcome`,
      score: `${uid}-score`,
      comment: `${uid}-comment`,
      note: `${uid}-note`,
    }),
    [uid],
  );
  const fieldTargets = useMemo<FieldErrorTargets>(
    () => ({
      outcome: { id: ids.outcome, label: "Outcome" },
      score: { id: ids.score, label: "Score" },
      comment: { id: ids.comment, label: "Comment" },
      note: { id: ids.note, label: "Resolution note" },
    }),
    [ids],
  );
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Resolution failed.");

  useEffect(() => {
    if (error) applyApiError(error, fieldTargets, "Resolution failed.");
    else clearErrors();
  }, [error, fieldTargets, applyApiError, clearErrors]);

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !note.trim()) return;
    const body: ProjectRegradeRequestResolveBody =
      outcome === "adjusted"
        ? {
            outcome,
            note: note.trim(),
            expected_revision: expectedRevision,
            score: score.trim() || null,
            ...(comment.trim() ? { comment: comment.trim() } : {}),
          }
        : { outcome, note: note.trim() };
    onSubmit(body);
  }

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
            id={ids.outcome}
            value={outcome}
            onChange={(e) =>
              setOutcome(
                e.target.value as "upheld" | "adjusted" | "denied" | "reexecute",
              )
            }
            className="rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            {isTest ? (
              <>
                <option value="reexecute">
                  Re-execute tests — re-run the attempt
                </option>
                <option value="denied">Denied — request is not eligible</option>
              </>
            ) : (
              <>
                <option value="upheld">Upheld — original score stands</option>
                <option value="adjusted">Adjusted — change the score</option>
                <option value="denied">Denied — request is not eligible</option>
              </>
            )}
          </select>
        </label>
      </div>
      {outcome === "reexecute" ? (
        <p className="rounded border border-amber-200 bg-amber-50 px-2 py-1.5 text-xs text-amber-900">
          This re-runs <strong>all</strong> of the attempt's tests under the
          current published version — other tests' outcomes may change too.
          The request settles automatically once the new run lands.
        </p>
      ) : null}
      {outcome === "adjusted" ? (
        <div className="flex flex-wrap gap-3">
          <label className="text-xs font-medium text-slate-700">
            Score{" "}
            <input
              type="text"
              inputMode="decimal"
              id={ids.score}
              value={score}
              onChange={(e) => {
                setScore(e.target.value);
                clearFieldError("score");
              }}
              {...fieldErrorProps(ids.score, fieldErrors.score)}
              required
              className="w-28 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
            <FieldErrors id={ids.score} messages={fieldErrors.score} className="mt-1 space-y-0.5 text-xs text-red-700" />
          </label>
          <label className="min-w-48 flex-1 text-xs font-medium text-slate-700">
            Comment{" "}
            <input
              type="text"
              id={ids.comment}
              value={comment}
              onChange={(e) => {
                setComment(e.target.value);
                clearFieldError("comment");
              }}
              {...fieldErrorProps(ids.comment, fieldErrors.comment)}
              placeholder="keep current comment"
              className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
            <FieldErrors id={ids.comment} messages={fieldErrors.comment} className="mt-1 space-y-0.5 text-xs text-red-700" />
          </label>
        </div>
      ) : null}
      <label className="block text-xs font-medium text-slate-700">
        Resolution note (required — visible to the student)
        <textarea
          id={ids.note}
          value={note}
          onChange={(e) => {
            setNote(e.target.value);
            clearFieldError("note");
          }}
          {...fieldErrorProps(ids.note, fieldErrors.note)}
          rows={2}
          maxLength={4000}
          required
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
        />
        <FieldErrors id={ids.note} messages={fieldErrors.note} className="mt-1 space-y-0.5 text-xs text-red-700" />
      </label>
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-xs text-red-700" />
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !note.trim() || (outcome === "adjusted" && !score.trim())}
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
 * request snapshot (a stale ``expected_revision`` 409 means the score
 * moved).
 */
export function ProjectRegradeResolveControls({
  courseId,
  projectId,
  detail,
  onResolved,
  onStale,
  showResolutionNote = true,
}: {
  courseId: string;
  projectId: number;
  detail: ProjectRegradeRequestDetail;
  onResolved: (updated: ProjectRegradeRequestDetail) => void;
  onStale?: () => void;
  /** Set false when the surrounding banner already shows the note. */
  showResolutionNote?: boolean;
}) {
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState<unknown>(null);
  const [showResolve, setShowResolve] = useState(false);

  async function submitResolve(body: ProjectRegradeRequestResolveBody) {
    setResolving(true);
    setResolveError(null);
    try {
      const updated = await resolveProjectRegradeRequest(
        courseId,
        projectId,
        detail.id,
        body,
      );
      setShowResolve(false);
      onResolved(updated);
    } catch (e) {
      setResolveError(e);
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

  // Remount the form whenever the target snapshot moves so the CAS
  // revision and initialized fields never diverge (see ExamRegradeResolve).
  const scoreRevision =
    (detail.target.score as CriterionScoreContext | null)?.revision ?? "none";
  const formKey = `${detail.id}:${scoreRevision}:${detail.target.version_id ?? "none"}`;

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
