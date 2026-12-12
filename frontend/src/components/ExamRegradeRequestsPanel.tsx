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
import { Link } from "react-router";

import {
  ApiError,
  getExamRegradeRequest,
  listExamRegradeRequests,
  type ExamRegradeRequestDetail,
  type ExamRegradeRequestSummary,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { ExamRegradeResolveControls } from "./ExamRegradeResolve";
import { RegradeStatusChip } from "./RegradeRequestContext";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function RequestDetail({
  courseId,
  assignmentId,
  requestId,
  timeZone = null,
  onResolved,
}: {
  courseId: string;
  assignmentId: number;
  requestId: number;
  timeZone?: string | null;
  onResolved: () => void;
}) {
  const [detail, setDetail] = useState<ExamRegradeRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getExamRegradeRequest(courseId, assignmentId, requestId)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e, "Could not load request detail.")));
  }, [courseId, assignmentId, requestId]);

  useEffect(() => {
    load();
  }, [load]);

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
          to={`/courses/${courseId}/assignments/${assignmentId}/grading/${
            detail.target.version_id ?? detail.version.id
          }?question=${detail.question.id}&regrade_request=${detail.id}`}
          className="mt-1 inline-block text-sm font-medium text-sky-700 underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          {detail.target.version_id !== null
            ? "Open current grading view"
            : "Open grading view"}
        </Link>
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
                {formatDateTimeInTimeZone(event.created_at, timeZone)} · {event.kind}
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

      <ExamRegradeResolveControls
        courseId={courseId}
        assignmentId={assignmentId}
        detail={detail}
        onResolved={(updated) => {
          setDetail(updated);
          onResolved();
        }}
        onStale={load}
      />
    </div>
  );
}

export function ExamRegradeRequestsPanel({
  courseId,
  assignmentId,
  timeZone = null,
}: {
  courseId: string;
  assignmentId: number;
  timeZone?: string | null;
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
            <div className="flex items-start gap-2">
              <button
                type="button"
                onClick={() => setExpanded(open ? null : r.id)}
                aria-expanded={open}
                className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-left"
              >
                <RegradeStatusChip status={r.status} />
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
                  {formatDateTimeInTimeZone(r.created_at, timeZone)}
                </span>
              </button>
              <Link
                to={`/courses/${courseId}/assignments/${assignmentId}/grading/${r.version.id}?question=${r.question.id}&regrade_request=${r.id}`}
                className="shrink-0 rounded border border-sky-600 px-2 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600"
              >
                Open grading view
              </Link>
            </div>
            {open ? (
              <RequestDetail
                courseId={courseId}
                assignmentId={assignmentId}
                requestId={r.id}
                timeZone={timeZone}
                onResolved={() => setReloadKey((k) => k + 1)}
              />
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
