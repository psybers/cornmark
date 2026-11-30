/**
 * Staff regrade-request queue for one quiz (ADR 0085).
 *
 * Course members (instructors + TAs) review learner disputes per leaf
 * question: pending requests expand to show the dispute reason, the
 * pinned attempt's current grade, the append-only event history, and
 * the resolution form. ``adjusted`` re-saves the grade through the same
 * CAS path as the grading UI — expected_revision comes from the
 * request's current grade snapshot and a stale save surfaces the
 * server's conflict message.
 */

import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  ApiError,
  getQuizRegradeRequest,
  listQuizRegradeRequests,
  resolveQuizRegradeRequest,
  type QuizRegradeRequestDetail,
  type QuizRegradeRequestResolveBody,
  type QuizRegradeRequestSummary,
  type QuizRegradeResolutionOutcome,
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

function gradeLabel(detail: QuizRegradeRequestDetail): string {
  const grade = detail.target.grade;
  if (grade === null) return "No grade on this attempt yet.";
  if (grade.state === "excluded") return "Excluded from grading.";
  if (grade.state !== "graded" || grade.points === null) return "Not yet graded.";
  return `Score ${grade.points} / ${grade.max_points}`;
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

function RequestDetail({
  courseId,
  quizId,
  requestId,
  onResolved,
}: {
  courseId: string;
  quizId: number;
  requestId: number;
  onResolved: () => void;
}) {
  const [detail, setDetail] = useState<QuizRegradeRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState<string | null>(null);
  const [showResolve, setShowResolve] = useState(false);

  const load = useCallback(() => {
    getQuizRegradeRequest(courseId, quizId, requestId)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e, "Could not load request detail.")));
  }, [courseId, quizId, requestId]);

  useEffect(() => {
    load();
  }, [load]);

  async function submitResolve(body: QuizRegradeRequestResolveBody) {
    setResolving(true);
    setResolveError(null);
    try {
      const updated = await resolveQuizRegradeRequest(courseId, quizId, requestId, body);
      setDetail(updated);
      setShowResolve(false);
      onResolved();
    } catch (e) {
      setResolveError(errorMessage(e, "Resolution failed."));
      // A stale expected_revision 409 means the grade moved; refresh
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
          Grading view
        </p>
        <Link
          to={`/courses/${courseId}/quizzes/${quizId}/grading/${detail.question.id}?attempt=${detail.attempt.id}&regrade_request=${detail.id}`}
          className="mt-1 inline-block text-sm font-medium text-sky-700 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Open question grading view
        </Link>
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          Current grading state
        </p>
        <p className="mt-1 text-slate-700">
          {gradeLabel(detail)}
          {detail.target.grade?.last_grader_email
            ? ` · last graded by ${detail.target.grade.last_grader_email}`
            : ""}
        </p>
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
          <span className="font-medium">Resolution note:</span> {detail.resolution_note}
        </p>
      ) : null}
    </div>
  );
}

export function QuizRegradeRequestsPanel({
  courseId,
  quizId,
}: {
  courseId: string;
  quizId: number;
}) {
  const [requests, setRequests] = useState<QuizRegradeRequestSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    listQuizRegradeRequests(courseId, quizId)
      .then((rows) => {
        if (!cancelled) {
          setRequests(rows);
          setError(null);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e, "Could not load regrade requests."));
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, quizId, reloadKey]);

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
        description="Learner disputes on released quiz items appear here."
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
            <div className="flex items-start gap-2">
              <button
                type="button"
                onClick={() => setExpanded(open ? null : r.id)}
                aria-expanded={open}
                className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-left"
              >
                <StatusChip status={r.status} />
                <span className="font-medium text-slate-800">{r.student_label}</span>
                <span className="text-slate-600">
                  {r.question.title}
                  {r.question.question_type ? ` · ${r.question.question_type}` : ""}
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
              <Link
                to={`/courses/${courseId}/quizzes/${quizId}/grading/${r.question.id}?attempt=${r.attempt.id}&regrade_request=${r.id}`}
                className="shrink-0 rounded border border-sky-600 px-2 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600"
              >
                Open grading view
              </Link>
            </div>
            {open ? (
              <RequestDetail
                courseId={courseId}
                quizId={quizId}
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
