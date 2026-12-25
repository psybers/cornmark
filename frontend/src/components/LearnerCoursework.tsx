import { Fragment, useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router";

import {
  ApiError,
  listLearnerExams,
  listLearnerPdfAssignments,
  listLearnerProjects,
  listLearnerQuizzes,
  type LearnerExam,
  type LearnerPdfAssignment,
  type LearnerProject,
  type LearnerQuizSummary,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "./states";
import {
  pdfSubmissionAvailability,
  projectSubmissionAvailability,
  quizSubmissionAvailability,
  submissionAvailabilityLabel,
  type DescribedSubmissionAvailability,
} from "../lib/submissionAvailability";
import { learnerItemPath } from "../lib/observer";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { formatAttempts, formatPoints } from "../lib/points";
import {
  pdfCourseworkAction,
  projectCourseworkAction,
  quizCourseworkAction,
} from "../lib/learnerCourseworkActions";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : fallback;
}

type CourseworkItem = {
  key: string;
  kind: "project" | "exam" | "pdf" | "quiz";
  title: string;
  dueAt: string | null;
  opensAt: string | null;
  timeZone: string | null;
  released: boolean;
  project?: LearnerProject;
  exam?: LearnerExam;
  pdf?: LearnerPdfAssignment;
  quiz?: LearnerQuizSummary;
};

const KIND_BADGES: Record<CourseworkItem["kind"], { label: string; className: string }> = {
  exam: { label: "Exam", className: "bg-violet-100 text-violet-800" },
  pdf: { label: "Assignment", className: "bg-sky-100 text-sky-800" },
  quiz: { label: "Quiz", className: "bg-amber-100 text-amber-800" },
  project: { label: "Project", className: "bg-emerald-100 text-emerald-800" },
};

function byDueAsc(a: CourseworkItem, b: CourseworkItem): number {
  if (!a.dueAt && !b.dueAt) return a.title.localeCompare(b.title);
  if (!a.dueAt) return 1;
  if (!b.dueAt) return -1;
  return (
    Date.parse(a.dueAt) - Date.parse(b.dueAt) || a.title.localeCompare(b.title)
  );
}

function byDueDesc(a: CourseworkItem, b: CourseworkItem): number {
  if (!a.dueAt && !b.dueAt) return a.title.localeCompare(b.title);
  if (!a.dueAt) return 1;
  if (!b.dueAt) return -1;
  return (
    Date.parse(b.dueAt) - Date.parse(a.dueAt) || a.title.localeCompare(b.title)
  );
}

function openLabel(opensAt: string, timeZone: string | null, now: number) {
  return Date.parse(opensAt) > now
    ? `Opens ${formatDateTimeInTimeZone(opensAt, timeZone)}`
    : `Opened ${formatDateTimeInTimeZone(opensAt, timeZone)}`;
}

function availabilityFor(
  item: CourseworkItem,
  now: number,
): DescribedSubmissionAvailability | null {
  if (item.kind === "pdf" && item.pdf) {
    return pdfSubmissionAvailability(item.pdf, now);
  }
  if (item.kind === "project" && item.project) {
    return projectSubmissionAvailability(item.project, now);
  }
  if (item.kind === "quiz" && item.quiz) {
    return quizSubmissionAvailability(item.quiz, now);
  }
  return null;
}

function itemDetails(item: CourseworkItem, now: number): ReactNode[] {
  const parts: ReactNode[] = [];
  // Exams have no learner-meaningful due date (grading is staff-paced),
  // so neither the list nor the exam detail page shows one.
  if (item.dueAt && item.kind !== "exam") {
    parts.push(`Due ${formatDateTimeInTimeZone(item.dueAt, item.timeZone)}`);
  } else if (item.kind !== "exam") {
    parts.push("No due date");
  }
  const availability = availabilityFor(item, now);
  const availabilityLabel = availability
    ? submissionAvailabilityLabel(availability)
    : null;
  if (availabilityLabel && availability?.state !== "released") {
    parts.push(availabilityLabel);
  }
  if (item.project) {
    const p = item.project;
    if (p.open_at) {
      parts.unshift(openLabel(p.open_at, item.timeZone, now));
    }
    const availability = projectSubmissionAvailability(p, now);
    if (availability.state !== "closed" && availability.state !== "released") {
      parts.push(
        p.attempt_limit === null
          ? "Unlimited attempts"
          : p.attempts_remaining === 0
            ? `All ${formatAttempts(p.attempt_limit)} used`
            : `${p.attempts_remaining} of ${formatAttempts(p.attempt_limit)} remaining`,
      );
    }
  }
  if (item.exam) {
    parts.push(`${formatPoints(item.exam.points_possible)}`);
  }
  if (item.pdf) {
    const p = item.pdf;
    parts.push(`${formatPoints(p.points_possible)}`);
    if (p.effective_open_at) {
      parts.unshift(
        openLabel(p.effective_open_at, item.timeZone, now),
      );
    }
    const attemptCount =
      p.submission !== null
        ? ((p.submission as { attempt_count?: number }).attempt_count ?? 0)
        : null;
    parts.push(
      attemptCount === null
        ? "No submission yet"
        : `${formatAttempts(attemptCount)} submitted`,
    );
  }
  if (item.quiz) {
    const q = item.quiz;
    parts.push(`${formatPoints(q.points_possible)}`);
    if (q.opens_at) {
      parts.unshift(openLabel(q.opens_at, item.timeZone, now));
    }
    parts.push(
      q.attempt_state === "submitted" ? (
        "Submitted"
      ) : q.attempt_state === "in_progress" ? (
        <span className="font-semibold text-emerald-700">In progress</span>
      ) : (
        "Not started"
      ),
    );
  }
  return parts;
}

function CourseworkCard({
  item,
  courseId,
  now,
}: {
  item: CourseworkItem;
  courseId: string;
  now: number;
}) {
  const notYetOpen = item.opensAt !== null && Date.parse(item.opensAt) > now;
  const actionClass =
    "rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 focus-visible:outline-2 focus-visible:outline-sky-600";
  let action: ReactNode = null;
  let actionLabel: string | null = null;
  let actionPath: string | null = null;
  if (item.kind === "project" && item.project) {
    actionLabel = projectCourseworkAction(item.project, now);
    actionPath = learnerItemPath(courseId, "code-projects", item.project.id);
  } else if (item.kind === "pdf" && item.pdf) {
    actionLabel = pdfCourseworkAction(item.pdf, now);
    actionPath = learnerItemPath(courseId, "assignments", item.pdf.id);
  } else if (item.kind === "quiz" && item.quiz) {
    actionLabel = quizCourseworkAction(item.quiz, now);
    actionPath = learnerItemPath(courseId, "quizzes", item.quiz.id);
  } else if (item.exam && item.exam.grade_released) {
    actionLabel = "View grade";
    actionPath = learnerItemPath(courseId, "exams", item.exam.id);
  }
  if (actionLabel && actionPath) {
    action = (
      <Link
        to={actionPath}
        aria-label={`${actionLabel} for ${item.title}`}
        className={actionClass}
      >
        {actionLabel}
      </Link>
    );
  }
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-lg font-semibold">{item.title}</h3>
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium ${KIND_BADGES[item.kind].className}`}
            >
              {KIND_BADGES[item.kind].label}
            </span>
          </div>
          <p className="text-sm text-slate-600">
            {itemDetails(item, now).map((part, i) => (
              <Fragment key={i}>
                {i > 0 ? " · " : null}
                {part}
              </Fragment>
            ))}
          </p>
          {notYetOpen ? (
            <p className="mt-2 max-w-3xl text-sm text-slate-700">
              Open the details to review instructions and constraints now.
              Submission controls stay unavailable until the opening time.
            </p>
          ) : null}
          {item.kind === "exam" && item.exam && !item.exam.grade_released ? (
            <p className="mt-2 max-w-3xl text-sm text-slate-700">
              <span className="font-medium">Submitted — awaiting grade release.</span>{" "}
              Your matched exam has been received. Exam content and grading
              details will appear here after course staff release grades.
            </p>
          ) : null}
        </div>
        {action}
      </div>
    </li>
  );
}

function CourseworkSection({
  title,
  description,
  items,
  courseId,
  now,
}: {
  title: string;
  description: string;
  items: CourseworkItem[];
  courseId: string;
  now: number;
}) {
  if (items.length === 0) return null;
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-lg font-semibold">{title}</h2>
        <p className="text-sm text-slate-600">{description}</p>
      </div>
      <ul className="space-y-3">
        {items.map((item) => (
          <CourseworkCard
            key={item.key}
            item={item}
            courseId={courseId}
            now={now}
          />
        ))}
      </ul>
    </section>
  );
}

export function LearnerCoursework({ courseId }: { courseId: string }) {
  const [items, setItems] = useState<CourseworkItem[] | null>(null);
  const [now, setNow] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [projects, exams, pdfs, quizzes] = await Promise.all([
        listLearnerProjects(courseId),
        listLearnerExams(courseId),
        listLearnerPdfAssignments(courseId),
        listLearnerQuizzes(courseId),
      ]);
      const items: CourseworkItem[] = [
        ...pdfs.map(
          (p): CourseworkItem => ({
            key: `pdf-${p.id}`,
            kind: "pdf",
            title: p.name,
            dueAt: p.effective_due_at,
            opensAt: p.effective_open_at,
            timeZone: p.time_zone ?? null,
            released: p.grade_released === true,
            pdf: p,
          }),
        ),
        ...projects
          .filter((p) => p.published)
          .map(
            (p): CourseworkItem => ({
              key: `project-${p.id}`,
              kind: "project",
              title: p.assignment_name,
              dueAt: p.due_at,
              opensAt: p.open_at,
              timeZone: p.time_zone,
              released: p.grade_released === true,
              project: p,
            }),
          ),
        ...exams.map(
          (e): CourseworkItem => ({
            key: `exam-${e.id}`,
            kind: "exam",
            title: e.name,
            dueAt: e.due_at,
            opensAt: null,
            timeZone: e.time_zone,
            released: e.grade_released,
            exam: e,
          }),
        ),
        ...quizzes.quizzes.map(
          (q): CourseworkItem => ({
            key: `quiz-${q.id}`,
            kind: "quiz",
            title: q.title,
            dueAt: q.due_at,
            opensAt: q.opens_at,
            timeZone: q.time_zone,
            released: q.grade_released === true,
            quiz: q,
          }),
        ),
      ];
      setItems(items);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load coursework."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Refresh the "now" used for open/past-due grouping so items move
  // sections when an open or due boundary passes while the page stays open.
  useEffect(() => {
    const update = () => setNow(Date.now());
    update();
    const interval = window.setInterval(update, 60_000);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);

  if (error && !items) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!items || now === null) {
    return <LoadingState label="Loading coursework…" />;
  }
  const notYetOpen = (item: CourseworkItem) =>
    item.opensAt !== null && Date.parse(item.opensAt) > now;
  // Exams are only returned once matched to the learner. They have no
  // learner-meaningful due date, so they never sit in the open/upcoming
  // sections — they group by grade-release state like settled projects.
  // A submitted quiz is final (answers are frozen), so it counts as
  // settled even before its due time. Course-wide grade release closes
  // learner submission intake even before the due time. The shared
  // availability model keeps late-accepted work open until its acceptance
  // deadline while moving closed, excluded, unavailable, and exhausted
  // submissions out of the "can work on it" sections.
  const isSettled = (item: CourseworkItem) => {
    if (
      item.kind === "exam" ||
      item.released ||
      (item.kind === "quiz" && item.quiz?.attempt_state === "submitted")
    ) {
      return true;
    }
    const availability = availabilityFor(item, now);
    return availability !== null &&
      !["open", "upcoming", "cooldown"].includes(availability.state);
  };
  const openNow = items
    .filter((i) => !isSettled(i) && !notYetOpen(i))
    .sort(byDueAsc);
  const upcoming = items
    .filter((i) => !isSettled(i) && notYetOpen(i))
    .sort(byDueAsc);
  const pending = items.filter((i) => isSettled(i) && !i.released).sort(byDueDesc);
  const graded = items.filter((i) => isSettled(i) && i.released).sort(byDueDesc);

  return (
    <div className="space-y-8">
      {items.length === 0 ? (
        <EmptyState
          title="No coursework yet"
          description="Quizzes, code projects, assignments, and matched exams for your course will appear here."
        />
      ) : (
        <>
          <CourseworkSection
            title="Currently open"
            description="Quizzes, projects, and assignments you can work on now."
            items={openNow}
            courseId={courseId}
            now={now}
          />
          <CourseworkSection
            title="Upcoming"
            description="Quizzes, projects, and assignments that are published but not yet open. Their detail pages are read-only until the opening time."
            items={upcoming}
            courseId={courseId}
            now={now}
          />
          <CourseworkSection
            title="Grades pending"
            description="Exams, quizzes, assignments, and past-due projects whose grade has not been released yet."
            items={pending}
            courseId={courseId}
            now={now}
          />
          <CourseworkSection
            title="Grades released"
            description="Exams, quizzes, assignments, and projects closed by course-wide grade release."
            items={graded}
            courseId={courseId}
            now={now}
          />
        </>
      )}
    </div>
  );
}
