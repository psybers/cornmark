import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  ApiError,
  approveProjectReview,
  getCodeProject,
  getCourse,
  getProjectRelease,
  getProjectReview,
  listProjectAttempts,
  listProjectExports,
  reconcileProjectExport,
  releaseProject,
  retryProjectExport,
  startProjectExport,
  startProjectReexport,
  submitProjectOnBehalf,
  triggerProjectRegrade,
  getProjectExport,
  type CodeProject,
  type ProjectExportBatch,
  type ProjectExportBatchDetail,
  type ProjectExportItem,
  type ReleaseState,
  type ReviewDocument,
  type StaffAttempt,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { OnBehalfSubmitDialog } from "../components/OnBehalfSubmitDialog";
import { ProjectGroupsPanel } from "../components/ProjectGroupsPanel";
import { ProjectRegradeRequestsPanel } from "../components/ProjectRegradeRequestsPanel";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

const ATTEMPT_STATE_CLASS: Record<string, string> = {
  pending: "bg-amber-100 text-amber-800",
  completed: "bg-emerald-100 text-emerald-800",
  failed: "bg-red-100 text-red-800",
  cancelled: "bg-slate-200 text-slate-700",
};

function attemptStateLabel(attempt: StaffAttempt): string {
  if (attempt.state === "failed" && attempt.failure_kind) {
    return `failed (${attempt.failure_kind.replaceAll("_", " ")})`;
  }
  return attempt.state;
}

function ExportStatusBadge({ status }: { status: string }) {
  const className =
    status === "sent" || status === "accepted"
      ? "bg-emerald-100 text-emerald-800"
      : status === "uncertain"
        ? "bg-amber-100 text-amber-800"
        : status === "failed" || status === "not_sent"
          ? "bg-red-100 text-red-800"
          : "bg-slate-200 text-slate-700";
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${className}`}>
      {status.replaceAll("_", " ")}
    </span>
  );
}

function ExportBatchRow({
  courseId,
  projectId,
  batch,
  isInstructor,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  batch: ProjectExportBatch;
  isInstructor: boolean;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<ProjectExportBatchDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  async function toggle() {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (detail) return;
    try {
      setDetail(await getProjectExport(courseId, projectId, batch.id));
    } catch (e) {
      setError(errorDetail(e, "Failed to load export batch."));
    }
  }

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      setDetail(await getProjectExport(courseId, projectId, batch.id));
      onChanged();
    } catch (e) {
      setError(errorDetail(e, "Export action failed."));
    } finally {
      setBusy(false);
    }
  }

  // An expanded batch keeps polling while its job or items are still in
  // flight so outcomes appear without collapse/reopen. UNCERTAIN items
  // are not polled — they only move via an explicit reconcile.
  const detailInFlight =
    open &&
    (batch.status === "pending" ||
      batch.status === "running" ||
      (detail?.items ?? []).some(
        (i) => i.status === "pending" || i.status === "sent",
      ));
  useEffect(() => {
    if (!detailInFlight) return;
    const timer = window.setInterval(() => {
      void getProjectExport(courseId, projectId, batch.id)
        .then(setDetail)
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [detailInFlight, courseId, projectId, batch.id]);

  // Backend rules: reconcile only touches UNCERTAIN items, retry only
  // FAILED ones (NOT_SENT is terminal, PENDING/SENT are in flight).
  const hasRetryable = detail?.items.some((i) => i.status === "failed");
  const hasUncertain = detail?.items.some((i) => i.status === "uncertain");

  return (
    <li className="border-b border-slate-100 px-4 py-3 last:border-b-0">
      <button
        type="button"
        onClick={() => void toggle()}
        className="flex w-full flex-wrap items-center justify-between gap-2 text-left"
        aria-expanded={open}
      >
        <span className="text-sm font-medium text-slate-800">
          Batch #{batch.id} — results revision {batch.results_revision}, version{" "}
          {batch.version}
          {batch.reexport ? (
            <span className="ml-2 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
              Re-export
            </span>
          ) : null}
        </span>
        <span className="text-xs text-slate-500">
          {new Date(batch.created_at).toLocaleString()} ·{" "}
          {Object.entries(batch.outcome_counts)
            .map(([k, v]) => `${k}: ${v}`)
            .join(", ") || "no items"}
        </span>
      </button>
      {error ? (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {open ? (
        <div className="mt-3 space-y-3">
          {isInstructor && (hasRetryable || hasUncertain) ? (
            <div className="flex gap-2">
              {hasUncertain ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void act(() => reconcileProjectExport(courseId, projectId, batch.id))
                  }
                  className="rounded bg-sky-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                >
                  Reconcile uncertain
                </button>
              ) : null}
              {hasRetryable ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void act(() => retryProjectExport(courseId, projectId, batch.id))
                  }
                  className="rounded bg-slate-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  Retry failed items
                </button>
              ) : null}
            </div>
          ) : null}
          {detail ? (
            <div className="overflow-x-auto rounded border border-slate-200">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Student</th>
                    <th className="px-3 py-2">Provider user</th>
                    <th className="px-3 py-2">Total</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2">Attempts</th>
                    <th className="px-3 py-2">Error</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.items.map((item: ProjectExportItem) => (
                    <tr key={item.id} className="border-t border-slate-100">
                      <td className="px-3 py-2">{item.student_name}</td>
                      <td className="px-3 py-2">{item.provider_user_id}</td>
                      <td className="px-3 py-2">{item.intended_total}</td>
                      <td className="px-3 py-2">
                        <ExportStatusBadge status={item.status} />
                        {item.needs_reexport ? (
                          <span className="ml-1 rounded border border-amber-300 bg-amber-50 px-1 py-0.5 text-[10px] text-amber-800">
                            changed
                          </span>
                        ) : null}
                      </td>
                      <td className="px-3 py-2">{item.attempts}</td>
                      <td className="max-w-48 truncate px-3 py-2 text-red-700">
                        {item.error ?? ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <LoadingState label="Loading batch items…" />
          )}
        </div>
      ) : null}
    </li>
  );
}

export function CodeProjectSubmissionsPage() {
  usePageTitle("Submissions & review");
  const { courseId, projectId } = useParams<{ courseId: string; projectId: string }>();
  const pid = projectId ? Number(projectId) : NaN;
  const navigate = useNavigate();

  const [role, setRole] = useState<string | null>(null);
  const [project, setProject] = useState<CodeProject | null>(null);
  const [attempts, setAttempts] = useState<StaffAttempt[] | null>(null);
  const [review, setReview] = useState<ReviewDocument | null>(null);
  const [exports, setExports] = useState<ProjectExportBatch[] | null>(null);
  const [release, setRelease] = useState<ReleaseState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [reexportBusy, setReexportBusy] = useState(false);
  const [behalfOpen, setBehalfOpen] = useState(false);
  const [behalfBusy, setBehalfBusy] = useState(false);
  const [behalfError, setBehalfError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid)) return;
    try {
      const [course, proj, att, rev, exp, rel] = await Promise.all([
        getCourse(courseId),
        getCodeProject(courseId, pid),
        listProjectAttempts(courseId, pid),
        getProjectReview(courseId, pid),
        listProjectExports(courseId, pid),
        getProjectRelease(courseId, pid),
      ]);
      setRole(course.role);
      setProject(proj);
      setAttempts(att);
      setReview(rev);
      setExports(exp);
      setRelease(rel);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load submissions."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Poll while a regrade job is active so progress updates without a refresh.
  const regradeActive = review?.regrade?.active ?? false;
  useEffect(() => {
    if (!regradeActive || !courseId || !Number.isInteger(pid)) return;
    const timer = window.setInterval(() => {
      void getProjectReview(courseId, pid)
        .then(setReview)
        .catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [regradeActive, courseId, pid]);

  // Poll export batches while one is queued/running; when the last one
  // settles, reload so needs_reexport marks and batch badges refresh.
  const hasActiveExport = (exports ?? []).some(
    (b) => b.status === "pending" || b.status === "running",
  );
  useEffect(() => {
    if (!hasActiveExport || !courseId || !Number.isInteger(pid)) return;
    const timer = window.setInterval(() => {
      void listProjectExports(courseId, pid)
        .then((batches) => {
          setExports(batches);
          if (
            !batches.some(
              (b) => b.status === "pending" || b.status === "running",
            )
          ) {
            void load();
          }
        })
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [hasActiveExport, courseId, pid, load]);

  // P19-04 (ADR 0072): targeted re-export writes only learners whose
  // approved total differs from their latest accepted export.
  async function onReexport() {
    if (!courseId || !Number.isInteger(pid) || reexportBusy || hasActiveExport) return;
    setReexportBusy(true);
    setActionError(null);
    try {
      await startProjectReexport(courseId, pid);
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "Re-export could not be started."));
    } finally {
      setReexportBusy(false);
    }
  }

  async function run(key: string, fn: () => Promise<unknown>) {
    setBusy(key);
    setActionError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "Action failed."));
    } finally {
      setBusy(null);
    }
  }

  if (error && !project) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!project || !attempts || !review || !exports || !release) {
    return <LoadingState label="Loading submissions…" />;
  }

  const isInstructor = role === "instructor";
  const isStaff = role === "instructor" || role === "ta";
  const regrade = review.regrade;

  const penaltyConfigured =
    !!project?.allow_late_submissions &&
    !!project.late_penalty &&
    typeof project.late_penalty === "object" &&
    (project.late_penalty as Record<string, unknown>).preset !== "none" &&
    (project.late_penalty as Record<string, unknown>).preset !== undefined;

  async function handleOnBehalf(values: {
    file: File;
    enrollmentId: number;
    applyLatePenalty: boolean;
    requirements?: string;
  }) {
    setBehalfBusy(true);
    setBehalfError(null);
    try {
      const attempt = await submitProjectOnBehalf(
        courseId!,
        pid,
        values.file,
        values.enrollmentId,
        values.applyLatePenalty,
        values.requirements,
      );
      navigate(
        `/courses/${courseId}/code-projects/${pid}/submissions/${attempt.id}`,
      );
    } catch (e) {
      setBehalfError(errorDetail(e, "Submission failed."));
    } finally {
      setBehalfBusy(false);
    }
  }

  return (
    <div className="space-y-8">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-bold">Submissions &amp; review</h1>
            <HelpLink slug="code-projects-staff" />
          </div>
          <div className="flex items-center gap-2 text-sm">
            {release.released ? (
              <span className="rounded bg-emerald-100 px-3 py-1.5 font-medium text-emerald-800">
                Results released
                {release.released_at
                  ? ` — ${new Date(release.released_at).toLocaleString()}`
                  : ""}
              </span>
            ) : isStaff ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void run("release", () => releaseProject(courseId!, pid))}
                className="rounded bg-emerald-700 px-4 py-2 font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
              >
                Release results to students
              </button>
            ) : null}
          </div>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Best completed attempt per student is selected for review and
          export. Results revision {review.results_revision}
          {review.version ? ` · grading version ${review.version.version}` : ""}
        </p>
        {isStaff ? (
          <button
            type="button"
            onClick={() => {
              setBehalfError(null);
              setBehalfOpen(true);
            }}
            className="mt-2 rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Submit on behalf of a student
          </button>
        ) : null}
        {review.destination === null ? (
          <p className="mt-1 text-sm text-amber-700">
            This assignment is not linked to an LMS gradebook item — link it
            via LTI before exporting grades.
          </p>
        ) : null}
      </div>

      {actionError ? (
        <p role="alert" className="text-sm text-red-700">
          {actionError}
        </p>
      ) : null}

      <section
        aria-labelledby="review-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="review-heading" className="text-lg font-semibold">
            Review approval &amp; export
          </h2>
          <div className="flex items-center gap-2">
            {isStaff ? (
              <button
                type="button"
                disabled={busy !== null || regradeActive}
                onClick={() => void run("regrade", () => triggerProjectRegrade(courseId!, pid))}
                className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
              >
                {regradeActive ? "Regrade running…" : "Regrade stale results"}
              </button>
            ) : null}
            {isInstructor ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void run("approve", () => approveProjectReview(courseId!, pid))}
                className="rounded bg-slate-800 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-900 disabled:opacity-50"
              >
                {review.approval_current ? "Re-approve current results" : "Approve results"}
              </button>
            ) : null}
            {isInstructor ? (
              <button
                type="button"
                disabled={busy !== null || review.destination === null}
                title={
                  review.destination === null
                    ? "Link this assignment to the LMS before exporting grades."
                    : undefined
                }
                onClick={() => void run("export", () => startProjectExport(courseId!, pid))}
                className="rounded bg-emerald-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
              >
                Export to LMS
              </button>
            ) : null}
            {isInstructor &&
            review.approval_current &&
            (review.needs_reexport ?? 0) > 0 ? (
              <button
                type="button"
                disabled={reexportBusy || busy !== null || hasActiveExport}
                onClick={() => void onReexport()}
                className="rounded border border-amber-600 bg-amber-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50"
              >
                {reexportBusy
                  ? "Starting re-export…"
                  : hasActiveExport
                    ? "Export in progress…"
                    : `Re-export ${review.needs_reexport} changed score${review.needs_reexport === 1 ? "" : "s"}`}
              </button>
            ) : null}
          </div>
        </div>

        <div className="mt-3 space-y-2 text-sm text-slate-700">
          <p>
            Approval:{" "}
            {review.approval_current ? (
              <span className="font-medium text-emerald-700">
                current
                {review.approval?.approved_by_email
                  ? ` — approved by ${review.approval.approved_by_email}`
                  : ""}
              </span>
            ) : review.approval ? (
              <span className="font-medium text-amber-700">
                stale — results changed since approval
              </span>
            ) : (
              <span className="text-slate-500">none</span>
            )}
          </p>
          <p>
            Regrade:{" "}
            {regradeActive ? (
              <span className="font-medium text-amber-700">
                running — {regrade.completed_items}/{regrade.total_items} attempts
                {regrade.failed_items ? `, ${regrade.failed_items} failed` : ""}
                {regrade.job_id ? ` (job ${regrade.job_id})` : ""}
              </span>
            ) : regrade.pending_attempts > 0 ? (
              <span className="font-medium text-amber-700">
                {regrade.pending_attempts} attempt(s) need regrading
              </span>
            ) : (
              <span className="text-emerald-700">up to date</span>
            )}
          </p>
          {(review.needs_reexport ?? 0) > 0 ? (
            <p className="text-sm text-amber-800">
              {review.needs_reexport} exported score
              {review.needs_reexport === 1 ? "" : "s"} changed since the last
              export — re-approve current results, then use the targeted
              re-export above (ADR 0072).
            </p>
          ) : null}
          {Object.keys(review.counts).length > 0 ? (
            <p className="text-xs text-slate-500">
              Selection states: {Object.entries(review.counts).map(([k, v]) => `${k}: ${v}`).join(", ")}
            </p>
          ) : null}
        </div>

        <div className="mt-4 overflow-x-auto rounded border border-slate-200">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-3 py-2">Student</th>
                <th className="px-3 py-2">State</th>
                <th className="px-3 py-2">Selected attempt</th>
                <th className="px-3 py-2">Total</th>
                <th className="px-3 py-2">Pending regrade</th>
              </tr>
            </thead>
            <tbody>
              {review.students.map((s) => (
                <tr key={s.enrollment_id} className="border-t border-slate-100">
                  <td className="px-3 py-2">
                    <span className="font-medium">{s.student_name}</span>
                    <span className="ml-2 text-xs text-slate-500">
                      {s.provider_user_id}
                    </span>
                    {s.group_id !== null ? (
                      <span className="ml-1 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
                        group #{s.group_id}
                      </span>
                    ) : null}
                  </td>
                  <td className="px-3 py-2">{s.state}</td>
                  <td className="px-3 py-2">
                    {s.selected_attempt_id ? (
                      <Link
                        to={`/courses/${courseId}/code-projects/${pid}/submissions/${s.selected_attempt_id}`}
                        className="text-sky-700 hover:underline"
                      >
                        attempt #{s.selected_attempt_id}
                      </Link>
                    ) : (
                      <span className="text-slate-400">—</span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {s.combined_total !== null ? s.combined_total : "—"}
                    {s.late_penalty && Number(s.late_penalty) > 0 ? (
                      <span className="ml-1 text-xs text-amber-700">
                        (−{s.late_penalty} late → {s.adjusted_total ?? "—"})
                      </span>
                    ) : null}
                    {!s.complete ? (
                      <span className="ml-1 text-xs text-amber-700">(incomplete)</span>
                    ) : null}
                  </td>
                  <td className="px-3 py-2">
                    {s.pending_regrade_attempts > 0 ? (
                      <span className="text-amber-700">{s.pending_regrade_attempts}</span>
                    ) : (
                      "0"
                    )}
                  </td>
                </tr>
              ))}
              {review.students.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-3 py-6 text-center text-slate-500">
                    No enrolled students.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </section>

      {/* Learner regrade requests (P19, ADR 0071): course members work
          the dispute queue here — criterion disputes re-save the
          ManualScore; test disputes trigger a forced re-execution. */}
      <section
        aria-labelledby="regrade-requests-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="regrade-requests-heading" className="text-lg font-semibold">
          Regrade requests
        </h2>
        {courseId && Number.isInteger(pid) ? (
          <div className="mt-3">
            <ProjectRegradeRequestsPanel courseId={courseId} projectId={pid} />
          </div>
        ) : null}
      </section>

      <section
        aria-labelledby="exports-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="exports-heading" className="text-lg font-semibold">
          Export batches
        </h2>
        {exports.length === 0 ? (
          <p className="mt-3 text-sm text-slate-500">
            No exports yet. Exports require current instructor approval and send
            approved totals to the linked LMS assignment.
          </p>
        ) : (
          <ul className="mt-3">
            {exports.map((batch) => (
              <ExportBatchRow
                key={batch.id}
                courseId={courseId!}
                projectId={pid}
                batch={batch}
                isInstructor={isInstructor}
                onChanged={() => void load()}
              />
            ))}
          </ul>
        )}
      </section>

      {project.group_submissions ? (
        <section
          aria-labelledby="groups-heading"
          className="rounded-lg border border-slate-200 bg-white p-6"
        >
          <h2 id="groups-heading" className="text-lg font-semibold">
            Groups
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Max group size {project.group_max_size ?? "—"}. Group members share
            submissions and the exported grade.
          </p>
          <ProjectGroupsPanel
            courseId={courseId!}
            projectId={pid}
            maxSize={project.group_max_size}
            onChanged={() => void load()}
          />
        </section>
      ) : null}

      <section
        aria-labelledby="attempts-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="attempts-heading" className="text-lg font-semibold">
          Attempts
        </h2>
        {attempts.length === 0 ? (
          <div className="mt-3">
            <EmptyState
              title="No submissions yet"
              description="Student code submissions will appear here once the project is published and students submit archives."
            />
          </div>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-3 py-2">#</th>
                  <th className="px-3 py-2">Student</th>
                  <th className="px-3 py-2">State</th>
                  <th className="px-3 py-2">Version</th>
                  <th className="px-3 py-2">Submitted</th>
                  <th className="px-3 py-2">Finished</th>
                </tr>
              </thead>
              <tbody>
                {attempts.map((a) => (
                  <tr key={a.id} className="border-b border-slate-100">
                    <td className="px-3 py-2">
                      <Link
                        to={`/courses/${courseId}/code-projects/${pid}/submissions/${a.id}`}
                        className="font-medium text-sky-700 hover:underline"
                      >
                        {a.attempt_number}
                      </Link>
                    </td>
                    <td className="px-3 py-2">
                      {a.student_name}
                      {a.submitted_by_email ? (
                        <span className="ml-1 text-xs text-slate-500">
                          ({a.submitted_by_email})
                        </span>
                      ) : null}
                      {a.group ? (
                        <span className="block text-xs text-slate-500">
                          Group: {a.group.members.map((m) => m.name).join(", ")}
                        </span>
                      ) : null}
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`rounded px-2 py-0.5 text-xs font-medium ${ATTEMPT_STATE_CLASS[a.state] ?? "bg-slate-200 text-slate-700"}`}
                      >
                        {attemptStateLabel(a)}
                      </span>
                    </td>
                    <td className="px-3 py-2">v{a.project_version}</td>
                    <td className="px-3 py-2">{new Date(a.submitted_at).toLocaleString()}</td>
                    <td className="px-3 py-2">
                      {a.finished_at ? new Date(a.finished_at).toLocaleString() : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <OnBehalfSubmitDialog
        courseId={courseId!}
        open={behalfOpen}
        title="Submit on behalf of a student"
        helpText="Upload source as this student's submission. It runs the normal test pipeline and is marked as staff-submitted."
        accept=".zip,.py"
        showPenaltyOption={penaltyConfigured}
        showRequirements={project?.allow_student_dependencies !== false}
        busy={behalfBusy}
        error={behalfError}
        onSubmit={(v) => void handleOnBehalf(v)}
        onClose={() => setBehalfOpen(false)}
      />
    </div>
  );
}
