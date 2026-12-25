import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  ApiError,
  createLocalAssignment,
  getCourse,
  getCourseInvite,
  listAllAssignments,
  listAllCourseJobs,
  listAllCourseJoinRequests,
  listAllRoster,
  listCodeProjectSyncPrompts,
  listCodeProjects,
  listPdfAssignments,
  listQuizzes,
  syncCourseMetadata,
  syncCourseRoster,
  type Assignment,
  type CodeProjectListItem,
  type CourseDetail,
  type CourseInvite,
  type CourseJoinRequest,
  type Job,
  type PdfAssignmentListItem,
  type QuizListItem,
  type RosterEnrollment,
  type SyncPrompt,
} from "../api/client";
import { CopyIconButton } from "../components/CopyIconButton";
import { CoursePackageExportDialog, CoursePackageImportDialog } from "../components/CoursePackageDialogs";
import { PageHeader, PageState } from "../components/PageHeader";
import { StatusBadge } from "../components/StatusBadge";
import { StatusText } from "../components/StatusText";
import { SyncPromptsPanel } from "../components/SyncPromptsPanel";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { formatLocalDateTime } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { InlineRouterLink } from "../components/InlineLink";
import { formatPoints } from "../lib/points";
import { ScrollRegion } from "../components/ScrollRegion";

const ACTIVE_STATUSES = new Set(["pending", "running"]);
const ASSIGNMENT_SYNC_KIND = "lms.course_metadata";
const ROSTER_SYNC_KIND = "lms.roster_sync";
const SYNC_KINDS = new Set([ASSIGNMENT_SYNC_KIND, ROSTER_SYNC_KIND]);

function missingIds(e: RosterEnrollment): string[] {
  const missing: string[] = [];
  if (!e.sis_user_id) missing.push("SIS ID");
  if (!e.login_id) missing.push("login ID");
  return missing;
}

function assignmentMapping(a: Assignment, project: CodeProjectListItem | undefined) {
  if (project || a.has_code_project) return "code-project" as const;
  if (a.has_pdf_assignment) return "pdf-assignment" as const;
  if (a.has_quiz) return "quiz" as const;
  if (
    a.has_template ||
    a.has_batches ||
    a.has_confirmed_matches ||
    a.has_outline ||
    a.has_grades
  ) {
    return "exam" as const;
  }
  return "unmapped" as const;
}

// The overview action is the last enabled phase link on the exams page:
// Review needs grades, Grading confirmed matches, Matches batches,
// Batches a template; Outline and initial Template setup are always
// enabled for staff when shown. Returns [label, path suffix].
function examStage(
  a: Assignment,
  isStaff: boolean,
): readonly [string, string] {
  if (a.has_grades) return ["Review", "review"];
  if (a.has_confirmed_matches) return ["Grading", "grading-matrix"];
  if (isStaff && a.has_batches) return ["Matches", "verify-matches"];
  if (isStaff && a.has_template) return ["Batches", "scan-batches"];
  if (isStaff) return ["Template", "exam-template"];
  return ["Outline", "outline"];
}

function isActiveJob(job: Job): boolean {
  return ACTIVE_STATUSES.has(job.status);
}

// State chip for an LMS assignment row: when the assignment maps to a
// CornMark entity, mirror that entity's state exactly as its dedicated
// page does; otherwise fall back to the LMS published flag and
// unlock/due window.
function assignmentStateChip(
  a: Assignment,
  project: CodeProjectListItem | undefined,
  pdf: PdfAssignmentListItem | undefined,
  quiz: QuizListItem | undefined,
): { state: string; label: string } {
  if (project) {
    const ds = deriveDisplayState(
      project.state === "published",
      project.open_at,
      project.due_at,
    );
    return {
      state: ds,
      label:
        ds === "published"
          ? `Published${project.active_version ? ` (v${project.active_version.version})` : ""}`
          : displayStateLabel(ds),
    };
  }
  if (pdf) {
    const ds = deriveDisplayState(
      pdf.state === "published",
      pdf.open_at ?? pdf.effective_open_at,
      pdf.due_at ?? pdf.effective_due_at,
    );
    return { state: ds, label: displayStateLabel(ds) };
  }
  if (quiz) {
    const ds = deriveDisplayState(
      quiz.state === "published",
      quiz.open_at ?? quiz.effective_open_at,
      quiz.due_at ?? quiz.effective_due_at,
    );
    return { state: ds, label: displayStateLabel(ds) };
  }
  const ds = deriveDisplayState(a.published, a.unlock_at, a.due_at);
  return ds === "draft"
    ? { state: "unpublished", label: "Unpublished" }
    : { state: ds, label: displayStateLabel(ds) };
}

function latestJobForKind(jobs: Job[], kind: string): Job | undefined {
  return (
    jobs.find((job) => job.kind === kind && isActiveJob(job)) ??
    jobs.find((job) => job.kind === kind)
  );
}

function formatSyncTime(value: string | null): string {
  return value ? formatLocalDateTime(value) : "Never";
}

function StatCard({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <p className="text-sm text-slate-600">{label}</p>
      <p className="mt-1 text-2xl font-bold">{value}</p>
      {hint ? <p className="mt-1 text-xs text-slate-600">{hint}</p> : null}
    </div>
  );
}

function SyncPanel({
  title,
  noun,
  lastSyncAt,
  job,
  reportedError,
  stale,
  lmsLinked,
  canSync,
  actionLabel,
  onSync,
}: {
  title: string;
  noun: string;
  lastSyncAt: string | null;
  job: Job | undefined;
  reportedError?: string;
  stale?: boolean;
  lmsLinked: boolean;
  canSync: boolean;
  actionLabel: string;
  onSync: () => Promise<void>;
}) {
  const activeJob = job !== undefined && isActiveJob(job);
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold text-slate-900">{title}</h3>
          <StatusText className="mt-1 text-sm text-slate-600">
            Last synced: {formatSyncTime(lastSyncAt)}
          </StatusText>
        </div>
        {canSync ? (
          <div className="flex flex-col items-end gap-1">
            <Button variant="primary" size="lg"
              disabled={!lmsLinked || activeJob}
              onClick={() => void onSync()}
            >
              {activeJob ? "Syncing…" : actionLabel}
            </Button>
            {!lmsLinked ? (
              <span className="text-xs text-slate-600">
                Course is not linked to an LMS
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="mt-2 space-y-1 text-sm">
        {activeJob ? (
          <p className="text-sky-700">
            <StatusText as="span" className="inline">
              Syncing…
            </StatusText>{" "}
            {job.completed_items}/{job.total_items} items completed.
          </p>
        ) : null}
        {job?.status === "failed" ? (
          <InlineError>
            Last {noun} sync failed
            {job.error ? `: ${job.error}` : "."}
          </InlineError>
        ) : null}
        {job?.status === "cancelled" ? (
          <StatusText className="text-slate-600">
            Last {noun} sync was cancelled.
          </StatusText>
        ) : null}
        {reportedError ? (
          <InlineError>Sync reported issues: {reportedError}</InlineError>
        ) : null}
        {stale ? (
          <StatusText className="text-amber-700">
            Cached assignment metadata may be stale.
          </StatusText>
        ) : null}
      </div>
    </div>
  );
}

export function CourseOverviewPage() {
  usePageTitle("Course overview");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [roster, setRoster] = useState<RosterEnrollment[] | null>(null);
  const [projects, setProjects] = useState<CodeProjectListItem[]>([]);
  const [pdfAssignments, setPdfAssignments] = useState<PdfAssignmentListItem[]>([]);
  const [quizzes, setQuizzes] = useState<QuizListItem[]>([]);
  const [joinRequests, setJoinRequests] = useState<CourseJoinRequest[] | null>(null);
  const [syncPrompts, setSyncPrompts] = useState<SyncPrompt[]>([]);
  const [invite, setInvite] = useState<CourseInvite | null>(null);
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [creatingAssignment, setCreatingAssignment] = useState(false);
  const [newAssignmentName, setNewAssignmentName] = useState("");
  const [newAssignmentPoints, setNewAssignmentPoints] = useState("100");
  const [creatingAssignmentPending, setCreatingAssignmentPending] = useState(false);
  const [showPackageExport, setShowPackageExport] = useState(false);
  const [showPackageImport, setShowPackageImport] = useState(false);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const courseDetail = await getCourse(courseId);
      const isInstructor = courseDetail.role === "instructor";
      const canManageStudentJoins =
        courseDetail.role === "instructor" || courseDetail.role === "ta";
      const [a, r, p, pdfs, qs, j, inv, courseJobs, prompts] = await Promise.all([
        listAllAssignments(courseId),
        listAllRoster(courseId),
        listCodeProjects(courseId),
        listPdfAssignments(courseId),
        listQuizzes(courseId),
        canManageStudentJoins ? listAllCourseJoinRequests(courseId) : Promise.resolve(null),
        isInstructor
          ? getCourseInvite(courseId).catch((e: unknown) => {
              if (e instanceof ApiError && e.status === 404) return null;
              throw e;
            })
          : Promise.resolve(null),
        listAllCourseJobs(courseId),
        // Staff-only endpoint; learners/non-members get 404 → no panel.
        listCodeProjectSyncPrompts(courseId).catch((e: unknown) => {
          if (e instanceof ApiError && e.status === 404) return [];
          throw e;
        }),
      ]);
      setCourse(courseDetail);
      setAssignments(a);
      setRoster(r);
      setProjects(p);
      setPdfAssignments(pdfs);
      setQuizzes(qs);
      setJoinRequests(j);
      setInvite(inv);
      setJobs(courseJobs);
      setSyncPrompts(prompts);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load course overview.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const hasActiveSyncJob =
    jobs?.some((job) => SYNC_KINDS.has(job.kind) && isActiveJob(job)) ?? false;

  useEffect(() => {
    if (!hasActiveSyncJob) return;
    const t = setInterval(() => void load(), 3000);
    return () => clearInterval(t);
  }, [hasActiveSyncJob, load]);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 2000);
    return () => clearTimeout(t);
  }, [toast]);

  if (error && (!course || !assignments || !roster || !jobs)) {
    return (
      <PageState title="Course overview">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!course || !assignments || !roster || !jobs) {
    return (
      <PageState title="Course overview">
        <LoadingState label="Loading course overview…" />
      </PageState>
    );
  }

  const projectByAssignmentId = new Map(
    projects.map((p) => [String(p.assignment_id), p]),
  );
  const pdfByAssignmentId = new Map(
    pdfAssignments.map((p) => [String(p.assignment_id), p]),
  );
  const quizByAssignmentId = new Map(
    quizzes.map((q) => [String(q.assignment_id), q]),
  );
  const active = roster.filter((r) => r.state === "active");
  const inactive = roster.filter((r) => r.state === "inactive");
  const needsReview = roster.filter((r) => r.needs_review);
  const missingCount = roster.filter((r) => missingIds(r).length > 0).length;
  const pendingJoins = joinRequests?.filter((r) => r.status === "pending") ?? null;
  const joined = joinRequests?.filter((r) => r.status === "approved") ?? null;
  const canViewJoinStats = course.role === "instructor" || course.role === "ta";
  const canSync = course.role === "instructor";
  const isInstructor = course.role === "instructor";
  const isStaff = course.role === "instructor" || course.role === "ta";
  const assignmentSyncJob = latestJobForKind(jobs, ASSIGNMENT_SYNC_KIND);
  const rosterSyncJob = latestJobForKind(jobs, ROSTER_SYNC_KIND);
  const termLabel = course.term
    ? course.term[0].toUpperCase() + course.term.slice(1)
    : "";
  const yearLabel =
    course.year !== null && course.year !== undefined ? String(course.year) : "";
  const termYearLabel = [termLabel, yearLabel].filter(Boolean).join(" ");

  async function handleAssignmentSync() {
    if (!courseId) return;
    try {
      await syncCourseMetadata(courseId);
      setActionError(null);
      await load();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Assignment sync request failed.");
    }
  }

  async function handleRosterSync() {
    if (!courseId) return;
    try {
      await syncCourseRoster(courseId);
      setActionError(null);
      await load();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Roster sync request failed.");
    }
  }

  async function handleCreateAssignment() {
    if (!courseId) return;
    const name = newAssignmentName.trim();
    if (!name) {
      setActionError("Assignment name is required.");
      return;
    }
    setCreatingAssignmentPending(true);
    try {
      const assignment = await createLocalAssignment(courseId, {
        name,
        points_possible: newAssignmentPoints.trim() || "100",
      });
      setActionError(null);
      setCreatingAssignment(false);
      setNewAssignmentName("");
      navigate(`/courses/${courseId}/assignments/${assignment.id}/setup`);
    } catch (e) {
      setActionError(
        e instanceof Error ? e.message : "Failed to create the assignment.",
      );
    } finally {
      setCreatingAssignmentPending(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Course overview" />

      {actionError ? (
        <InlineError panel>{actionError}</InlineError>
      ) : null}

      <section aria-labelledby="course-sync-heading" className="space-y-3">
        <div className="flex items-center justify-between gap-3">
          <h2 id="course-sync-heading" className="text-lg font-semibold">
            LMS sync
          </h2>
          {!course.has_lms ? (
            <p className="text-sm text-slate-600">Not linked to an LMS</p>
          ) : null}
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <SyncPanel
            title="Assignments"
            noun="assignment"
            lastSyncAt={course.last_sync_at}
            job={assignmentSyncJob}
            reportedError={course.last_sync_error}
            stale={course.sync_stale}
            lmsLinked={course.has_lms}
            canSync={canSync}
            actionLabel="Sync assignments"
            onSync={handleAssignmentSync}
          />
          <SyncPanel
            title="Roster"
            noun="roster"
            lastSyncAt={course.last_roster_sync_at}
            job={rosterSyncJob}
            lmsLinked={course.has_lms}
            canSync={canSync}
            actionLabel="Sync roster"
            onSync={handleRosterSync}
          />
        </div>
      </section>

      <SyncPromptsPanel
        courseId={courseId ?? ""}
        timeZone={course.lms_time_zone ?? null}
        prompts={syncPrompts}
        onResolved={(promptId) => {
          setSyncPrompts((prev) => prev.filter((p) => p.id !== promptId));
          // Refetch so a concurrently in-flight load() can't resurrect the
          // resolved prompt from a stale response.
          void load();
        }}
      />

      {(course.description || termYearLabel) && (
        <section aria-labelledby="course-details-heading" className="space-y-3">
          <h2 id="course-details-heading" className="text-lg font-semibold">
            Course details
          </h2>
          <div className="rounded-lg border border-slate-200 bg-white p-4 text-sm">
            {termYearLabel ? (
              <p className="font-medium">{termYearLabel}</p>
            ) : null}
            {course.description ? (
              <p className="mt-1 whitespace-pre-wrap text-slate-700">
                {course.description}
              </p>
            ) : null}
          </div>
        </section>
      )}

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
            hint={canViewJoinStats ? undefined : "Course staff only"}
          />
          <StatCard
            label="Joined"
            value={canViewJoinStats ? String(joined?.length ?? 0) : "—"}
            hint={canViewJoinStats ? undefined : "Course staff only"}
          />
          <StatCard label="Needs review" value={String(needsReview.length)} />
          <StatCard label="Missing IDs" value={String(missingCount)} />
        </div>
      </section>

      <section aria-labelledby="course-assignments-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="course-assignments-heading" className="text-lg font-semibold">
            {course.has_lms ? "LMS assignments" : "Assignments"}
          </h2>
          {isStaff ? (
            <div className="flex flex-wrap gap-2">
              {isInstructor ? (
                <Button variant="secondary" size="lg" onClick={() => setShowPackageExport(true)}>
                  Export
                </Button>
              ) : null}
              <Button variant="secondary" size="lg" onClick={() => setShowPackageImport(true)}>
                Import
              </Button>
              {isInstructor && (course.lms_provider === "lti" || !course.has_lms) ? (
                <Button variant="primary" size="lg"
                  onClick={() => setCreatingAssignment((v) => !v)}
                >
                  New assignment
                </Button>
              ) : null}
            </div>
          ) : null}
        </div>
        {creatingAssignment ? (
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <p className="text-sm text-slate-600">
              {course.has_lms
                ? "Creates a CornMark assignment with no LMS counterpart yet. Link it to the LMS later via an LTI assignment deep link; grade export and submission import stay disabled until then."
                : "Creates a CornMark-native assignment. This course has no LMS connection, so grade export and submission import stay disabled; if the course is later linked to an LMS, the assignment can be bound via an LTI deep link."}
            </p>
            <div className="mt-3 flex flex-wrap items-end gap-3">
              <label className="text-sm font-medium text-slate-900">
                Name
                <input
                  type="text"
                  value={newAssignmentName}
                  onChange={(event) => setNewAssignmentName(event.target.value)}
                  className="mt-1 block w-64 rounded border border-slate-300 px-3 py-2 text-sm"
                />
              </label>
              <label className="text-sm font-medium text-slate-900">
                Points possible
                <input
                  type="text"
                  inputMode="decimal"
                  value={newAssignmentPoints}
                  onChange={(event) => setNewAssignmentPoints(event.target.value)}
                  className="mt-1 block w-28 rounded border border-slate-300 px-3 py-2 text-sm"
                />
              </label>
              <Button variant="primary" size="lg"
                disabled={creatingAssignmentPending}
                onClick={() => void handleCreateAssignment()}
              >
                {creatingAssignmentPending ? "Creating…" : "Create"}
              </Button>
              <Button variant="secondary" size="lg" className="hover:border-slate-500"
                disabled={creatingAssignmentPending}
                onClick={() => setCreatingAssignment(false)}
              >
                Cancel
              </Button>
            </div>
          </div>
        ) : null}
        {assignments.length === 0 ? (
          <EmptyState
            title={course.has_lms ? "No synced assignments" : "No assignments yet"}
            description={
              course.has_lms
                ? "Assignments appear here after a sync imports them from the LMS."
                : "Create an assignment above, then set up a quiz, code project, direct-upload assignment, or exam on it."
            }
          />
        ) : (
          <ScrollRegion label="Coursework overview table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Name
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Points
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    CornMark mapping
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Action
                  </th>
                </tr>
              </thead>
              <tbody>
                {assignments.map((a) => {
                  const project = projectByAssignmentId.get(a.id);
                  const pdf = pdfByAssignmentId.get(a.id);
                  const quiz = quizByAssignmentId.get(a.id);
                  const mapping = assignmentMapping(a, project);
                  const stage =
                    mapping === "exam" ? examStage(a, isStaff) : null;
                  const chip = assignmentStateChip(a, project, pdf, quiz);
                  return (
                    <tr key={a.id} className="border-b border-slate-100 last:border-0">
                      <td className="px-3 py-2">
                        {a.name}{" "}
                        {a.lms_linked === false ? (
                          <>
                            <span
                              className="ml-1 rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800"
                              title="Not linked to an LMS assignment yet — created in CornMark. Grade export and submission import are disabled until it is linked via LTI."
                            >
                              Unlinked
                            </span>
                            <div className="mt-1 text-xs text-amber-800">
                              Created in CornMark; link through LTI before grade export
                              or submission import.
                            </div>
                          </>
                        ) : null}{" "}
                        <StatusBadge state={chip.state} className="ml-2">
                          {chip.label}
                        </StatusBadge>
                      </td>
                      <td className="px-3 py-2">{formatPoints(a.points_possible)}</td>
                      <td className="px-3 py-2">
                        {mapping === "code-project" ? (
                          <span className="text-emerald-700">Code project</span>
                        ) : mapping === "pdf-assignment" ? (
                          <span className="text-violet-700">Assignment</span>
                        ) : mapping === "exam" ? (
                          <span className="text-sky-700">Exam</span>
                        ) : mapping === "quiz" ? (
                          <span className="text-teal-700">Quiz</span>
                        ) : (
                          <span className="text-slate-600">Unmapped</span>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        {mapping === "code-project" ? (
                          <>
                            <InlineRouterLink
                              to={
                                project
                                  ? `/courses/${courseId}/code-projects/${project.id}`
                                  : `/courses/${courseId}/code-projects`
                              }
                            >
                              View
                            </InlineRouterLink>
                            {project?.state === "published" &&
                              project.submitted_count > 0 && (
                                <InlineRouterLink
                                  to={`/courses/${courseId}/code-projects/${project.id}/submissions`}
                                  className="ml-3"
                                >
                                  Grade
                                </InlineRouterLink>
                              )}
                          </>
                        ) : mapping === "pdf-assignment" ? (
                          <InlineRouterLink
                            to={
                              pdf
                                ? `/courses/${courseId}/assignments/${pdf.assignment_id}`
                                : `/courses/${courseId}/assignments`
                            }
                          >
                            View
                          </InlineRouterLink>
                        ) : mapping === "exam" && stage ? (
                          <InlineRouterLink
                            to={`/courses/${courseId}/${
                              stage[1] === "review" || stage[1] === "grading-matrix"
                                ? "assignments"
                                : "exams"
                            }/${a.id}/${stage[1]}`}
                          >
                            {stage[0]}
                          </InlineRouterLink>
                        ) : mapping === "quiz" ? (
                          <InlineRouterLink
                            to={
                              quiz
                                ? `/courses/${courseId}/quizzes/${quiz.id}`
                                : `/courses/${courseId}/quizzes`
                            }
                          >
                            View
                          </InlineRouterLink>
                        ) : (
                          <InlineRouterLink
                            to={`/courses/${courseId}/assignments/${a.id}/setup`}
                          >
                            Set up
                          </InlineRouterLink>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </section>
      {showPackageExport && courseId ? (
        <CoursePackageExportDialog
          courseId={courseId}
          onClose={() => setShowPackageExport(false)}
        />
      ) : null}
      {showPackageImport && courseId ? (
        <CoursePackageImportDialog
          courseId={courseId}
          canCreateNew={isInstructor && (course.lms_provider === "lti" || !course.has_lms)}
          canApplyTeachingDefaults={isInstructor}
          onClose={() => setShowPackageImport(false)}
          onComplete={load}
        />
      ) : null}

      {invite?.token ? (
        <section aria-labelledby="course-invite-heading" className="space-y-3">
          <h2 id="course-invite-heading" className="text-lg font-semibold">
            Student join invite
          </h2>
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <p className="text-sm font-medium text-slate-700">Current join code</p>
            <div className="mt-2 flex items-start gap-2 rounded bg-slate-50 px-3 py-2">
              <p className="min-w-0 flex-1 break-all font-mono text-sm">
                {invite.token}
              </p>
              <CopyIconButton
                label="Copy invite code"
                value={invite.token}
                onCopied={() => setToast("Invite code copied to clipboard")}
              />
            </div>
            {invite.invite_path ? (
              <div className="mt-2 flex items-start gap-2 rounded bg-slate-50 px-3 py-2">
                <p className="min-w-0 flex-1 break-all font-mono text-xs text-slate-600">
                  {`${window.location.origin}${invite.invite_path}`}
                </p>
                <CopyIconButton
                  label="Copy link"
                  value={`${window.location.origin}${invite.invite_path}`}
                  onCopied={() => setToast("Join link copied to clipboard")}
                />
              </div>
            ) : null}
            <div className="mt-3">
              <InlineRouterLink
                to={`/courses/${courseId}/roster`}
                className="text-sm"
              >
                Manage invite on Roster →
              </InlineRouterLink>
            </div>
            {invite.active === false ? (
              <p className="mt-2 text-xs text-slate-600">
                This code is disabled and will not accept join requests until
                re-enabled.
              </p>
            ) : null}
          </div>
        </section>
      ) : null}

      {toast ? (
        <div
          role="status"
          className="fixed bottom-4 left-1/2 z-50 -translate-x-1/2 rounded-md bg-slate-900 px-4 py-2 text-sm text-white shadow-lg"
        >
          {toast}
        </div>
      ) : null}
    </div>
  );
}
