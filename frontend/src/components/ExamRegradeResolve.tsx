/**
 * Shared exam regrade-request resolution control (P19, ADR 0071).
 *
 * Used by both the staff regrade queue (``ExamRegradeRequestsPanel``) and
 * the grading workspace banner (``GradingPage`` via
 * ``RegradeRequestContext``). ``adjusted`` re-saves the grading result
 * through the same CAS path as the grading workspace — expected_revision
 * comes from the request's current target snapshot and a stale save
 * surfaces the server's conflict message via ``onStale``.
 */

import { useEffect, useId, useMemo, useState } from "react";

import {
  resolveExamRegradeRequest,
  type ExamRegradeRequestDetail,
  type ExamRegradeRequestResolveBody,
  type ExamRegradeResolutionOutcome,
} from "../api/client";
import { formatPoints } from "../lib/points";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";

function ResolveForm({
  detail,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  detail: ExamRegradeRequestDetail;
  busy: boolean;
  error: unknown;
  onSubmit: (body: ExamRegradeRequestResolveBody) => void;
  onCancel: () => void;
}) {
  const [outcome, setOutcome] = useState<ExamRegradeResolutionOutcome>("upheld");
  const [note, setNote] = useState("");
  const [adjustment, setAdjustment] = useState("");
  const [comment, setComment] = useState("");
  const [manualScore, setManualScore] = useState("");
  const rubricItems = detail.target.rubric_items ?? [];
  const initialItemIds = rubricItems.filter((i) => i.selected).map((i) => i.id);
  const [selectedItemIds, setSelectedItemIds] = useState<number[]>(initialItemIds);

  const uid = useId();
  const ids = useMemo(
    () => ({
      outcome: `${uid}-outcome`,
      adjustment: `${uid}-adjustment`,
      manualScore: `${uid}-manual-score`,
      comment: `${uid}-comment`,
      note: `${uid}-note`,
    }),
    [uid],
  );
  const fieldTargets = useMemo<FieldErrorTargets>(
    () => ({
      outcome: { id: ids.outcome, label: "Outcome" },
      adjustment: { id: ids.adjustment, label: "Point adjustment" },
      manual_score: { id: ids.manualScore, label: "Manual score" },
      comment: { id: ids.comment, label: "Student comment" },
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

  const isManual = detail.question.scoring_mode === "manual";
  const expectedRevision =
    detail.target.result_id !== null ? (detail.target.revision ?? 0) : 0;

  const itemsChanged =
    selectedItemIds.length !== initialItemIds.length ||
    selectedItemIds.some((id) => !initialItemIds.includes(id));
  const hasGradingInput =
    adjustment.trim() !== "" ||
    comment.trim() !== "" ||
    (isManual && manualScore.trim() !== "") ||
    itemsChanged;

  function toggleItem(id: number) {
    setSelectedItemIds((prev) =>
      prev.includes(id) ? prev.filter((i) => i !== id) : [...prev, id],
    );
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !note.trim()) return;
    if (outcome === "adjusted" && !hasGradingInput) return;
    const body: ExamRegradeRequestResolveBody = {
      outcome,
      note: note.trim(),
      ...(outcome === "adjusted"
        ? {
            expected_revision: expectedRevision,
            ...(rubricItems.length > 0 ? { selected_item_ids: selectedItemIds } : {}),
            ...(adjustment.trim() ? { adjustment: adjustment.trim() } : {}),
            ...(comment.trim() ? { comment: comment.trim() } : {}),
            ...(isManual && manualScore.trim()
              ? { manual_score: manualScore.trim() }
              : {}),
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
            id={ids.outcome}
            value={outcome}
            onChange={(e) =>
              setOutcome(e.target.value as ExamRegradeResolutionOutcome)
            }
            className="rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            <option value="upheld">Upheld — original grade stands</option>
            <option value="adjusted">Adjusted — change the grade</option>
            <option value="denied">Denied — request is not eligible</option>
          </select>
        </label>
      </div>
      {outcome === "adjusted" && rubricItems.length > 0 ? (
        <fieldset className="text-xs font-medium text-slate-700">
          <legend className="mb-1">Rubric items applied</legend>
          <ul className="grid max-h-40 gap-1 overflow-y-auto rounded border border-slate-200 bg-white p-2 sm:grid-cols-2">
            {rubricItems.map((item) => (
              <li key={item.id}>
                <label className="flex items-start gap-2 font-normal">
                  <input
                    type="checkbox"
                    checked={selectedItemIds.includes(item.id)}
                    onChange={() => toggleItem(item.id)}
                    className="mt-0.5"
                  />
                  <span>
                    {item.group ? (
                      <span className="text-slate-600">{item.group} · </span>
                    ) : null}
                    {item.title}
                    {item.points !== null ? (
                      <span className="text-slate-600"> ({formatPoints(item.points)})</span>
                    ) : null}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
      ) : null}
      {outcome === "adjusted" ? (
        <div className="flex flex-wrap gap-3">
          <label className="text-xs font-medium text-slate-700">
            Point adjustment{" "}
            <input
              type="text"
              inputMode="decimal"
              id={ids.adjustment}
              value={adjustment}
              onChange={(e) => {
                setAdjustment(e.target.value);
                clearFieldError("adjustment");
              }}
              {...fieldErrorProps(ids.adjustment, fieldErrors.adjustment)}
              placeholder="0.00"
              className="w-24 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
            <FieldErrors id={ids.adjustment} messages={fieldErrors.adjustment} className="mt-1 space-y-0.5 text-xs text-red-700" />
          </label>
          {isManual ? (
            <label className="text-xs font-medium text-slate-700">
              Manual score{" "}
              <input
                type="text"
                inputMode="decimal"
                id={ids.manualScore}
                value={manualScore}
                onChange={(e) => {
                  setManualScore(e.target.value);
                  clearFieldError("manual_score");
                }}
                {...fieldErrorProps(ids.manualScore, fieldErrors.manual_score)}
                placeholder="keep current"
                className="w-28 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
              />
              <FieldErrors id={ids.manualScore} messages={fieldErrors.manual_score} className="mt-1 space-y-0.5 text-xs text-red-700" />
            </label>
          ) : null}
          <label className="min-w-48 flex-1 text-xs font-medium text-slate-700">
            Student comment{" "}
            <input
              type="text"
              id={ids.comment}
              value={comment}
              onChange={(e) => {
                setComment(e.target.value);
                clearFieldError("comment");
              }}
              {...fieldErrorProps(ids.comment, fieldErrors.comment)}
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
export function ExamRegradeResolveControls<
  TDetail extends ExamRegradeRequestDetail = ExamRegradeRequestDetail,
>({
  courseId,
  assignmentId,
  detail,
  onResolved,
  onStale,
  showResolutionNote = true,
  resolveRequest,
}: {
  courseId: string;
  assignmentId: number;
  detail: TDetail;
  onResolved: (updated: TDetail) => void;
  onStale?: () => void;
  /** Set false when the surrounding banner already shows the note. */
  showResolutionNote?: boolean;
  /** Override the resolve call for domains with their own endpoint
   * (PDF assignments, ADR 0115); defaults to the exam endpoint. */
  resolveRequest?: (
    requestId: number,
    body: ExamRegradeRequestResolveBody,
  ) => Promise<TDetail>;
}) {
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState<unknown>(null);
  const [showResolve, setShowResolve] = useState(false);

  async function submitResolve(body: ExamRegradeRequestResolveBody) {
    setResolving(true);
    setResolveError(null);
    try {
      const updated = resolveRequest
        ? await resolveRequest(detail.id, body)
        : // The default exam path only runs when TDetail is the exam
          // detail type (callers without resolveRequest).
          ((await resolveExamRegradeRequest(
            courseId,
            assignmentId,
            detail.id,
            body,
          )) as TDetail);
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

  // Remount the form whenever the target snapshot moves (e.g. the grade
  // was saved elsewhere while the form was open, or a stale-CAS refresh
  // bumped the revision) so initialized rubric selections and the CAS
  // token never diverge.
  const formKey = `${detail.id}:${detail.target.result_id ?? "none"}:${detail.target.revision ?? 0}`;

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
