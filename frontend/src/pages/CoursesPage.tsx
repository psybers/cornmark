import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import {
  listConnections,
  listConnectionJobs,
  listCourses,
  listCourseJobs,
  syncConnectionMetadata,
  syncCourseMetadata,
  type Connection,
  type Course,
  type Job,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "../components/states";

const ACTIVE_STATUSES = new Set(["pending", "running"]);
const POLL_MS = 3000;

function isActive(job: Job): boolean {
  return ACTIVE_STATUSES.has(job.status);
}

function SyncBadge({ course, job }: { course: Course; job?: Job }) {
  if (job && isActive(job)) {
    const pct =
      job.total_items > 0 ? Math.round((job.completed_items / job.total_items) * 100) : 0;
    return (
      <span role="status" className="text-sm text-sky-700">
        Syncing… {job.completed_items}/{job.total_items} ({pct}%)
      </span>
    );
  }
  if (job?.status === "failed" || course.last_sync_error) {
    return (
      <span role="alert" className="text-sm text-red-700">
        Sync failed{course.last_sync_error ? `: ${course.last_sync_error}` : ""}
      </span>
    );
  }
  if (!course.last_sync_at) {
    return <span className="text-sm text-slate-500">Never synced</span>;
  }
  const when = new Date(course.last_sync_at).toLocaleString();
  if (course.sync_stale) {
    return (
      <span className="text-sm font-medium text-amber-700">
        Stale — last synced {when}
      </span>
    );
  }
  return <span className="text-sm text-slate-500">Synced {when}</span>;
}

function CourseCard({
  course,
  job,
  syncing,
  onSync,
}: {
  course: Course;
  job?: Job;
  syncing: boolean;
  onSync: (course: Course) => void;
}) {
  const jobActive = job !== undefined && isActive(job);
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
      <div className="mt-2">
        <SyncBadge course={course} job={job} />
      </div>
      <div className="mt-auto pt-4">
        {course.role === "instructor" ? (
          <button
            type="button"
            disabled={syncing || jobActive || !course.has_lms}
            onClick={() => onSync(course)}
            className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            {jobActive ? "Syncing…" : "Sync assignments"}
          </button>
        ) : null}
      </div>
    </li>
  );
}

function CourseGrid({
  courses,
  jobsByCourse,
  syncing,
  onSync,
}: {
  courses: Course[];
  jobsByCourse: Record<string, Job>;
  syncing: boolean;
  onSync: (course: Course) => void;
}) {
  return (
    <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Course list">
      {courses.map((course) => (
        <CourseCard
          key={course.id}
          course={course}
          job={jobsByCourse[course.id]}
          syncing={syncing}
          onSync={onSync}
        />
      ))}
    </ul>
  );
}

export function CoursesPage() {
  const [courses, setCourses] = useState<Course[] | null>(null);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [jobsByCourse, setJobsByCourse] = useState<Record<string, Job>>({});
  const [connJobs, setConnJobs] = useState<Record<string, Job>>({});
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const refreshJobs = useCallback(async (courseList: Course[], connList: Connection[]) => {
    const entries = await Promise.all(
      courseList.map(async (c) => {
        try {
          const res = await listCourseJobs(c.id);
          const active = res.results.find((j) => isActive(j)) ?? res.results[0];
          return [c.id, active] as const;
        } catch {
          return [c.id, undefined] as const;
        }
      }),
    );
    const courseJobs: Record<string, Job> = {};
    for (const [id, j] of entries) if (j) courseJobs[id] = j;
    setJobsByCourse(courseJobs);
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
    try {
      const [courseRes, connRes] = await Promise.all([listCourses(), listConnections()]);
      setCourses(courseRes.results);
      setConnections(connRes.results);
      setError(null);
      void refreshJobs(courseRes.results, connRes.results);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load courses.");
    }
  }, [refreshJobs]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Poll while any job is active so progress/stale state stays fresh.
  useEffect(() => {
    const anyActive =
      Object.values(jobsByCourse).some(isActive) || Object.values(connJobs).some(isActive);
    if (!anyActive || pollRef.current) return;
    pollRef.current = setInterval(() => void load(), POLL_MS);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = null;
    };
  }, [jobsByCourse, connJobs, courses, refreshJobs, load]);

  async function handleCourseSync(course: Course) {
    setSyncing(true);
    try {
      await syncCourseMetadata(course.id);
      if (courses) void refreshJobs(courses, connections);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Sync request failed.");
    } finally {
      setSyncing(false);
    }
  }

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
    } else {
      unlinked.push(course);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-bold">Courses</h2>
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
                aria-label={`LMS connection ${conn.provider}`}
                className="space-y-4"
              >
                <div className="flex items-center justify-between rounded-lg border border-slate-200 bg-white p-4">
                  <div>
                    <h2 className="font-semibold">
                      {conn.provider} connection
                      <span className="ml-2 text-sm font-normal text-slate-500">
                        {conn.status}
                      </span>
                    </h2>
                    <SyncBadge
                      course={
                        {
                          last_sync_at: conn.last_synced_at,
                          last_sync_error: "",
                          sync_stale: false,
                        } as Course
                      }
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
                {connCourses.length > 0 ? (
                  <CourseGrid
                    courses={connCourses}
                    jobsByCourse={jobsByCourse}
                    syncing={syncing}
                    onSync={(c) => void handleCourseSync(c)}
                  />
                ) : null}
              </section>
            );
          })}

          {unlinked.length > 0 ? (
            <section aria-label="Courses not linked to an LMS" className="space-y-4">
              <h2 className="text-lg font-semibold text-slate-700">
                Not linked to an LMS
              </h2>
              <CourseGrid
                courses={unlinked}
                jobsByCourse={jobsByCourse}
                syncing={syncing}
                onSync={(c) => void handleCourseSync(c)}
              />
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}
