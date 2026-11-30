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
  resolveProjectRegradeRequest,
  type ProjectRegradeRequest,
  type ProjectRegradeRequestDetail,
  type ProjectRegradeRequestResolveBody,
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

interface CriterionScoreContext {
  id?: number;
  score?: string | null;
  comment?: string;
  revision?: number;
  last_grader_email?: string | null;
}

interface TestRunContext {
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
  error: string | null;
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
              value={score}
              onChange={(e) => setScore(e.target.value)}
              required
              className="w-28 rounded border border-slate-300 px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
            />
          </label>
          <label className="min-w-48 flex-1 text-xs font-medium text-slate-700">
            Comment{" "}
            <input
              type="text"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="keep current comment"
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

function RequestDetail({
  courseId,
  projectId,
  requestId,
  onResolved,
}: {
  courseId: string;
  projectId: number;
  requestId: number;
  onResolved: () => void;
}) {
  const [detail, setDetail] = useState<ProjectRegradeRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState<string | null>(null);
  const [showResolve, setShowResolve] = useState(false);

  const load = useCallback(() => {
    getProjectRegradeRequest(courseId, projectId, requestId)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e, "Could not load request detail.")));
  }, [courseId, projectId, requestId]);

  useEffect(() => {
    load();
  }, [load]);

  async function submitResolve(body: ProjectRegradeRequestResolveBody) {
    setResolving(true);
    setResolveError(null);
    try {
      const updated = await resolveProjectRegradeRequest(
        courseId,
        projectId,
        requestId,
        body,
      );
      setDetail(updated);
      setShowResolve(false);
      onResolved();
    } catch (e) {
      setResolveError(errorMessage(e, "Resolution failed."));
      // A stale expected_revision 409 means the score moved; refresh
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

  const isTest = detail.target_kind === "test";
  const scoreContext = detail.target.score as CriterionScoreContext | null;
  const runContext = detail.target.run as TestRunContext | null;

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
        {detail.group ? (
          <p className="mt-1 text-xs text-slate-500">
            Group attempt — members:{" "}
            {detail.group.members.map((m) => m.name).join(", ")}
          </p>
        ) : null}
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          Grading view
        </p>
        <Link
          to={`/courses/${courseId}/code-projects/${projectId}/submissions/${detail.attempt.id}?regrade_request=${detail.id}`}
          className="mt-1 inline-block text-sm font-medium text-sky-700 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Open attempt grading view
        </Link>
      </div>

      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          Current grading state
        </p>
        {isTest ? (
          <p className="mt-1 text-slate-700">
            {runContext
              ? `Test run ${runContext.status ?? "—"} · score ${runContext.score ?? "—"}${
                  runContext.points ? ` / ${runContext.points}` : ""
                }`
              : "No test run on the current results version."}
            {detail.rerun_item_status
              ? ` · forced re-run ${detail.rerun_item_status}`
              : detail.events.some((e) => e.kind === "rerun")
                ? " · forced re-run queued (waiting for the test environment build)"
                : ""}
          </p>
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
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            History
          </p>
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {detail.events.map((event) => {
              const payload = (event.payload ?? {}) as Record<string, unknown>;
              return (
                <li key={event.id}>
                  {new Date(event.created_at).toLocaleString()} · {event.kind}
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

export function ProjectRegradeRequestsPanel({
  courseId,
  projectId,
}: {
  courseId: string;
  projectId: number;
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
                <StatusChip status={r.status} />
                <span className="font-medium text-slate-800">{r.student_label}</span>
                <span className="text-slate-600">
                  {r.target_kind === "test" ? "Test" : "Criterion"}:{" "}
                  {r.target_label || r.target_ref}
                </span>
                <span className="text-xs text-slate-500">
                  attempt #{r.attempt.attempt_number} · v{r.version.version}
                </span>
                {r.group ? (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
                    group
                  </span>
                ) : null}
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
                to={`/courses/${courseId}/code-projects/${projectId}/submissions/${r.attempt.id}?regrade_request=${r.id}`}
                className="shrink-0 rounded border border-sky-600 px-2 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-sky-600"
              >
                Open grading view
              </Link>
            </div>
            {open ? (
              <RequestDetail
                courseId={courseId}
                projectId={projectId}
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
