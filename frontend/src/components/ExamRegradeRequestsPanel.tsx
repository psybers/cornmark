/**
 * Staff regrade-request queue for one exam assignment (P19, ADR 0071).
 *
 * Course members (instructors + TAs) review learner disputes per
 * question: pending requests expand to show the dispute reason, the
 * pinned target context, the append-only event history, and the
 * resolution form. ``adjusted`` re-saves the grading result through the
 * same CAS path as the grading workspace — expected_revision comes from
 * the request's current target snapshot and a stale save surfaces the
 * server's conflict message.
 */

import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  getExamRegradeRequest,
  listExamRegradeRequests,
  resolveExamRegradeRequest,
  type ExamRegradeRequestDetail,
  type ExamRegradeRequestStatus,
  type ExamRegradeRequestSummary,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "./states";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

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

function StatusChip({ status }: { status: string }) {
  return (
    <span
      className={`rounded-full border px-2 py-0.5 text-xs font-medium ${
        STATUS_CLASS[status] ?? "border-slate-300 bg-slate-100 text-slate-600"
      }`}
    >
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

function ResolveForm({
  detail,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  detail: ExamRegradeRequestDetail;
  busy: boolean;
  error: string | null;
  onSubmit: (body: {
    outcome: ExamRegradeRequestStatus;
    note: string;
    expected_revision?: number;
    adjustment?: string;
    comment?: string;
    manual_score?: string | null;
  }) => void;
  onCancel: () => void;
}) {
  const [outcome, setOutcome] = useState<ExamRegradeRequestStatus>("upheld");
  const [note, setNote] = useState("");
  const [adjustment, setAdjustment] = useState("");
  const [comment, setComment] = useState("");
  const [manualScore, setManualScore] = useState("");

  const isManual = detail.question.scoring_mode === "manual";
  const expectedRevision =
    detail.target.result_id !== null ? (detail.target.revision ?? 0) : 0;

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !note.trim()) return;
    const body: Parameters<typeof onSubmit>[0] = {
      outcome,
      note: note.trim(),
      ...(outcome === "adjusted"
        ? {
            expected_revision: expectedRevision,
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
            onChange={(e) => setOutcome(e.target.value as ExamRegradeRequestStatus)}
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
            Point adjustment{" "}
            <input
              type="text"
              inputMode="decimal"
              value={adjustment}
              onChange={(e) => setAdjustment(e.target.value)}
              placeholder="0.00"
              className="w-24 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
          </label>
          {isManual ? (
            <label className="text-xs font-medium text-slate-700">
              Manual score{" "}
              <input
                type="text"
                inputMode="decimal"
                value={manualScore}
                onChange={(e) => setManualScore(e.target.value)}
                placeholder="keep current"
                className="w-28 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
              />
            </label>
          ) : null}
          <label className="min-w-48 flex-1 text-xs font-medium text-slate-700">
            Student comment{" "}
            <input
              type="text"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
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
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !note.trim()}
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

function RequestDetail({
  courseId,
  assignmentId,
  requestId,
  onResolved,
}: {
  courseId: string;
  assignmentId: number;
  requestId: number;
  onResolved: () => void;
}) {
  const [detail, setDetail] = useState<ExamRegradeRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState<string | null>(null);
  const [showResolve, setShowResolve] = useState(false);

  const load = useCallback(() => {
    getExamRegradeRequest(courseId, assignmentId, requestId)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e, "Could not load request detail.")));
  }, [courseId, assignmentId, requestId]);

  useEffect(() => {
    load();
  }, [load]);

  async function submitResolve(body: Parameters<typeof resolveExamRegradeRequest>[3]) {
    setResolving(true);
    setResolveError(null);
    try {
      const updated = await resolveExamRegradeRequest(
        courseId,
        assignmentId,
        requestId,
        body,
      );
      setDetail(updated);
      setShowResolve(false);
      onResolved();
    } catch (e) {
      setResolveError(errorMessage(e, "Resolution failed."));
      // A stale expected_revision 409 means the result moved; refresh
      // the target snapshot so the form's CAS token is current.
      load();
    } finally {
      setResolving(false);
    }
  }

  if (error) {
    return (
      <p role="alert" className="mt-2 text-xs text-red-700">
        {error}
      </p>
    );
  }
  if (!detail) {
    return <LoadingState label="Loading request…" />;
  }

  return (
    <div className="mt-3 space-y-3 border-t border-slate-100 pt-3 text-sm">
      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          Student dispute
        </p>
        <p className="mt-1 whitespace-pre-wrap text-slate-800">{detail.reason}</p>
        {detail.previous_request_id !== null ? (
          <p className="mt-1 text-xs text-slate-500">
            Re-dispute of request #{detail.previous_request_id}.
          </p>
        ) : null}
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          Current grading state
        </p>
        <p className="mt-1 text-slate-700">
          {detail.target.result_id !== null
            ? `Score ${detail.target.score ?? "—"} · result revision ${detail.target.revision ?? "—"}`
            : "No grading result on the current attempt yet."}
          {detail.target.last_grader_email
            ? ` · last graded by ${detail.target.last_grader_email}`
            : ""}
        </p>
        {detail.superseded ? (
          <p className="mt-1 text-xs text-amber-700">
            The attempt this request was filed on has been superseded; the
            resolution applies to the student's current attempt.
          </p>
        ) : null}
      </div>

      {detail.events.length > 0 ? (
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            History
          </p>
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {detail.events.map((event) => (
              <li key={event.id}>
                {new Date(event.created_at).toLocaleString()} · {event.kind}
                {event.kind === "resolved" &&
                typeof event.payload?.outcome === "string"
                  ? ` — ${event.payload.outcome}`
                  : ""}
                {event.kind === "resolved" &&
                typeof event.payload?.note === "string" &&
                event.payload.note
                  ? `: ${event.payload.note}`
                  : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {detail.status === "pending" ? (
        showResolve ? (
          <ResolveForm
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
        )
      ) : detail.resolution_note ? (
        <p className="text-xs text-slate-600">
          <span className="font-medium">Resolution note:</span>{" "}
          {detail.resolution_note}
        </p>
      ) : null}
    </div>
  );
}

export function ExamRegradeRequestsPanel({
  courseId,
  assignmentId,
}: {
  courseId: string;
  assignmentId: number;
}) {
  const [requests, setRequests] = useState<ExamRegradeRequestSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    listExamRegradeRequests(courseId, assignmentId)
      .then((rows) => {
        if (!cancelled) {
          setRequests(rows);
          setError(null);
        }
      })
      .catch((e) => {
        if (!cancelled)
          setError(errorMessage(e, "Could not load regrade requests."));
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, assignmentId, reloadKey]);

  if (error) {
    return <ErrorState title="Could not load regrade requests" detail={error} />;
  }
  if (requests === null) {
    return <LoadingState label="Loading regrade requests…" />;
  }
  if (requests.length === 0) {
    return (
      <EmptyState
        title="No regrade requests"
        description="Learner disputes on released exam items appear here."
      />
    );
  }

  return (
    <ul className="space-y-2">
      {requests.map((r) => {
        const open = expanded === r.id;
        return (
          <li
            key={r.id}
            className="rounded border border-slate-200 bg-white px-3 py-2 text-sm"
          >
            <button
              type="button"
              onClick={() => setExpanded(open ? null : r.id)}
              aria-expanded={open}
              className="flex w-full flex-wrap items-center gap-2 text-left"
            >
              <StatusChip status={r.status} />
              <span className="font-medium text-slate-800">{r.student_label}</span>
              <span className="text-slate-600">
                {r.question.title} · attempt {r.version.attempt}
              </span>
              {r.previous_request_id !== null ? (
                <span className="text-xs text-slate-500">
                  re-dispute of #{r.previous_request_id}
                </span>
              ) : null}
              <span className="ml-auto text-xs text-slate-500">
                {new Date(r.created_at).toLocaleString()}
              </span>
            </button>
            {open ? (
              <RequestDetail
                courseId={courseId}
                assignmentId={assignmentId}
                requestId={r.id}
                onResolved={() => setReloadKey((k) => k + 1)}
              />
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
