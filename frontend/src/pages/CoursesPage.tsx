import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import {
  getAppConfig,
  listConnections,
  listConnectionJobs,
  listCourses,
  syncConnectionMetadata,
  type AppConfig,
  type Connection,
  type Course,
  type Job,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, LoadingState } from "../components/states";

const ACTIVE_STATUSES = new Set(["pending", "running"]);
const POLL_MS = 3000;
// Idle poll keeps badges (pending sync prompts, sync state) fresh when a
// sync was started elsewhere; fast polling takes over while any sync is
// active.
const IDLE_POLL_MS = 30000;

function isActive(job: Job): boolean {
  return ACTIVE_STATUSES.has(job.status);
}

function providerLabel(
  providers: AppConfig["lms_providers"],
  key: string,
): string {
  const name = providers.find((p) => p.key === key)?.name ?? key;
  return name.charAt(0).toUpperCase() + name.slice(1);
}

function ConnectionSyncBadge({
  lastSyncedAt,
  job,
}: {
  lastSyncedAt: string | null;
  job?: Job;
}) {
  if (job && isActive(job)) {
    const pct =
      job.total_items > 0 ? Math.round((job.completed_items / job.total_items) * 100) : 0;
    return (
      <span role="status" className="text-sm text-sky-700">
        Syncing… {job.completed_items}/{job.total_items} ({pct}%)
      </span>
    );
  }
  if (job?.status === "failed") {
    return (
      <span role="alert" className="text-sm text-red-700">
        Sync failed{job.error ? `: ${job.error}` : ""}
      </span>
    );
  }
  if (!lastSyncedAt) {
    return <span className="text-sm text-slate-500">Never synced</span>;
  }
  return (
    <span className="text-sm text-slate-500">
      Synced {new Date(lastSyncedAt).toLocaleString()}
    </span>
  );
}

function CourseCard({ course }: { course: Course }) {
  return (
    <li className="flex flex-col rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-2">
        <Link
          to={`/courses/${course.id}`}
          className="font-semibold text-sky-800 hover:underline"
        >
          {course.name}
        </Link>
        {course.role ? (
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
            {course.role}
          </span>
        ) : null}
      </div>
      {(course.pending_sync_prompt_count ?? 0) > 0 ? (
        <Link
          to={`/courses/${course.id}`}
          className="mt-2 inline-flex w-fit items-center rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800 hover:bg-amber-100"
        >
          {course.pending_sync_prompt_count} LMS change
          {course.pending_sync_prompt_count === 1 ? "" : "s"} to review
        </Link>
      ) : null}
    </li>
  );
}

function CourseGrid({ courses }: { courses: Course[] }) {
  return (
    <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Course list">
      {courses.map((course) => (
        <CourseCard key={course.id} course={course} />
      ))}
    </ul>
  );
}

export function CoursesPage() {
  const [courses, setCourses] = useState<Course[] | null>(null);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [connJobs, setConnJobs] = useState<Record<string, Job>>({});
  const [providers, setProviders] = useState<AppConfig["lms_providers"]>([]);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const loadingRef = useRef(false);

  const refreshConnectionJobs = useCallback(async (connList: Connection[]) => {
    const connEntries = await Promise.all(
      connList.map(async (conn) => {
        try {
          const res = await listConnectionJobs(conn.id);
          const active = res.results.find((j) => isActive(j)) ?? res.results[0];
          return [conn.id, active] as const;
        } catch {
          return [conn.id, undefined] as const;
        }
      }),
    );
    const connectionJobs: Record<string, Job> = {};
    for (const [id, j] of connEntries) if (j) connectionJobs[id] = j;
    setConnJobs(connectionJobs);
  }, []);

  const load = useCallback(async () => {
    // The always-on poll can overlap a slow request; skip rather than
    // stack duplicate fetches.
    if (loadingRef.current) return;
    loadingRef.current = true;
    try {
      const [courseRes, connRes] = await Promise.all([listCourses(), listConnections()]);
      setCourses(courseRes.results);
      setConnections(connRes.results);
      setError(null);
      void refreshConnectionJobs(connRes.results);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load courses.");
    } finally {
      loadingRef.current = false;
    }
  }, [refreshConnectionJobs]);

  useEffect(() => {
    void Promise.resolve().then(load);
    getAppConfig()
      .then((config) => setProviders(config.lms_providers ?? []))
      .catch(() => {});
  }, [load]);

  // Poll continuously: fast while any connection- or course-level sync is
  // active (so badges/progress stay fresh), slow otherwise so syncs
  // started in another tab still update the page.
  const anySyncActive =
    Object.values(connJobs).some(isActive) ||
    (courses?.some((c) => c.sync_in_progress) ?? false);
  useEffect(() => {
    const t = setInterval(
      () => void load(),
      anySyncActive ? POLL_MS : IDLE_POLL_MS,
    );
    return () => clearInterval(t);
  }, [anySyncActive, load]);

  async function handleConnectionSync(conn: Connection) {
    setSyncing(true);
    try {
      await syncConnectionMetadata(conn.id);
      void load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Sync request failed.");
    } finally {
      setSyncing(false);
    }
  }

  if (error && !courses) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!courses) {
    return <LoadingState label="Loading courses…" />;
  }

  const connIds = new Set(connections.map((c) => String(c.id)));
  const coursesByConn = new Map<string, Course[]>();
  // LTI deployment connections are platform anchors hidden from the
  // connections list (ADR 0096), and a course may be designated to a
  // connection owned by another instructor — both have an lms_connection
  // that matches no listed connection yet are still LMS-linked.
  const ltiLinked: Course[] = [];
  const sharedLinked: Course[] = [];
  const unlinked: Course[] = [];
  for (const course of courses) {
    const key =
      course.lms_connection && connIds.has(course.lms_connection)
        ? course.lms_connection
        : null;
    if (key) {
      const list = coursesByConn.get(key) ?? [];
      list.push(course);
      coursesByConn.set(key, list);
    } else if (course.lms_connection) {
      (course.lms_provider === "lti" ? ltiLinked : sharedLinked).push(course);
    } else {
      unlinked.push(course);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <h2 className="text-xl font-bold">Courses</h2>
          <HelpLink slug="courses-and-roles" />
        </div>
        {unlinked.length > 0 ? (
          <p className="text-sm text-slate-500">
            {unlinked.length} course{unlinked.length === 1 ? "" : "s"} not linked to an
            LMS.
          </p>
        ) : null}
      </div>

      {courses.length === 0 ? (
        <EmptyState
          title="No courses yet"
          description="Connect an LMS account, then sync to import your visible courses."
        />
      ) : (
        <>
          {connections.map((conn) => {
            const job = connJobs[conn.id];
            const connCourses = coursesByConn.get(String(conn.id)) ?? [];
            return (
              <section
                key={conn.id}
                aria-label={`LMS connection ${providerLabel(providers, conn.provider)}`}
                className="space-y-4"
              >
                <div className="flex items-center justify-between rounded-lg border border-slate-200 bg-white p-4">
                  <div>
                    <h2 className="font-semibold">
                      {providerLabel(providers, conn.provider)} connection
                      <span className="ml-2 text-sm font-normal text-slate-500">
                        {conn.status}
                      </span>
                    </h2>
                    <ConnectionSyncBadge
                      lastSyncedAt={conn.last_synced_at}
                      job={job}
                    />
                  </div>
                  <button
                    type="button"
                    disabled={syncing || (job !== undefined && isActive(job))}
                    onClick={() => void handleConnectionSync(conn)}
                    className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                  >
                    {job && isActive(job) ? "Syncing…" : "Sync courses"}
                  </button>
                </div>
                {connCourses.length > 0 ? <CourseGrid courses={connCourses} /> : null}
              </section>
            );
          })}

          {ltiLinked.length > 0 ? (
            <section aria-label="Courses linked via LTI" className="space-y-4">
              <h2 className="text-lg font-semibold text-slate-700">
                Linked via LTI
              </h2>
              <CourseGrid courses={ltiLinked} />
            </section>
          ) : null}

          {sharedLinked.length > 0 ? (
            <section aria-label="Courses linked to a shared connection" className="space-y-4">
              <h2 className="text-lg font-semibold text-slate-700">
                Linked to a shared connection
              </h2>
              <CourseGrid courses={sharedLinked} />
            </section>
          ) : null}

          {unlinked.length > 0 ? (
            <section aria-label="Courses not linked to an LMS" className="space-y-4">
              <h2 className="text-lg font-semibold text-slate-700">
                Not linked to an LMS
              </h2>
              <CourseGrid courses={unlinked} />
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}
