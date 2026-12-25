import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import type { KeyboardEvent } from "react";

import { useSearchParams } from "react-router";
import { Link } from "react-router";

import {
  ApiError,
  cancelLearnerJoinRequest,
  getLearnerRegistration,
  listLearnerPdfAssignments,
  listLearnerProjects,
  listLearnerQuizzes,
  type LearnerCourseLink,
  type LearnerPdfAssignment,
  type LearnerProject,
  type LearnerQuizSummary,
  type LearnerRegistration,
} from "../api/client";
import { learnerItemPath } from "../lib/observer";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import {
  pdfSubmissionAvailability,
  projectSubmissionAvailability,
  quizSubmissionAvailability,
  type DescribedSubmissionAvailability,
} from "../lib/submissionAvailability";
import {
  pdfCourseworkAction,
  projectCourseworkAction,
  quizCourseworkAction,
} from "../lib/learnerCourseworkActions";
import { InlineRouterLink } from "./InlineLink";
import { LearnerCoursework } from "./LearnerCoursework";
import { HelpLink } from "./HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "./states";
import { Button } from "./Button";

const STATUS_BADGE: Record<
  LearnerCourseLink["status"],
  { label: string; className: string }
> = {
  pending: { label: "Pending", className: "bg-amber-100 text-amber-800" },
  approved: { label: "Approved", className: "bg-emerald-100 text-emerald-800" },
  rejected: { label: "Rejected", className: "bg-red-100 text-red-800" },
  revoked: { label: "Revoked", className: "bg-red-100 text-red-800" },
  cancelled: { label: "Cancelled", className: "bg-slate-100 text-slate-700" },
};

function isAccessible(link: LearnerCourseLink): boolean {
  return link.status === "approved" && link.enrollment_state === "active";
}

function isTabLink(link: LearnerCourseLink): boolean {
  return isAccessible(link) || link.status === "pending";
}

type CourseOverview = {
  courseId: string;
  courseName: string;
  projects: LearnerProject[];
  pdfs: LearnerPdfAssignment[];
  quizzes: LearnerQuizSummary[];
};

type DeadlineItem = {
  key: string;
  kindLabel: "Assignment" | "Project" | "Quiz";
  courseName: string;
  title: string;
  stateLabel: string;
  dueAt: string | null;
  acceptanceAt: string | null;
  sortAt: string | null;
  timeZone: string | null;
  href: string;
  action: string;
};

function deadlineStateLabel(
  availability: DescribedSubmissionAvailability,
  opensAt: string | null,
  timeZone: string | null,
): string {
  if (availability.state === "upcoming") {
    return opensAt
      ? `Opens ${formatDateTimeInTimeZone(opensAt, timeZone)}`
      : "Opens soon";
  }
  if (availability.state === "cooldown") {
    return availability.reason?.replace(/\.$/, "") ?? "On cooldown";
  }
  return "Open now";
}

function deadlineSortTime(item: DeadlineItem): number {
  if (!item.sortAt) return Number.POSITIVE_INFINITY;
  const parsed = Date.parse(item.sortAt);
  return Number.isFinite(parsed) ? parsed : Number.POSITIVE_INFINITY;
}

function overviewRows(course: CourseOverview, now: number): DeadlineItem[] {
  const path = (
    kind: "code-projects" | "assignments" | "quizzes",
    id: number,
  ) => learnerItemPath(course.courseId, kind, id);
  const rows: DeadlineItem[] = [];
  for (const project of course.projects.filter((entry) => entry.published)) {
    const availability = projectSubmissionAvailability(project, now);
    if (!["open", "upcoming", "cooldown"].includes(availability.state)) continue;
    const action = projectCourseworkAction(project, now);
    if (!action) continue;
    rows.push({
      key: `${course.courseId}-project-${project.id}`,
      kindLabel: "Project",
      courseName: course.courseName,
      title: project.assignment_name,
      stateLabel: deadlineStateLabel(availability, project.open_at, project.time_zone),
      dueAt: project.due_at,
      acceptanceAt: project.late_acceptance_deadline,
      sortAt: project.late_acceptance_deadline ?? project.due_at,
      timeZone: project.time_zone,
      href: path("code-projects", project.id),
      action,
    });
  }
  for (const pdf of course.pdfs) {
    const availability = pdfSubmissionAvailability(pdf, now);
    if (!["open", "upcoming"].includes(availability.state)) continue;
    const action = pdfCourseworkAction(pdf, now);
    if (!action) continue;
    rows.push({
      key: `${course.courseId}-pdf-${pdf.id}`,
      kindLabel: "Assignment",
      courseName: course.courseName,
      title: pdf.name,
      stateLabel: deadlineStateLabel(availability, pdf.effective_open_at, pdf.time_zone),
      dueAt: pdf.effective_due_at,
      acceptanceAt: pdf.late_acceptance_deadline,
      sortAt: pdf.late_acceptance_deadline ?? pdf.effective_due_at,
      timeZone: pdf.time_zone,
      href: path("assignments", pdf.id),
      action,
    });
  }
  for (const quiz of course.quizzes) {
    const availability = quizSubmissionAvailability(quiz, now);
    // In-progress attempts can remain writable past the nominal deadline
    // through extra-time accommodations, so they stay actionable whenever
    // grade release has not locked them.
    const potentiallyActive = quiz.attempt_state === "in_progress" && !quiz.grade_released;
    if (!potentiallyActive && !["open", "upcoming"].includes(availability.state)) continue;
    const action = quizCourseworkAction(quiz, now);
    if (!action) continue;
    rows.push({
      key: `${course.courseId}-quiz-${quiz.id}`,
      kindLabel: "Quiz",
      courseName: course.courseName,
      title: quiz.title,
      stateLabel: potentiallyActive && !["open", "upcoming"].includes(availability.state)
        ? "Attempt in progress"
        : deadlineStateLabel(availability, quiz.opens_at, quiz.time_zone),
      dueAt: quiz.due_at,
      acceptanceAt: quiz.late_acceptance_deadline,
      sortAt: quiz.late_acceptance_deadline ?? quiz.due_at,
      timeZone: quiz.time_zone,
      href: path("quizzes", quiz.id),
      action,
    });
  }
  return rows;
}

/**
 * Learner landing-page overview of open and upcoming assessment windows
 * across all active course enrollments. It uses the same scoped learner list
 * APIs as each course panel; settled work, released feedback, and matched
 * exam receipt state remain in the per-course coursework list.
 */
function LearnerDeadlines({ courses }: { courses: LearnerCourseLink[] }) {
  const [overviews, setOverviews] = useState<CourseOverview[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const courseScope = JSON.stringify(
    courses.map(({ course_id, course_name }) => ({ course_id, course_name })),
  );

  useEffect(() => {
    const update = () => setNow(Date.now());
    const interval = window.setInterval(update, 60_000);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);

  useEffect(() => {
    let active = true;
    const scopedCourses = JSON.parse(courseScope) as Pick<
      LearnerCourseLink,
      "course_id" | "course_name"
    >[];
    void Promise.resolve().then(async () => {
      if (!active) return;
      setOverviews(null);
      setFailed(false);
      try {
        const rows = await Promise.all(
          scopedCourses.map(async (course) => {
            const [projects, pdfs, quizList] = await Promise.all([
              listLearnerProjects(course.course_id),
              listLearnerPdfAssignments(course.course_id),
              listLearnerQuizzes(course.course_id),
            ]);
            return {
              courseId: course.course_id,
              courseName: course.course_name,
              projects,
              pdfs,
              quizzes: quizList.quizzes,
            } satisfies CourseOverview;
          }),
        );
        if (active) setOverviews(rows);
      } catch {
        if (active) setFailed(true);
      }
    });
    return () => {
      active = false;
    };
  }, [courseScope, reloadKey]);

  if (courses.length === 0) return null;
  const items = overviews === null
    ? null
    : overviews
      .flatMap((course) => overviewRows(course, now))
      .sort(
        (a, b) =>
          deadlineSortTime(a) - deadlineSortTime(b) ||
          a.courseName.localeCompare(b.courseName) ||
          a.title.localeCompare(b.title),
      );

  return (
    <section aria-labelledby="learner-deadlines-heading" className="space-y-3">
      <div>
        <h2 id="learner-deadlines-heading" className="text-lg font-semibold">
          Deadlines and next actions
        </h2>
        <p className="text-sm text-slate-600">
          Open and upcoming quizzes, projects, and assignments across your
          active courses. Submitted work, closed items, released feedback, and
          matched exam receipt status remain in each course&apos;s coursework list.
        </p>
      </div>
      {failed ? (
        <div role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-900">
          Could not load cross-course deadlines.{" "}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setReloadKey((key) => key + 1)}
          >
            Try again
          </Button>
        </div>
      ) : items === null ? (
        <LoadingState label="Loading deadlines across your courses…" />
      ) : items.length === 0 ? (
        <p className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-700">
          No open or upcoming quizzes, projects, or assignments are currently
          listed in your active courses.
        </p>
      ) : (
        <ul className="space-y-2" aria-label="Cross-course deadlines and next actions">
          {items.map((item) => (
            <li
              key={item.key}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4"
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                    {item.kindLabel}
                  </span>
                  <h3 className="font-semibold">{item.title}</h3>
                </div>
                <p className="mt-1 text-sm text-slate-600">{item.courseName}</p>
                <p className="mt-1 text-sm text-slate-600">
                  {item.stateLabel}
                  {" · "}
                  {item.dueAt
                    ? `Due ${formatDateTimeInTimeZone(item.dueAt, item.timeZone)}`
                    : "No due date"}
                  {item.acceptanceAt && item.acceptanceAt !== item.dueAt
                    ? ` · Late accepted until ${formatDateTimeInTimeZone(item.acceptanceAt, item.timeZone)}`
                    : ""}
                </p>
              </div>
              <Link
                to={item.href}
                aria-label={`${item.action} for ${item.title} in ${item.courseName}`}
                className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 focus-visible:outline-2 focus-visible:outline-sky-600"
              >
                {item.action}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function CourseLinkCard({ link }: { link: LearnerCourseLink }) {
  const badge = STATUS_BADGE[link.status];
  return (
    <li className="flex flex-col rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-2">
        <span className="font-semibold text-slate-800">{link.course_name}</span>
        <span
          className={`rounded px-2 py-0.5 text-xs ${badge.className}`}
        >
          {badge.label}
        </span>
      </div>
      {link.student_name ? (
        <p className="mt-1 text-sm text-slate-600">{link.student_name}</p>
      ) : null}
      {link.status === "approved" && link.enrollment_state !== "active" ? (
        <p className="mt-1 text-sm text-slate-600">
          This roster link is inactive. Contact the course instructor or TA to
          restore access.
        </p>
      ) : null}
      {link.status === "rejected" ? (
        <p className="mt-1 text-sm text-slate-600">
          If you still need access, contact the course instructor for guidance
          and a current invite code.{" "}
          <InlineRouterLink to="/join">Enter an invite code</InlineRouterLink>.
        </p>
      ) : null}
      {link.status === "cancelled" ? (
        <p className="mt-1 text-sm text-slate-600">
          To request access again, use a current course invite code.{" "}
          <InlineRouterLink to="/join">Enter an invite code</InlineRouterLink>.
        </p>
      ) : null}
      {link.status === "revoked" ? (
        <p className="mt-1 text-sm text-slate-600">
          Contact the course instructor or TA for guidance and a current invite
          code if you still need access.{" "}
          <InlineRouterLink to="/join">Enter an invite code</InlineRouterLink>.
        </p>
      ) : null}
    </li>
  );
}

/**
 * Tab panel for a pending join request: explains the request is awaiting
 * course-staff approval and offers a confirmed cancel action. Cancelling is
 * terminal for the request row; the learner may rejoin later with a fresh
 * invite code.
 */
function PendingCoursePanel({
  link,
  onCancelled,
}: {
  link: LearnerCourseLink;
  onCancelled: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Confirmation keyboard contract: focus moves into the confirmation when
  // it opens and back to the trigger on cancel; Escape cancels. The panel
  // unmounts entirely after a successful cancel, so focus is first moved
  // to the stable courses heading outside the panel.
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const confirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreFocusRef = useRef(false);
  useEffect(() => {
    if (confirming) {
      confirmRef.current?.focus();
    } else if (restoreFocusRef.current) {
      restoreFocusRef.current = false;
      triggerRef.current?.focus();
    }
  }, [confirming]);

  async function handleCancel() {
    setBusy(true);
    setError(null);
    try {
      await cancelLearnerJoinRequest(link.id);
      (document.getElementById("learner-courses-heading") as HTMLElement | null)?.focus();
      onCancelled();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Could not cancel the request.",
      );
      // Keep the confirm open on failure so focus stays on the Confirm
      // cancellation control and the student can retry or back out.
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-6">
      <h3 className="text-lg font-semibold text-slate-800">
        Join request pending
      </h3>
      <p className="mt-2 text-sm text-slate-600">
        Your request to join {link.course_name} is awaiting course-staff
        approval. You&apos;ll get access once an instructor or TA approves it and
        links it to your roster record.
      </p>
      {error ? (
        <InlineError className="mt-3">{error}</InlineError>
      ) : null}
      <div className="mt-4">
        {confirming ? (
          <div className="space-y-3 rounded-md border border-amber-200 bg-amber-50 p-4">
            <p className="text-sm text-slate-700">
              Cancel this join request? The course will be removed from your
              tabs, and you&apos;ll need a new invite code to request access
              again.
            </p>
            <div
              className="flex gap-2"
              onKeyDown={(event) => {
                if (event.key === "Escape" && !busy) {
                  restoreFocusRef.current = true;
                  setConfirming(false);
                }
              }}
            >
              {/* Reversible — a fresh invite code rejoins — so the confirm
                  step is neutral rather than destructive-red. */}
              <Button
                ref={confirmRef}
                variant="secondary"
                size="md"
                type="button"
                disabled={busy}
                onClick={() => void handleCancel()}
              >
                {busy ? "Cancelling…" : "Yes, cancel request"}
              </Button>
              <Button
                variant="secondary"
                size="md"
                type="button"
                disabled={busy}
                onClick={() => {
                  restoreFocusRef.current = true;
                  setConfirming(false);
                }}
              >
                Keep request
              </Button>
            </div>
          </div>
        ) : (
          <Button
            ref={triggerRef}
            variant="secondary"
            size="md"
            type="button"
            aria-expanded={confirming}
            onClick={() => setConfirming(true)}
          >
            Cancel request
          </Button>
        )}
      </div>
    </div>
  );
}

/**
 * Homepage course list for signed-in learners (ADR 0038). Students hold no
 * LMS-linked courses — their access comes from course join requests. Courses
 * with an approved, active roster link become tabs whose panels show that
 * course's coursework; pending requests also appear as tabs whose panel
 * explains the pending state and offers cancellation. The selected course
 * is kept in the `course` query param so detail-page links can reopen the
 * right tab. Rejected, revoked, cancelled, and inactive-roster links
 * remain visible as status cards below the tabs. A course can accumulate
 * several request rows (rejected → re-joined → approved); only the
 * latest request per course is shown — superseded rows are history, not
 * a second link.
 */
export function LearnerCourses() {
  const [registration, setRegistration] =
    useState<LearnerRegistration | null>(null);
  const [checked, setChecked] = useState(false);
  const [failed, setFailed] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const tabIdBase = useId();
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const load = useCallback(async () => {
    setChecked(false);
    setFailed(false);
    try {
      setRegistration(await getLearnerRegistration());
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        // Not a registered learner (staff, unrelated account) — stay hidden
        // rather than fabricate course state.
        setRegistration(null);
      } else {
        setFailed(true);
      }
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Silent refresh after a mutation: keeps the current UI mounted instead
  // of flashing the full loading state; failures keep the stale list.
  const reload = useCallback(async () => {
    try {
      setRegistration(await getLearnerRegistration());
    } catch {
      // Stale data remains; the next full load reconciles.
    }
  }, []);

  if (!checked) {
    return <LoadingState label="Loading your courses…" />;
  }
  if (failed) {
    return (
      <ErrorState
        title="Could not load your courses"
        onRetry={() => void load()}
      />
    );
  }
  if (!registration) {
    return null;
  }

  // The API returns every join request row in chronological order. When
  // a course has been re-requested after a rejection/cancellation, only
  // the newest row represents its current state; older rows would render
  // as a confusing duplicate card (or tab) for the same course.
  const linksByCourse = new Map<string, LearnerCourseLink>();
  for (const link of registration.course_links) {
    linksByCourse.delete(link.course_id);
    linksByCourse.set(link.course_id, link);
  }
  const links = [...linksByCourse.values()];
  const tabLinks = links.filter(isTabLink);
  const otherLinks = links.filter((link) => !isTabLink(link));
  const requestedCourseId = searchParams.get("course");
  const selectedLink =
    tabLinks.find((link) => link.course_id === requestedCourseId) ??
    tabLinks[0];
  const selectedIndex = selectedLink
    ? tabLinks.findIndex((link) => link.id === selectedLink.id)
    : -1;
  const panelId = `${tabIdBase}-panel`;

  function selectCourse(index: number) {
    const link = tabLinks[index];
    if (!link) return;
    const next = new URLSearchParams(searchParams);
    next.set("course", link.course_id);
    setSearchParams(next, { replace: true });
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % tabLinks.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + tabLinks.length) % tabLinks.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = tabLinks.length - 1;
    }
    if (nextIndex === null) return;
    event.preventDefault();
    selectCourse(nextIndex);
    tabRefs.current[nextIndex]?.focus();
  }

  function handleCancelled(link: LearnerCourseLink) {
    // The cancelled request leaves the tabs; drop the stale course param
    // when it pointed at this course so selection falls back cleanly.
    if (searchParams.get("course") === link.course_id) {
      const next = new URLSearchParams(searchParams);
      next.delete("course");
      setSearchParams(next, { replace: true });
    }
    void reload();
  }

  return (
    <section aria-labelledby="learner-courses-heading" className="space-y-6">
      <div className="flex items-center gap-2">
        <h2 id="learner-courses-heading" tabIndex={-1} className="text-xl font-bold outline-none">
          Your courses
        </h2>
        <HelpLink slug="courses-and-roles" />
      </div>
      <p className="text-sm text-slate-600">
        Joining another course?{" "}
        <InlineRouterLink to="/join">Enter its invite code</InlineRouterLink>
        .
      </p>
      {links.length === 0 ? (
        <EmptyState
          title="No courses yet"
          description="Enter your course's invite code above to request access."
        />
      ) : (
        <>
          {tabLinks.length > 0 ? (
            <div className="space-y-4">
              <LearnerDeadlines courses={tabLinks.filter(isAccessible)} />
              <div
                role="tablist"
                aria-label="Your courses"
                className="flex flex-wrap gap-x-4 gap-y-1 border-b border-slate-200"
              >
                {tabLinks.map((link, index) => {
                  const selected = index === selectedIndex;
                  return (
                    <button
                      key={link.id}
                      ref={(element) => {
                        tabRefs.current[index] = element;
                      }}
                      id={`${tabIdBase}-tab-${index}`}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-controls={panelId}
                      tabIndex={selected ? 0 : -1}
                      onClick={() => selectCourse(index)}
                      onKeyDown={(event) => handleTabKeyDown(event, index)}
                      className={`-mb-px border-b-2 px-1 pb-2 text-sm font-medium ${
                        selected
                          ? "border-sky-600 text-sky-700"
                          : "border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900"
                      }`}
                    >
                      {link.course_name}
                    </button>
                  );
                })}
              </div>
              <div
                id={panelId}
                role="tabpanel"
                aria-labelledby={`${tabIdBase}-tab-${selectedIndex}`}
                tabIndex={0}
              >
                {selectedLink ? (
                  selectedLink.status === "pending" ? (
                    <PendingCoursePanel
                      key={selectedLink.id}
                      link={selectedLink}
                      onCancelled={() => handleCancelled(selectedLink)}
                    />
                  ) : (
                    <LearnerCoursework
                      key={selectedLink.course_id}
                      courseId={selectedLink.course_id}
                    />
                  )
                ) : null}
              </div>
            </div>
          ) : null}
          {otherLinks.length > 0 ? (
            <section
              aria-labelledby="learner-course-links-heading"
              className="space-y-3"
            >
              <h3
                id="learner-course-links-heading"
                className="text-base font-semibold"
              >
                {tabLinks.length > 0
                  ? "Other course links"
                  : "Course links"}
              </h3>
              <ul
                className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
                aria-label="Your course list"
              >
                {otherLinks.map((link) => (
                  <CourseLinkCard key={link.id} link={link} />
                ))}
              </ul>
            </section>
          ) : null}
        </>
      )}
    </section>
  );
}
