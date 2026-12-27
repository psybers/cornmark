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
  type QuizRegradeRequestDetail,
  type QuizRegradeRequestSummary,
} from "../api/client";
import { InlineRouterLink } from "./InlineLink";
import { RegradeStatusBadge } from "./StatusBadge";
import { EmptyState, ErrorState, InlineError, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { QuizRegradeResolveControls } from "./QuizRegradeResolve";
import { formatScoreOutOf } from "../lib/points";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function gradeLabel(detail: QuizRegradeRequestDetail): string {
  const grade = detail.target.grade;
  if (grade === null) return "No grade on this attempt yet.";
  if (grade.state === "excluded") return "Excluded from grading.";
  if (grade.state !== "graded" || grade.points === null) return "Not yet graded.";
  return `Score ${formatScoreOutOf(grade.points, grade.max_points)}`;
}

function RequestDetail({
  courseId,
  quizId,
  requestId,
  timeZone = null,
  onResolved,
}: {
  courseId: string;
  quizId: number;
  requestId: number;
  timeZone?: string | null;
  onResolved: () => void;
}) {
  const [detail, setDetail] = useState<QuizRegradeRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getQuizRegradeRequest(courseId, quizId, requestId)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e, "Could not load request detail.")));
  }, [courseId, quizId, requestId]);

  useEffect(() => {
    load();
  }, [load]);

  if (error) {
    return <InlineError size="xs" className="mt-2">{error}</InlineError>;
  }
  if (!detail) {
    return <LoadingState label="Loading request…" />;
  }

  return (
    <div className="mt-3 space-y-3 border-t border-slate-100 pt-3 text-sm">
      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
          Student dispute
        </p>
        <p className="mt-1 whitespace-pre-wrap text-slate-800">{detail.reason}</p>
        {detail.previous_request_id !== null ? (
          <p className="mt-1 text-xs text-slate-600">
            Re-dispute of request #{detail.previous_request_id}.
          </p>
        ) : null}
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
          Grading view
        </p>
        <InlineRouterLink
          to={`/courses/${courseId}/quizzes/${quizId}/grading/${detail.question.id}?attempt=${detail.attempt.id}&regrade_request=${detail.id}`}
          className="mt-1 inline-block text-sm font-medium"
        >
          Open question grading view
        </InlineRouterLink>
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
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
          <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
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

      <QuizRegradeResolveControls
        courseId={courseId}
        quizId={quizId}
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

export function QuizRegradeRequestsPanel({
  courseId,
  quizId,
  timeZone = null,
  onRequestResolved,
}: {
  courseId: string;
  quizId: number;
  timeZone?: string | null;
  onRequestResolved?: () => void;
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
                <RegradeStatusBadge status={r.status} />
                <span className="font-medium text-slate-800">{r.student_label}</span>
                <span className="text-slate-600">
                  {r.question.title}
                  {r.question.question_type ? ` · ${r.question.question_type}` : ""}
                </span>
                {r.previous_request_id !== null ? (
                  <span className="text-xs text-slate-600">
                    re-dispute of #{r.previous_request_id}
                  </span>
                ) : null}
                <span className="ml-auto text-xs text-slate-600">
                  {formatDateTimeInTimeZone(r.created_at, timeZone)}
                </span>
              </button>
              <Link
                to={`/courses/${courseId}/quizzes/${quizId}/grading/${r.question.id}?attempt=${r.attempt.id}&regrade_request=${r.id}`}
                className="shrink-0 rounded border border-sky-700 px-2 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600"
              >
                Open grading view
              </Link>
            </div>
            {open ? (
              <RequestDetail
                courseId={courseId}
                quizId={quizId}
                requestId={r.id}
                timeZone={timeZone}
                onResolved={() => {
                  setReloadKey((k) => k + 1);
                  onRequestResolved?.();
                }}
              />
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
