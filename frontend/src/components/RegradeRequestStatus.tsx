/**
 * Learner-facing regrade-request history + dispute form (P19, ADR 0071).
 *
 * Shared by the exam grade view, the quiz grade view, and the
 * code-project results view: shows every request on the item
 * oldest-first — the learner's request text, status,
 * student-visible resolution note, and timestamps — and offers the
 * file/re-dispute action when the domain
 * allows it (no open request; any resolved request may be re-disputed).
 */

import { useEffect, useId, useMemo, useState, type FormEvent } from "react";

import { formatDateTimeInTimeZone } from "../lib/timezone";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";

export interface RegradeRequestSummaryLike {
  id: number;
  reason: string;
  status: string;
  resolution_note: string;
  created_at: string;
  resolved_at: string | null;
}

// Short title-case pills, consistent with the access-state and
// submission-state badges; the surrounding "Your request" / resolution
// rows supply the regrade context.
const STATUS_LABEL: Record<string, string> = {
  pending: "Pending",
  upheld: "Upheld",
  adjusted: "Adjusted",
  denied: "Denied",
};

const STATUS_CLASS: Record<string, string> = {
  pending: "border-amber-300 bg-amber-50 text-amber-800",
  upheld: "border-emerald-300 bg-emerald-50 text-emerald-800",
  adjusted: "border-emerald-300 bg-emerald-50 text-emerald-800",
  denied: "border-slate-300 bg-slate-100 text-slate-600",
};

export function regradeStatusLabel(status: string): string {
  return STATUS_LABEL[status] ?? status;
}

export function hasRegradeRequestContent(
  summaries: RegradeRequestSummaryLike[] | null | undefined,
  canDispute: boolean,
): boolean {
  const history = summaries ?? [];
  const latest = history.length > 0 ? history[history.length - 1] : null;
  return (
    history.length > 0 ||
    (canDispute && (latest === null || latest.status !== "pending"))
  );
}

function RegradeRequestEntry({
  summary,
  timeZone,
}: {
  summary: RegradeRequestSummaryLike;
  timeZone: string | null;
}) {
  return (
    <div className="space-y-1">
      <span
        className={`inline-block rounded-full border px-2 py-0.5 text-xs font-medium ${
          STATUS_CLASS[summary.status] ?? "border-slate-300 bg-slate-100 text-slate-600"
        }`}
      >
        {regradeStatusLabel(summary.status)}
      </span>
      <p className="text-xs text-slate-600">
        <span className="font-medium">Your request:</span> {summary.reason}
      </p>
      {summary.resolution_note ? (
        <p className="text-xs text-slate-600">
          <span className="font-medium">Note from staff:</span>{" "}
          {summary.resolution_note}
        </p>
      ) : null}
      <p className="text-xs text-slate-400">
        Requested {formatDateTimeInTimeZone(summary.created_at, timeZone)}
        {summary.resolved_at
          ? ` · resolved ${formatDateTimeInTimeZone(summary.resolved_at, timeZone)}`
          : ""}
      </p>
    </div>
  );
}

export function RegradeRequestStatus({
  summaries,
  canDispute,
  onDispute,
  timeZone = null,
}: {
  /** Full request history for the item, oldest first. */
  summaries: RegradeRequestSummaryLike[] | null | undefined;
  canDispute: boolean;
  onDispute: () => void;
  /** Course timezone used for learner-visible request timestamps. */
  timeZone?: string | null;
}) {
  const history = summaries ?? [];
  const latest = history.length > 0 ? history[history.length - 1] : null;
  const mayDispute = canDispute && (latest === null || latest.status !== "pending");
  if (!hasRegradeRequestContent(history, canDispute)) return null;
  return (
    <div className="mt-2 space-y-1.5">
      {history.length > 0 ? (
        <div className="space-y-2">
          {history.length > 1 ? (
            <p className="text-xs font-medium uppercase tracking-wide text-slate-400">
              Regrade history
            </p>
          ) : null}
          {history.map((summary) => (
            <RegradeRequestEntry key={summary.id} summary={summary} timeZone={timeZone} />
          ))}
        </div>
      ) : null}
      {mayDispute ? (
        <button
          type="button"
          onClick={onDispute}
          className="text-xs text-sky-700 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          {latest === null ? "Request a regrade" : "Request another regrade"}
        </button>
      ) : null}
    </div>
  );
}

export function RegradeDisputeForm({
  itemLabel,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  itemLabel: string;
  busy: boolean;
  error: unknown;
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState("");
  const reasonId = useId();
  const fieldTargets = useMemo<FieldErrorTargets>(
    () => ({ reason: { id: reasonId, label: "Regrade request reason" } }),
    [reasonId],
  );
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Could not file the request.");

  useEffect(() => {
    if (error) applyApiError(error, fieldTargets, "Could not file the request.");
    else clearErrors();
  }, [error, fieldTargets, applyApiError, clearErrors]);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const cleaned = reason.trim();
    if (!cleaned || busy) return;
    onSubmit(cleaned);
  }

  return (
    <form
      onSubmit={handleSubmit}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !busy) {
          e.preventDefault();
          onCancel();
        }
      }}
      className="relative mt-2 space-y-2 rounded border border-slate-200 bg-slate-50 p-3"
      aria-label={`Regrade request for ${itemLabel}`}
    >
      <button
        type="button"
        onClick={onCancel}
        disabled={busy}
        aria-label="Cancel regrade request"
        className="absolute right-1.5 top-1.5 rounded px-1.5 py-0.5 text-sm leading-none text-slate-500 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50"
      >
        ×
      </button>
      <label htmlFor={reasonId} className="block pr-6 text-xs font-medium text-slate-700">
        Why should this grade be reviewed? (required — visible to staff)
      </label>
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-xs text-red-700" />
      <textarea
        autoFocus
        id={reasonId}
        value={reason}
        onChange={(e) => {
          setReason(e.target.value);
          clearFieldError("reason");
        }}
        {...fieldErrorProps(reasonId, fieldErrors.reason)}
        rows={3}
        maxLength={4000}
        required
        className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
      />
      <FieldErrors id={reasonId} messages={fieldErrors.reason} className="mt-1 space-y-0.5 text-xs text-red-700" />
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !reason.trim()}
          className="rounded bg-sky-700 px-3 py-1 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {busy ? "Submitting…" : "Submit request"}
        </button>
      </div>
    </form>
  );
}
