import { Link, useParams } from "react-router";

import { HelpLink } from "./HelpLink";

export type CourseTab =
  | "overview"
  | "exams"
  | "assignments"
  | "quizzes"
  | "code-projects"
  | "extensions"
  | "roster"
  | "settings";

const TABS: { key: CourseTab; label: string; path: (courseId: string) => string }[] = [
  { key: "overview", label: "Overview", path: (id) => `/courses/${id}` },
  { key: "exams", label: "Exams", path: (id) => `/courses/${id}/exams` },
  {
    key: "assignments",
    label: "Assignments",
    path: (id) => `/courses/${id}/pdf-assignments`,
  },
  {
    key: "quizzes",
    label: "Quizzes",
    path: (id) => `/courses/${id}/quizzes`,
  },
  {
    key: "code-projects",
    label: "Code projects",
    path: (id) => `/courses/${id}/code-projects`,
  },
  { key: "extensions", label: "Extensions", path: (id) => `/courses/${id}/extensions` },
  { key: "roster", label: "Roster", path: (id) => `/courses/${id}/roster` },
  { key: "settings", label: "Settings", path: (id) => `/courses/${id}/settings` },
];

export function CourseTabs({
  courseName,
  active,
  helpSlug,
}: {
  courseName: string;
  active: CourseTab;
  helpSlug?: string;
}) {
  const { courseId } = useParams<{ courseId: string }>();
  if (!courseId) return null;

  return (
    <div>
      <div className="flex items-center gap-2">
        <h1 className="text-2xl font-bold">{courseName || "Course"}</h1>
        {helpSlug ? <HelpLink slug={helpSlug} /> : null}
      </div>
      <nav aria-label="Course sections" className="mt-4 border-b border-slate-200">
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {TABS.map((tab) => {
            const selected = active === tab.key;
            return (
              <Link
                key={tab.key}
                to={tab.path(courseId)}
                aria-current={selected ? "page" : undefined}
                className={`-mb-px border-b-2 px-1 pb-2 text-sm font-medium ${
                  selected
                    ? "border-sky-600 text-sky-700"
                    : "border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900"
                }`}
              >
                {tab.label}
              </Link>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
