import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router";
import { InlineRouterLink } from "../components/InlineLink";

import {
  ApiError,
  approveProjectReview,
  getCourse,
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
import { ConfirmAction } from "../components/ConfirmAction";
import { ProjectExportBatchList } from "../components/ProjectExportBatchList";
import { ProjectRegradeRequestsPanel } from "../components/ProjectRegradeRequestsPanel";
import { StatusText } from "../components/StatusText";
import { HelpLink } from "../components/HelpLink";
import { ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatAttempts, formatPoints } from "../lib/points";
import { ScrollRegion } from "../components/ScrollRegion";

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

function formatNullablePoints(points: string | null): string {
  return points === null ? "—" : formatPoints(points);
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
            <dt className="text-xs text-slate-600">{label}</dt>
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
      <ScrollRegion label={`${title} table`} className="overflow-x-auto">
        <table className="w-full text-left text-sm tabular-nums">
          <thead className="border-b border-slate-200 bg-slate-50">
            <tr>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Item</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Graded / applicable</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">n</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Mean</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Median</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Std dev</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Min</th>
              <th scope="col" className="px-3 py-2 text-left font-semibold">Max</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.key} className="border-t border-slate-100">
                <th scope="row" className="px-3 py-2 text-left font-normal">
                  <span className="font-medium text-slate-800">{item.name}</span>
                  <span className="ml-2 text-xs text-slate-600">/ {formatPoints(item.max_points)}</span>
                </th>
                <td className="px-3 py-2 tabular-nums">{item.graded} of {item.applicable}</td>
                <td className="px-3 py-2 tabular-nums">{item.complete ? item.count : "—"}</td>
                <td className="px-3 py-2 tabular-nums">{item.mean ?? "—"}</td>
                <td className="px-3 py-2 tabular-nums">{item.median ?? "—"}</td>
                <td className="px-3 py-2 tabular-nums">{item.stddev ?? "—"}</td>
                <td className="px-3 py-2 tabular-nums">{item.min ?? "—"}</td>
                <td className="px-3 py-2 tabular-nums">{item.max ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollRegion>
    </section>
  );
}

export function CodeProjectReviewPage() {
  usePageTitle("Project review & export");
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
  const [canReleaseGrades, setCanReleaseGrades] = useState(false);
  const [canExportGrades, setCanExportGrades] = useState(false);
  const [courseLmsLinked, setCourseLmsLinked] = useState(false);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [course, r, ex] = await Promise.all([
        getCourse(courseId),
        getProjectReview(courseId, pid),
        listProjectExports(courseId, pid),
      ]);
      setReview(r);
      setExports(ex);
      setIsInstructor(course.role === "instructor");
      setCanReleaseGrades(course.can_release_grades);
      setCanExportGrades(course.can_export_grades);
      setCourseLmsLinked(course.has_lms);
      setTimeZone(course.lms_time_zone ?? null);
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
    Number(counts.complete ?? 0) === review.students.length &&
    !regradeActive;
  const canExport = canExportGrades && approvalCurrent && !exportActive && !regradeActive;
  const exportDisabledReason = review.destination === null
    ? "Link this project to an LMS gradebook item before exporting."
    : !approvalCurrent
      ? "Approve the current results revision before exporting."
      : regradeActive
        ? "Wait for the active test re-evaluation to finish before exporting."
        : exportActive
          ? "Wait for the active export batch to finish before exporting."
          : undefined;
  const maxHistogram = Math.max(1, ...review.statistics.histogram.map((b) => b.count));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold text-slate-900">Review &amp; export</h1>
            <HelpLink {...STAFF_HELP.projectReview} />
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Review complete scores and statistics, approve the current grading
            revision, resolve regrade requests, and {courseLmsLinked
              ? "export approved totals"
              : "release grades"}. Results revision {review.results_revision}
            {review.version ? ` · grading version ${String((review.version as Record<string, unknown>).version ?? "")}` : ""}.
          </p>
        </div>
      </div>

      <section
        aria-labelledby="project-release-heading"
        className="rounded-lg border border-slate-200 bg-white p-4"
      >
        <h2 id="project-release-heading" className="font-semibold text-slate-900">
          Learner grade release
        </h2>
        {release?.released ? (
          <p className="mt-2 text-sm text-slate-700">
            <StatusText as="span" className="rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 text-xs text-emerald-800">
              Grades released to learners
            </StatusText>{" "}
            {release.released_at ? `on ${formatDateTimeInTimeZone(release.released_at, timeZone)}` : ""}
            {release.released_by_email ? ` by ${release.released_by_email}` : ""}.
            Grades cannot be un-released.
          </p>
        ) : (
          <>
            <p className="mt-1 text-sm text-slate-600">
              {`Releasing makes each learner's own automated and manual scores, feedback, and annotations visible. ${courseLmsLinked ? "This does not send anything to the LMS and cannot be undone." : "This cannot be undone."}`}
            </p>
            {canReleaseGrades ? (
              <div className="mt-2">
                <ConfirmAction
                  actionLabel="Release grades to learners"
                  confirmLabel="Yes, release grades"
                  busyLabel="Releasing…"
                  description={
                    <p>
                      Release all current project grades to learners? They will
                      see scores, feedback, and annotations. This cannot be undone.
                    </p>
                  }
                  busy={busy === "release"}
                  disabled={busy !== null && busy !== "release"}
                  disabledReason="Wait for the current action to finish before releasing grades."
                  onConfirm={() =>
                    void act("release", async () => {
                      setRelease(await releaseProject(courseId, pid));
                    })
                  }
                />
              </div>
            ) : null}
          </>
        )}
      </section>

      {courseLmsLinked && review.destination === null ? (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          This project is not linked to an LMS gradebook item. Link it through
          the LMS before exporting grades.
        </p>
      ) : null}

      {actionError ? (
        <InlineError panel>{actionError}</InlineError>
      ) : null}

      <section className="grid gap-3 md:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-600">Complete</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">
            {counts.complete ?? 0}/{(counts.total ?? review.students.length) + review.roster.missing}
          </div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-600">Missing</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{review.roster.missing}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-600">Processing</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{processing}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase text-slate-600">Regrade pending</div>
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
          <p className="mt-2 text-sm text-slate-600">No complete scores yet.</p>
        ) : (
          <ul className="mt-3 space-y-1">
            {review.statistics.histogram.map((bucket) => (
              <li key={`${bucket.lower}-${bucket.upper}`} className="flex items-center gap-2 text-sm">
                <span className="w-32 shrink-0 text-right tabular-nums text-slate-600">
                  {bucket.lower}–{bucket.upper}
                </span>
                <span
                  className="h-4 rounded bg-sky-500"
                  style={{
                    width: `${(bucket.count / maxHistogram) * 60}%`,
                    minWidth: bucket.count ? 4 : 0,
                  }}
                  aria-hidden="true"
                />
                <span className="tabular-nums text-slate-700">{bucket.count}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="text-xs text-slate-600">
        Total-score distributions cover only complete selected work; missing and
        incomplete work is never counted as zero. Automated-test and manual-criterion
        statistics appear once that item is graded for every learner with a
        selected attempt, even when other items remain ungraded.
      </p>

      <ItemStatistics title="Automated test statistics" items={review.statistics.per_test} />
      <ItemStatistics title="Manual criterion statistics" items={review.statistics.per_criterion} />

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">Approval</h2>
            <StatusText className="mt-1 text-sm text-slate-600">
              {approval
                ? approvalCurrent
                  ? `Approved at revision ${approval.results_revision} by ${approval.approved_by_email ?? "unknown"}.`
                  : `Stale approval at revision ${approval.results_revision}; current data is revision ${review.results_revision}.`
                : "No approval for the current results revision."}
            </StatusText>
            {!canApprove ? (
              <p className="mt-1 text-xs text-slate-600">
                Approval requires every selected student to be fully graded and no
                active test re-evaluation. Missing work is not silently converted to zero.
              </p>
            ) : null}
          </div>
          <div className="flex gap-2">
            {isInstructor ? (
              <Button
                variant="primary"
                size="md"
                type="button"
                disabled={busy !== null || (!canApprove && !approvalCurrent)}
                onClick={() =>
                  void act("approve", async () => {
                    await approveProjectReview(courseId, pid);
                  })
                }
              >
                {approvalCurrent ? "Reapprove" : "Approve results"}
              </Button>
            ) : null}
          </div>
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <div>
            <h2 className="font-semibold text-slate-900">Test re-evaluation</h2>
            {review.regrade.active ? (
              <p className="text-xs text-slate-600">
                <StatusText as="span" className="inline">
                  Test re-evaluation running.
                </StatusText>{" "}
                {review.regrade.completed_items}/{review.regrade.total_items} complete
              </p>
            ) : (
              <StatusText className="text-xs text-slate-600">
                {`${formatAttempts(review.regrade.pending_attempts)} pending test re-evaluation`}
              </StatusText>
            )}
          </div>
          <Button variant="warning" size="md"
            disabled={busy !== null || review.regrade.pending_attempts === 0 || review.regrade.active}
            onClick={() => void act("regrade", () => triggerProjectRegrade(courseId, pid))}
          >
            Re-evaluate selected attempts
          </Button>
        </div>
        <div className="px-4 py-3">
          <ProjectRegradeRequestsPanel courseId={courseId} projectId={pid} timeZone={timeZone} />
        </div>
      </section>

      {courseLmsLinked ? (
      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">LMS export</h2>
            <p className="mt-1 text-sm text-slate-600">
              Export sends approved adjusted grade totals for complete selected work
              to the linked coursework. Missing and incomplete work is omitted.
              {review.needs_reexport > 0
                ? ` ${review.needs_reexport} previously exported grade${review.needs_reexport === 1 ? "" : "s"} changed and need re-export.`
                : ""}
            </p>
          </div>
          {canExportGrades ? (
            <div className="flex flex-wrap gap-2">
              <ConfirmAction
                actionLabel="Export grades to LMS"
                confirmLabel="Yes, export grades"
                busyLabel="Starting export…"
                description={
                  <p>
                    Export approved project grades to the linked coursework?
                    This writes the totals approved for the current results revision.
                  </p>
                }
                disabled={!canExport || review.destination === null || (busy !== null && busy !== "export")}
                disabledReason={exportDisabledReason ?? (busy !== null && busy !== "export" ? "Wait for the current action to finish before exporting." : undefined)}
                busy={busy === "export"}
                onConfirm={() => void act("export", () => startProjectExport(courseId, pid))}
              />
              {approvalCurrent && review.needs_reexport > 0 ? (
                <ConfirmAction
                  actionLabel={`Re-export ${review.needs_reexport} changed grade${review.needs_reexport === 1 ? "" : "s"}`}
                  confirmLabel="Yes, re-export grades"
                  busyLabel="Starting re-export…"
                  tone="warning"
                  description={
                    <p>
                      Re-export only the project grades that changed after a
                      previous accepted export? This writes the corrected totals
                      to the linked coursework.
                    </p>
                  }
                  disabled={exportActive || (busy !== null && busy !== "reexport")}
                  disabledReason={exportActive ? "Wait for the active export batch to finish before re-exporting." : busy !== null && busy !== "reexport" ? "Wait for the current action to finish before re-exporting." : undefined}
                  busy={busy === "reexport"}
                  onConfirm={() => void act("reexport", () => startProjectReexport(courseId, pid))}
                />
              ) : null}
            </div>
          ) : null}
        </div>
        <ProjectExportBatchList
          courseId={courseId}
          projectId={pid}
          batches={exports_}
          canExport={canExportGrades}
          onChanged={() => void load()}
        />
      </section>
      ) : null}

      <section className="rounded-lg border border-slate-200 bg-white">
        <h2 className="border-b border-slate-200 px-4 py-3 font-semibold text-slate-900">
          Scores included in review
        </h2>
        <ScrollRegion label="Scores included in review table" className="overflow-x-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">Student</th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">State</th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">Automated</th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">Manual</th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">Adjusted total</th>
                {courseLmsLinked ? (
                <th scope="col" className="px-3 py-2 text-left font-semibold">Export</th>
              ) : null}
              </tr>
            </thead>
            <tbody>
              {review.students.map((student) => (
                <tr key={student.enrollment_id} className="border-t border-slate-100">
                  <th scope="row" className="px-3 py-2 text-left font-normal">
                    {student.selected_attempt_id ? (
                      <InlineRouterLink to={`/courses/${courseId}/code-projects/${pid}/submissions/${student.selected_attempt_id}`} className="font-medium">
                        {student.student_name}
                      </InlineRouterLink>
                    ) : (
                      student.student_name
                    )}
                  </th>
                  <td className="px-3 py-2">{student.state.replaceAll("_", " ")}</td>
                  <td className="px-3 py-2 tabular-nums">
                    {formatNullablePoints(student.automated_total)}
                  </td>
                  <td className="px-3 py-2 tabular-nums">
                    {formatNullablePoints(student.manual_total)}
                  </td>
                  <td className="px-3 py-2 tabular-nums">
                    {formatNullablePoints(student.adjusted_total ?? student.combined_total)}
                  </td>
                  {courseLmsLinked ? (
                    <td className="px-3 py-2 text-xs text-slate-600">
                      {student.complete ? "Eligible when approved" : "Ineligible"}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      </section>
    </div>
  );
}
