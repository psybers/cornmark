import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  getCourse,
  listAllRoster,
  listCourseJobs,
  syncCourseRoster,
  type Job,
  type RosterEnrollment,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { CourseInvitePanel } from "../components/CourseInvitePanel";
import { StudentRegistrationQueue } from "../components/StudentRegistrationQueue";
import { usePageTitle } from "../lib/usePageTitle";

const ACTIVE_STATUSES = new Set(["pending", "running"]);
const ROSTER_KIND = "lms.roster_sync";

function missingIds(e: RosterEnrollment): string[] {
  const missing: string[] = [];
  if (!e.sis_user_id) missing.push("SIS ID");
  if (!e.login_id) missing.push("login ID");
  return missing;
}

export function RosterPage() {
  usePageTitle("Course roster");
  const { courseId } = useParams<{ courseId: string }>();
  const [rows, setRows] = useState<RosterEnrollment[] | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [isInstructor, setIsInstructor] = useState(false);
  const [lastRosterSync, setLastRosterSync] = useState<string | null>(null);
  const [syncError, setSyncError] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, allRows, j] = await Promise.all([
        getCourse(courseId),
        listAllRoster(courseId),
        listCourseJobs(courseId),
      ]);
      setRows(allRows);
      setJobs(j.results);
      setIsInstructor(course.role === "instructor");
      setLastRosterSync(course.last_roster_sync_at);
      setSyncError(course.last_sync_error ?? "");
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load roster.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const rosterJobs = jobs.filter((j) => j.kind === ROSTER_KIND);
  const activeJob = rosterJobs.find((j) => ACTIVE_STATUSES.has(j.status));
  const lastJob = rosterJobs[0];

  useEffect(() => {
    if (!activeJob) return;
    const t = setInterval(() => void load(), 3000);
    return () => clearInterval(t);
  }, [activeJob, load]);

  async function handleSync() {
    if (!courseId) return;
    try {
      await syncCourseRoster(courseId);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Sync request failed.");
    }
  }

  if (error && !rows) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!rows) {
    return <LoadingState label="Loading roster…" />;
  }

  const active = rows.filter((r) => r.state === "active");
  const inactive = rows.filter((r) => r.state === "inactive");
  const needsReview = rows.filter((r) => r.needs_review);
  const missingCount = rows.filter((r) => missingIds(r).length > 0).length;

  return (
    <div className="space-y-6">
      <div>
        <Link to={`/courses/${courseId}`} className="text-sm text-sky-700 hover:underline">
          ← Course
        </Link>
        <div className="mt-2 flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold">Course roster</h1>
            <p className="mt-1 text-sm text-slate-600">
              {active.length} active · {inactive.length} inactive · {needsReview.length} need
              review
              {lastRosterSync
                ? ` · Last synced ${new Date(lastRosterSync).toLocaleString()}`
                : " · Never synced"}
            </p>
          </div>
          {isInstructor ? (
            <button
              type="button"
              disabled={Boolean(activeJob)}
              onClick={() => void handleSync()}
              className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
            >
              {activeJob ? "Syncing…" : "Sync roster"}
            </button>
          ) : null}
        </div>
      </div>

      {activeJob ? (
        <p role="status" className="text-sm text-sky-700">
          Roster sync in progress: {activeJob.completed_items}/{activeJob.total_items} items
          completed.
        </p>
      ) : null}
      {lastJob?.status === "failed" && lastJob.error ? (
        <p role="alert" className="text-sm text-red-700">
          Last roster sync failed: {lastJob.error}
        </p>
      ) : null}
      {syncError ? (
        <p role="alert" className="text-sm text-red-700">
          Sync reported issues: {syncError}
        </p>
      ) : null}
      {missingCount > 0 ? (
        <p role="status" className="text-sm text-amber-700">
          {missingCount} learner{missingCount === 1 ? "" : "s"} missing institutional
          identifiers — manual matching may be needed.
        </p>
      ) : null}

      {rows.length === 0 ? (
        <EmptyState
          title="No roster yet"
          description="Students appear here after a roster sync imports them from the LMS."
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Name
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Canvas ID
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  SIS ID
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Login ID
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  State
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const missing = missingIds(r);
                return (
                  <tr key={r.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-4 py-3">
                      {r.student_name}
                      {r.needs_review ? (
                        <span className="ml-2 rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-800">
                          Changed — review
                        </span>
                      ) : null}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">{r.provider_user_id}</td>
                    <td className="px-4 py-3 font-mono text-xs">
                      {r.sis_user_id ?? (
                        <span className="text-amber-700">missing</span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">
                      {r.login_id ?? <span className="text-amber-700">missing</span>}
                    </td>
                    <td className="px-4 py-3">
                      {r.state === "active" ? (
                        <span className="text-slate-700">Active</span>
                      ) : (
                        <span className="text-slate-500">Inactive</span>
                      )}
                      {missing.length > 0 ? (
                        <span className="ml-2 text-xs text-amber-700">
                          no {missing.join("/")}
                        </span>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {isInstructor && courseId ? (
        <div className="space-y-6">
          <CourseInvitePanel courseId={courseId} />
          <StudentRegistrationQueue courseId={courseId} enrollments={rows} />
        </div>
      ) : null}
    </div>
  );
}
