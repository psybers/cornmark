import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";

import { getCourse, getLearnerRegistration } from "../api/client";
import { learnerCourseworkPath } from "../lib/coursePaths";

// Staff course pages live under /courses/:courseId/… and learner pages under
// /learner/courses/:courseId/…. Deep workflow pages only offer a link to the
// prior step, so this chip in the app header is the always-visible way back
// to the course itself.
const COURSE_PATH = /^\/(?:(learner)\/)?courses\/([^/]+)(?:\/|$)/;

function courseContext(pathname: string) {
  const match = COURSE_PATH.exec(pathname);
  if (!match) return null;
  const learner = match[1] === "learner";
  const courseId = match[2];
  return {
    learner,
    courseId,
    // Learners have no staff-style overview page; their course landing is
    // the selected tab on the homepage coursework list.
    target: learner ? learnerCourseworkPath(courseId) : `/courses/${courseId}`,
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
    const load = learner
      ? getLearnerRegistration()
          .then((registration) =>
            registration.course_links.find(
              (link) => link.course_id === courseId,
            )?.course_name ?? null,
          )
          .catch(() => null)
      : getCourse(courseId)
          .then((course) => course.name ?? null)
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

  return (
    <Link
      to={context.target}
      title={context.learner ? "Back to coursework" : "Back to course overview"}
      className="inline-flex max-w-56 items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-sm font-medium text-slate-700 hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900"
    >
      <span aria-hidden="true">‹</span>
      <span className="truncate">{name ?? "Course"}</span>
    </Link>
  );
}
