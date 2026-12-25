import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";

import { getLearnerRegistration } from "../api/client";
import { learnerCourseworkPath } from "../lib/coursePaths";

// Learner course pages live under /learner/courses/:courseId/… and have no
// course tab bar, so this chip in the app header is the always-visible way
// back to the course coursework. Staff pages are covered by CourseNav's
// Overview tab and no longer need it.
const COURSE_PATH = /^\/learner\/courses\/([^/]+)(?:\/|$)/;

function courseContext(pathname: string) {
  const match = COURSE_PATH.exec(pathname);
  if (!match) return null;
  const courseId = match[1];
  return {
    learner: true,
    courseId,
    // Learners have no staff-style overview page; their course landing is
    // the selected tab on the homepage coursework list.
    target: learnerCourseworkPath(courseId),
  };
}

export function CourseContextChip() {
  const { pathname } = useLocation();
  const context = courseContext(pathname);
  const [resolved, setResolved] = useState<{
    key: string;
    name: string | null;
  } | null>(null);

  const learner = context?.learner;
  const courseId = context?.courseId;
  const key =
    learner === undefined || !courseId
      ? null
      : `${learner ? "learner" : "staff"}:${courseId}`;

  useEffect(() => {
    if (learner === undefined || !courseId || !key) return;
    let cancelled = false;
    const load = getLearnerRegistration()
      .then((registration) =>
        registration.course_links.find(
          (link) => link.course_id === courseId,
        )?.course_name ?? null,
      )
      .catch(() => null);
    void load.then((name) => {
      if (!cancelled) setResolved({ key, name });
    });
    return () => {
      cancelled = true;
    };
  }, [learner, courseId, key]);

  if (!context || pathname === context.target) return null;

  // Ignore a name resolved for a different course while this one loads.
  const name = resolved?.key === key ? resolved.name : null;

  // The action is visible text — not tooltip-only — because this chip is
  // the always-present way back from learner detail pages. The course name
  // wraps rather than truncating so the full destination is always readable;
  // the chip widens on larger viewports where header space allows.
  const destination = name ?? (context.learner ? "coursework" : "course overview");
  return (
    <Link
      to={context.target}
      aria-label={`Back to ${destination}`}
      title={`Back to ${destination}`}
      className="inline-flex max-w-56 items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-sm font-medium text-slate-700 hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900 sm:max-w-72 lg:max-w-96"
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="h-3 w-3 shrink-0"
      >
        <path d="M15 18l-6-6 6-6" />
      </svg>
      {/* The trailing nbsp is load-bearing, not cosmetic: JSX strips
          trailing whitespace, and without a real space character the
          visible text concatenates as "Back toX", failing WCAG 2.5.3
          label-in-name against the aria-label. */}
      <span className="shrink-0">Back to&nbsp;</span>
      <span>{destination}</span>
    </Link>
  );
}
