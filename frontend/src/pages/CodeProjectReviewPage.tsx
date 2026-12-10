import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  approveProjectReview,
  getCourse,
  getCodeProject,
  getProjectReview,
  listProjectExports,
  getProjectRelease,
  releaseProject,
  startProjectExport,
  startProjectReexport,
  triggerProjectRegrade,
  type ProjectExportBatch,
  type ProjectReviewDistribution,
  type ProjectReviewItemStatistics,
  type ReleaseState,
  type ReviewDocument,
} from "../api/client";
import { ProjectExportBatchList } from "../components/ProjectExportBatchList";
import { ProjectRegradeRequestsPanel } from "../components/ProjectRegradeRequestsPanel";
import { HelpLink } from "../components/HelpLink";
import { ErrorState, LoadingState } from "../components/states";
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

function DistributionCard({
  title,
  distribution,
}: {
  title: string;
  distribution: ProjectReviewDistribution;
}) {
  const rows: [string, string | number | null][] = [
    ["Count", distribution.count],
    ["Mean", distribution.mean],
    ["Median", distribution.median],
    ["Std dev", distribution.stddev],
    ["Min", distribution.min],
    ["Max", distribution.max],
  ];
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4">
      <h3 className="font-semibold text-slate-900">{title}</h3>
      <dl className="mt-3 grid grid-cols-3 gap-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-slate-500">{label}</dt>
            <dd className="tabular-nums text-slate-900">{value ?? "—"}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function ItemStatistics({
  title,
  items,
}: {
  title: string;
  items: ProjectReviewItemStatistics[];
}) {
  if (items.length === 0) return null;
  return (
    <section className="rounded-lg border border-slate-200 bg-white">
      <h2 className="border-b border-slate-200 px-4 py-3 font-semibold text-slate-900">
        {title}
      </h2>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="px-4 py-2">Item</th>
              <th className="px-4 py-2">Count</th>
              <th className="px-4 py-2">Mean</th>
              <th className="px-4 py-2">Median</th>
              <th className="px-4 py-2">Std dev</th>
              <th className="px-4 py-2">Min</th>
              <th className="px-4 py-2">Max</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.key} className="border-t border-slate-100">
                <td className="px-4 py-2">
                  <span className="font-medium text-slate-800">{item.name}</span>
                  <span className="ml-2 text-xs text-slate-500">/ {item.max_points}</span>
                </td>
                <td className="px-4 py-2 tabular-nums">{item.count}</td>
                <td className="px-4 py-2 tabular-nums">{item.mean ?? "—"}</td>
                <td className="px-4 py-2 tabular-nums">{item.median ?? "—"}</td>
                <td className="px-4 py-2 tabular-nums">{item.stddev ?? "—"}</td>
                <td className="px-4 py-2 tabular-nums">{item.min ?? "—"}</td>
                <td className="px-4 py-2 tabular-nums">{item.max ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function CodeProjectReviewPage() {
  usePageTitle("Project review and export");
  const { courseId: courseIdParam, projectId } = useParams<{
    courseId: string;
    projectId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(projectId ?? "");

  const [review, setReview] = useState<ReviewDocument | null>(null);
  const [exports_, setExports] = useState<ProjectExportBatch[]>([]);
  const [release, setRelease] = useState<ReleaseState | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [isStaff, setIsStaff] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [course, , r, ex] = await Promise.all([
        getCourse(courseId),
        getCodeProject(courseId, pid),
        getProjectReview(courseId, pid),
        listProjectExports(courseId, pid),
      ]);
      void course;
      setReview(r);
      setExports(ex);
      setIsInstructor(course.role === "instructor");
      setIsStaff(course.role === "instructor" || course.role === "ta");
      try {
        setRelease(await getProjectRelease(courseId, pid));
      } catch {
        setRelease(null);
      }
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load project review."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const exportActive = exports_.some((b) => b.status === "pending" || b.status === "running");
  const regradeActive = review?.regrade.active ?? false;
  useEffect(() => {
    if (!exportActive && !regradeActive) return;
    const t = window.setTimeout(() => void load(), 1500);
    return () => window.clearTimeout(t);
  }, [exportActive, regradeActive, load]);

  async function act(kind: string, fn: () => Promise<unknown>) {
    setBusy(kind);
    setActionError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "The requested action failed."));
    } finally {
      setBusy(null);
    }
  }

  if (error && !review) return <ErrorState detail={error} onRetry={() => void load()} />;
  if (!review) return <LoadingState label="Loading review and statistics…" />;

  const approval = review.approval;
  const approvalCurrent = review.approval_current;
  const counts = review.counts as Record<string, number>;
  const unresolvedRegrades = counts.regrade_requests ?? 0;
  const processing = counts.processing ?? 0;
  const canApprove =
    isInstructor &&
    Number(counts.complete_count ?? counts.complete ?? 0) === review.students.length &&
    !regradeActive;
  const canExport = isInstructor && approvalCurrent && !exportActive && !regradeActive;
  const maxHistogram = Math.max(1, ...review.statistics.histogram.map((b) => b.count));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold text-slate-900">Review &amp; export</h1>
            <HelpLink slug="code-projects-staff" />
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Review complete scores and statistics, approve the current grading
            revision, resolve regrade requests, and export approved totals.
            Results revision {review.results_revision}
            {review.version ? ` · grading version ${String((review.version as Record<string, unknown>).version ?? "")}` : ""}.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {release?.released ? (
            <span className="rounded bg-emerald-100 px-3 py-1.5 text-sm font-medium text-emerald-800">
              Results released
            </span>
          ) : isStaff ? (
            <button
              type="button"
              disabled={busy !== null}
              onClick={() =>
                void act("release", async () => {
                  setRelease(await releaseProject(courseId, pid));
                })
              }
              className="rounded border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-sm font-medium text-emerald-800 hover:bg-emerald-100 disabled:opacity-50"
            >
              Release results
            </button>
          ) : null}
        </div>
      </div>

      {review.destination === null ? (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          This project is not linked to an LMS gradebook item. Link it through
          the LMS before exporting grades.
        </p>
      ) : null}

      {actionError ? (
        <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          {actionError}
        </p>
      ) : null}

      <section className="grid gap-3 md:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-500">Complete</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">
            {counts.complete_count ?? counts.complete ?? 0}/{(counts.total ?? review.students.length) + review.roster.missing}
          </div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-500">Missing</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{review.roster.missing}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-500">Processing</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{processing}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-500">Regrade pending</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">
            {(counts.regrade_pending ?? 0) + unresolvedRegrades}
          </div>
        </div>
      </section>

      <section className="grid gap-3 lg:grid-cols-3">
        <DistributionCard title="Adjusted total distribution" distribution={review.statistics.totals} />
        <DistributionCard title="Automated score distribution" distribution={review.statistics.automated_totals} />
        <DistributionCard title="Manual score distribution" distribution={review.statistics.manual_totals} />
      </section>

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <h2 className="font-semibold text-slate-900">Adjusted total histogram</h2>
        {review.statistics.histogram.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">No complete scores yet.</p>
        ) : (
          <div className="mt-3 flex h-36 items-end gap-1" aria-label="Adjusted total histogram">
            {review.statistics.histogram.map((bucket) => (
              <div key={`${bucket.lower}-${bucket.upper}`} className="flex min-w-8 flex-1 flex-col items-center gap-1">
                <div
                  className="w-full rounded-t bg-sky-500"
                  style={{
                    height: `${bucket.count === 0 ? 0 : Math.max(4, (bucket.count / maxHistogram) * 110)}px`,
                  }}
                  title={`${bucket.lower}–${bucket.upper}: ${bucket.count}`}
                />
                <div className="text-[10px] tabular-nums text-slate-500">{bucket.count}</div>
              </div>
            ))}
          </div>
        )}
      </section>

      <ItemStatistics title="Automated test statistics" items={review.statistics.per_test} />
      <ItemStatistics title="Manual entry statistics" items={review.statistics.per_criterion} />

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">Approval</h2>
            <p className="mt-1 text-sm text-slate-600">
              {approval
                ? approvalCurrent
                  ? `Approved at revision ${approval.results_revision} by ${approval.approved_by_email ?? "unknown"}.`
                  : `Stale approval at revision ${approval.results_revision}; current data is revision ${review.results_revision}.`
                : "No approval for the current results revision."}
            </p>
            {!canApprove ? (
              <p className="mt-1 text-xs text-slate-500">
                Approval requires every selected student to be fully graded and no
                active regrade. Missing work is not silently converted to zero.
              </p>
            ) : null}
          </div>
          <div className="flex gap-2">
            {isInstructor ? (
              <button
                type="button"
                disabled={busy !== null || (!canApprove && !approvalCurrent)}
                onClick={() =>
                  void act("approve", async () => {
                    await approveProjectReview(courseId, pid);
                  })
                }
                className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
              >
                {approvalCurrent ? "Reapprove" : "Approve results"}
              </button>
            ) : null}
          </div>
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <div>
            <h2 className="font-semibold text-slate-900">Regrade</h2>
            <p className="text-xs text-slate-500">
              {review.regrade.active
                ? `Regrade running: ${review.regrade.completed_items}/${review.regrade.total_items} complete`
                : `${review.regrade.pending_attempts} attempt${review.regrade.pending_attempts === 1 ? "" : "s"} pending regrade`}
            </p>
          </div>
          <button
            type="button"
            disabled={busy !== null || review.regrade.pending_attempts === 0 || review.regrade.active}
            onClick={() => void act("regrade", () => triggerProjectRegrade(courseId, pid))}
            className="rounded bg-amber-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50"
          >
            Regrade selected attempts
          </button>
        </div>
        <div className="px-4 py-3">
          <ProjectRegradeRequestsPanel courseId={courseId} projectId={pid} />
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">Export</h2>
            <p className="mt-1 text-sm text-slate-600">
              Export sends approved adjusted totals for complete selected work to
              the linked LMS assignment. Missing and incomplete work is omitted.
              {review.needs_reexport > 0
                ? ` ${review.needs_reexport} previously exported score${review.needs_reexport === 1 ? "" : "s"} changed and need re-export.`
                : ""}
            </p>
          </div>
          {isInstructor ? (
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy !== null || !canExport || review.destination === null}
                onClick={() => void act("export", () => startProjectExport(courseId, pid))}
                className="rounded bg-slate-800 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-900 disabled:opacity-50"
              >
                Start export
              </button>
              {approvalCurrent && review.needs_reexport > 0 ? (
                <button
                  type="button"
                  disabled={busy !== null || exportActive}
                  onClick={() => void act("reexport", () => startProjectReexport(courseId, pid))}
                  className="rounded bg-amber-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                >
                  Re-export {review.needs_reexport} changed score{review.needs_reexport === 1 ? "" : "s"}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
        {!canExport && isInstructor ? (
          <p className="mt-2 text-xs text-slate-500">
            Export requires a linked LMS destination, current instructor approval,
            and no active regrade or export batch.
          </p>
        ) : null}
        <ProjectExportBatchList
          courseId={courseId}
          projectId={pid}
          batches={exports_}
          isInstructor={isInstructor}
          onChanged={() => void load()}
        />
      </section>

      <section className="rounded-lg border border-slate-200 bg-white">
        <h2 className="border-b border-slate-200 px-4 py-3 font-semibold text-slate-900">
          Scores included in review
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="px-4 py-2">Student</th>
                <th className="px-4 py-2">State</th>
                <th className="px-4 py-2">Automated</th>
                <th className="px-4 py-2">Manual</th>
                <th className="px-4 py-2">Adjusted total</th>
                <th className="px-4 py-2">Export</th>
              </tr>
            </thead>
            <tbody>
              {review.students.map((student) => (
                <tr key={student.enrollment_id} className="border-t border-slate-100">
                  <td className="px-4 py-2">
                    {student.selected_attempt_id ? (
                      <Link
                        to={`/courses/${courseId}/code-projects/${pid}/submissions/${student.selected_attempt_id}`}
                        className="font-medium text-sky-800 hover:underline"
                      >
                        {student.student_name}
                      </Link>
                    ) : (
                      student.student_name
                    )}
                  </td>
                  <td className="px-4 py-2">{student.state.replaceAll("_", " ")}</td>
                  <td className="px-4 py-2 tabular-nums">{student.automated_total ?? "—"}</td>
                  <td className="px-4 py-2 tabular-nums">{student.manual_total ?? "—"}</td>
                  <td className="px-4 py-2 tabular-nums">
                    {student.adjusted_total ?? student.combined_total ?? "—"}
                  </td>
                  <td className="px-4 py-2 text-xs text-slate-600">
                    {student.complete ? "Eligible when approved" : "Ineligible"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
