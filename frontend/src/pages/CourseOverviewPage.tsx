import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getCourseInvite,
  listAllAssignments,
  listAllCourseJoinRequests,
  listAllRoster,
  listCodeProjects,
  type Assignment,
  type CodeProjectListItem,
  type CourseDetail,
  type CourseInvite,
  type CourseJoinRequest,
  type RosterEnrollment,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

function missingIds(e: RosterEnrollment): string[] {
  const missing: string[] = [];
  if (!e.sis_user_id) missing.push("SIS ID");
  if (!e.login_id) missing.push("login ID");
  return missing;
}

function assignmentMapping(a: Assignment, project: CodeProjectListItem | undefined) {
  if (project || a.has_code_project) return "code-project" as const;
  if (a.has_template || a.has_batches || a.has_confirmed_matches || a.has_grades) {
    return "exam" as const;
  }
  return "unmapped" as const;
}

function StatCard({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <p className="text-sm text-slate-600">{label}</p>
      <p className="mt-1 text-2xl font-bold">{value}</p>
      {hint ? <p className="mt-1 text-xs text-slate-500">{hint}</p> : null}
    </div>
  );
}

export function CourseOverviewPage() {
  usePageTitle("Course overview");
  const { courseId } = useParams<{ courseId: string }>();
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [roster, setRoster] = useState<RosterEnrollment[] | null>(null);
  const [projects, setProjects] = useState<CodeProjectListItem[]>([]);
  const [joinRequests, setJoinRequests] = useState<CourseJoinRequest[] | null>(null);
  const [invite, setInvite] = useState<CourseInvite | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const courseDetail = await getCourse(courseId);
      const isInstructor = courseDetail.role === "instructor";
      const [a, r, p, j, inv] = await Promise.all([
        listAllAssignments(courseId),
        listAllRoster(courseId),
        listCodeProjects(courseId),
        isInstructor ? listAllCourseJoinRequests(courseId) : Promise.resolve(null),
        isInstructor
          ? getCourseInvite(courseId).catch((e: unknown) => {
              if (e instanceof ApiError && e.status === 404) return null;
              throw e;
            })
          : Promise.resolve(null),
      ]);
      setCourse(courseDetail);
      setAssignments(a);
      setRoster(r);
      setProjects(p);
      setJoinRequests(j);
      setInvite(inv);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load course overview.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && (!course || !assignments || !roster)) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!course || !assignments || !roster) {
    return <LoadingState label="Loading course overview…" />;
  }

  const projectByAssignmentId = new Map(
    projects.map((p) => [String(p.assignment_id), p]),
  );
  const active = roster.filter((r) => r.state === "active");
  const inactive = roster.filter((r) => r.state === "inactive");
  const needsReview = roster.filter((r) => r.needs_review);
  const missingCount = roster.filter((r) => missingIds(r).length > 0).length;
  const pendingJoins = joinRequests?.filter((r) => r.status === "pending") ?? null;
  const joined = joinRequests?.filter((r) => r.status === "approved") ?? null;
  const canViewJoinStats = course.role === "instructor";

  return (
    <div className="space-y-6">
      <CourseTabs courseName={course.name} active="overview" />

      <section aria-labelledby="course-stats-heading" className="space-y-3">
        <h2 id="course-stats-heading" className="text-lg font-semibold">
          Course statistics
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <StatCard label="Synced students" value={String(roster.length)} />
          <StatCard label="Active" value={String(active.length)} />
          <StatCard label="Inactive" value={String(inactive.length)} />
          <StatCard
            label="Pending joins"
            value={canViewJoinStats ? String(pendingJoins?.length ?? 0) : "—"}
            hint={canViewJoinStats ? undefined : "Instructors only"}
          />
          <StatCard
            label="Joined"
            value={canViewJoinStats ? String(joined?.length ?? 0) : "—"}
            hint={canViewJoinStats ? undefined : "Instructors only"}
          />
          <StatCard label="Needs review" value={String(needsReview.length)} />
          <StatCard label="Missing IDs" value={String(missingCount)} />
        </div>
        <p className="text-sm text-slate-600">
          Last assignment sync: {course.last_sync_at ? new Date(course.last_sync_at).toLocaleString() : "Never"}
          {" · "}
          Last roster sync:{" "}
          {course.last_roster_sync_at
            ? new Date(course.last_roster_sync_at).toLocaleString()
            : "Never"}
        </p>
      </section>

      {invite?.token ? (
        <section aria-labelledby="course-invite-heading" className="space-y-3">
          <h2 id="course-invite-heading" className="text-lg font-semibold">
            Student join invite
          </h2>
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <p className="text-sm font-medium text-slate-700">Current join code</p>
            <p className="mt-2 break-all rounded bg-slate-50 px-3 py-2 font-mono text-sm">
              {invite.token}
            </p>
            {invite.invite_path ? (
              <p className="mt-2 break-all rounded bg-slate-50 px-3 py-2 font-mono text-xs text-slate-600">
                {`${window.location.origin}${invite.invite_path}`}
              </p>
            ) : null}
            <div className="mt-3 flex flex-wrap items-center gap-3">
              {invite.invite_path ? (
                <button
                  type="button"
                  onClick={() =>
                    void navigator.clipboard?.writeText(
                      `${window.location.origin}${invite.invite_path}`,
                    )
                  }
                  className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800"
                >
                  Copy link
                </button>
              ) : null}
              <Link
                to={`/courses/${courseId}/roster`}
                className="text-sm text-sky-700 hover:underline"
              >
                Manage invite on Roster →
              </Link>
            </div>
            {invite.active === false ? (
              <p className="mt-2 text-xs text-slate-500">
                This code is disabled and will not accept join requests until
                re-enabled.
              </p>
            ) : null}
          </div>
        </section>
      ) : null}

      <section aria-labelledby="course-assignments-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="course-assignments-heading" className="text-lg font-semibold">
            LMS assignments
          </h2>
          <Link
            to={`/courses/${courseId}/exams`}
            className="text-sm text-sky-700 hover:underline"
          >
            Open Exams →
          </Link>
        </div>
        {assignments.length === 0 ? (
          <EmptyState
            title="No synced assignments"
            description="Assignments appear here after a sync imports them from the LMS."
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
                    Points
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    LMS status
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Gradely mapping
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Action
                  </th>
                </tr>
              </thead>
              <tbody>
                {assignments.map((a) => {
                  const project = projectByAssignmentId.get(a.id);
                  const mapping = assignmentMapping(a, project);
                  return (
                    <tr key={a.id} className="border-b border-slate-100 last:border-0">
                      <td className="px-4 py-3">{a.name}</td>
                      <td className="px-4 py-3">{a.points_possible}</td>
                      <td className="px-4 py-3">
                        {a.published ? (
                          <span className="text-slate-700">Published</span>
                        ) : (
                          <span className="text-slate-500">Unpublished</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {mapping === "code-project" ? (
                          <span className="text-emerald-700">Code project</span>
                        ) : mapping === "exam" ? (
                          <span className="text-sky-700">Exam</span>
                        ) : (
                          <span className="text-slate-500">Unmapped</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {mapping === "code-project" ? (
                          project ? (
                            <Link
                              to={`/courses/${courseId}/code-projects/${project.id}/submissions`}
                              className="text-sky-700 hover:underline"
                            >
                              Grade
                            </Link>
                          ) : (
                            <Link
                              to={`/courses/${courseId}/code-projects`}
                              className="text-sky-700 hover:underline"
                            >
                              Open projects
                            </Link>
                          )
                        ) : mapping === "exam" ? (
                          <Link
                            to={`/courses/${courseId}/assignments/${a.id}/grading-matrix`}
                            className="text-sky-700 hover:underline"
                          >
                            Grade
                          </Link>
                        ) : (
                          <Link
                            to={`/courses/${courseId}/exams`}
                            className="text-sky-700 hover:underline"
                          >
                            Set up
                          </Link>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
