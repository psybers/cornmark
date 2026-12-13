/**
 * Staff regrade-request queue for one code project (P19, ADR 0071).
 *
 * Course members (instructors + TAs) review learner disputes per attempt
 * item: criterion disputes resolve by re-saving the ManualScore (CAS on
 * expected_revision, same path as the attempt page), test disputes
 * resolve by triggering a forced re-execution (P19-03) or denial — the
 * request stays pending until the re-run settles it. Group attempts show
 * their member list so staff see the shared-attempt context.
 */

import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  ApiError,
  getProjectRegradeRequest,
  listProjectRegradeRequests,
  type ProjectRegradeRequest,
  type ProjectRegradeRequestDetail,
} from "../api/client";
import { RegradeStatusBadge } from "./StatusBadge";
import { StatusText } from "./StatusText";
import { EmptyState, ErrorState, InlineError, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import {
  ProjectRegradeResolveControls,
  type CriterionScoreContext,
  type TestRunContext,
} from "./ProjectRegradeResolve";
import { formatPoints } from "../lib/points";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function RequestDetail({
  courseId,
  projectId,
  requestId,
  timeZone = null,
  onResolved,
}: {
  courseId: string;
  projectId: number;
  requestId: number;
  timeZone?: string | null;
  onResolved: () => void;
}) {
  const [detail, setDetail] = useState<ProjectRegradeRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getProjectRegradeRequest(courseId, projectId, requestId)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e, "Could not load request detail.")));
  }, [courseId, projectId, requestId]);

  useEffect(() => {
    load();
  }, [load]);

  if (error) {
    return <InlineError size="xs" className="mt-2">{error}</InlineError>;
  }
  if (!detail) {
    return <LoadingState label="Loading request…" />;
  }

  const isTest = detail.target_kind === "test";
  const scoreContext = detail.target.score as CriterionScoreContext | null;
  const runContext = detail.target.run as TestRunContext | null;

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
        {detail.group ? (
          <p className="mt-1 text-xs text-slate-600">
            Group attempt — members:{" "}
            {detail.group.members.map((m) => m.name).join(", ")}
          </p>
        ) : null}
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
          Grading view
        </p>
        <Link
          to={`/courses/${courseId}/code-projects/${projectId}/submissions/${detail.attempt.id}?regrade_request=${detail.id}`}
          className="mt-1 inline-block text-sm font-medium text-sky-700 underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Open attempt grading view
        </Link>
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
          Current grading state
        </p>
        {isTest ? (
          <StatusText
            tone={detail.rerun_item_status === "failed" ? "assertive" : "polite"}
            className="mt-1 text-slate-700"
          >
            {runContext
              ? `Test run ${runContext.status ?? "—"} · score ${runContext.score ?? "—"}${
                  runContext.points ? ` / ${formatPoints(runContext.points)}` : ""
                }`
              : "No test run on the current results version."}
            {detail.rerun_item_status
              ? ` · forced re-run ${detail.rerun_item_status}`
              : detail.events.some((e) => e.kind === "rerun")
                ? " · forced re-run queued (waiting for the test environment build)"
                : ""}
          </StatusText>
        ) : (
          <p className="mt-1 text-slate-700">
            {scoreContext
              ? `Score ${scoreContext.score ?? "—"} · revision ${scoreContext.revision ?? "—"}`
              : "No manual score recorded for this criterion."}
            {scoreContext?.last_grader_email
              ? ` · last graded by ${scoreContext.last_grader_email}`
              : ""}
          </p>
        )}
        {detail.target.superseded ? (
          <p className="mt-1 text-xs text-amber-700">
            The results version this request was filed on has been
            superseded; the resolution applies to the current version.
            {!isTest && !detail.target.criterion_present
              ? " This criterion is no longer on the current version — deny as moot if it cannot be adjusted."
              : ""}
            {isTest && !detail.target.test_present
              ? " This test is no longer on the current version — deny as moot if it cannot be re-run."
              : ""}
          </p>
        ) : null}
      </div>

      {detail.events.length > 0 ? (
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
            History
          </p>
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {detail.events.map((event) => {
              const payload = (event.payload ?? {}) as Record<string, unknown>;
              return (
                <li key={event.id}>
                  {formatDateTimeInTimeZone(event.created_at, timeZone)} · {event.kind}
                  {event.kind === "resolved" && typeof payload.outcome === "string"
                    ? ` — ${payload.outcome}`
                    : ""}
                  {event.kind === "resolved" &&
                  typeof payload.note === "string" &&
                  payload.note
                    ? `: ${payload.note}`
                    : ""}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      <ProjectRegradeResolveControls
        courseId={courseId}
        projectId={projectId}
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

export function ProjectRegradeRequestsPanel({
  courseId,
  projectId,
  timeZone = null,
}: {
  courseId: string;
  projectId: number;
  timeZone?: string | null;
}) {
  const [requests, setRequests] = useState<ProjectRegradeRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    listProjectRegradeRequests(courseId, projectId)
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
  }, [courseId, projectId, reloadKey]);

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
        description="Learner disputes on released attempt items appear here."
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
                <StatusText as="span">
                  <RegradeStatusBadge status={r.status} />
                </StatusText>
                <span className="font-medium text-slate-800">{r.student_label}</span>
                <span className="text-slate-600">
                  {r.target_kind === "test" ? "Test" : "Criterion"}:{" "}
                  {r.target_label || r.target_ref}
                </span>
                <span className="text-xs text-slate-600">
                  attempt #{r.attempt.attempt_number} · v{r.version.version}
                </span>
                {r.group ? (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
                    group
                  </span>
                ) : null}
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
                to={`/courses/${courseId}/code-projects/${projectId}/submissions/${r.attempt.id}?regrade_request=${r.id}`}
                className="shrink-0 rounded border border-sky-700 px-2 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600"
              >
                Open grading view
              </Link>
            </div>
            {open ? (
              <RequestDetail
                courseId={courseId}
                projectId={projectId}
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
