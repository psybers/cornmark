/**
 * Learner-facing regrade-request status + dispute form (P19, ADR 0071).
 *
 * Shared by the exam grade view and the code-project results view: shows
 * the latest request's status and student-visible resolution note, and
 * offers the file/re-dispute action when the domain allows it (no open
 * request; any resolved request may be re-disputed).
 */

import { useState, type FormEvent } from "react";

export interface RegradeRequestSummaryLike {
  id: number;
  status: string;
  resolution_note: string;
  created_at: string;
  resolved_at: string | null;
}

const STATUS_LABEL: Record<string, string> = {
  pending: "Regrade requested — under review",
  upheld: "Regrade request upheld",
  adjusted: "Grade adjusted",
  denied: "Regrade request denied",
};

const STATUS_CLASS: Record<string, string> = {
  pending: "border-amber-300 bg-amber-50 text-amber-800",
  upheld: "border-emerald-300 bg-emerald-50 text-emerald-800",
  adjusted: "border-emerald-300 bg-emerald-50 text-emerald-800",
  denied: "border-slate-300 bg-slate-100 text-slate-600",
};

export function regradeStatusLabel(status: string): string {
  return STATUS_LABEL[status] ?? `Regrade request ${status}`;
}

export function RegradeRequestStatus({
  summary,
  canDispute,
  onDispute,
}: {
  summary: RegradeRequestSummaryLike | null | undefined;
  canDispute: boolean;
  onDispute: () => void;
}) {
  return (
    <div className="mt-2 space-y-1.5">
      {summary ? (
        <div className="space-y-1">
          <span
            className={`inline-block rounded-full border px-2 py-0.5 text-xs font-medium ${
              STATUS_CLASS[summary.status] ?? "border-slate-300 bg-slate-100 text-slate-600"
            }`}
          >
            {regradeStatusLabel(summary.status)}
          </span>
          {summary.resolution_note ? (
            <p className="text-xs text-slate-600">
              <span className="font-medium">Note from staff:</span>{" "}
              {summary.resolution_note}
            </p>
          ) : null}
          {summary.status !== "pending" && canDispute ? (
            <button
              type="button"
              onClick={onDispute}
              className="text-xs text-sky-700 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
            >
              Request another regrade
            </button>
          ) : null}
        </div>
      ) : canDispute ? (
        <button
          type="button"
          onClick={onDispute}
          className="text-xs text-sky-700 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Request a regrade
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
  error: string | null;
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState("");

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const cleaned = reason.trim();
    if (!cleaned || busy) return;
    onSubmit(cleaned);
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="mt-2 space-y-2 rounded border border-slate-200 bg-slate-50 p-3"
      aria-label={`Regrade request for ${itemLabel}`}
    >
      <label htmlFor="regrade-reason" className="block text-xs font-medium text-slate-700">
        Why should this grade be reviewed? (required — visible to staff)
      </label>
      <textarea
        id="regrade-reason"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        rows={3}
        maxLength={4000}
        required
        className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
      />
      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : null}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !reason.trim()}
          className="rounded bg-sky-700 px-3 py-1 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {busy ? "Submitting…" : "Submit request"}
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
