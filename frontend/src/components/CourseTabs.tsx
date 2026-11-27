import { Link, useParams } from "react-router";

export type CourseTab = "assignments" | "code-projects" | "roster";

const TABS: { key: CourseTab; label: string; path: (courseId: string) => string }[] = [
  { key: "assignments", label: "Assignments", path: (id) => `/courses/${id}` },
  {
    key: "code-projects",
    label: "Code projects",
    path: (id) => `/courses/${id}/code-projects`,
  },
  { key: "roster", label: "Roster", path: (id) => `/courses/${id}/roster` },
];

export function CourseTabs({ courseName, active }: { courseName: string; active: CourseTab }) {
  const { courseId } = useParams<{ courseId: string }>();
  if (!courseId) return null;

  return (
    <div>
      <Link to="/" className="text-sm text-sky-700 hover:underline">
        ← Courses
      </Link>
      <h1 className="mt-2 text-2xl font-bold">{courseName || "Course"}</h1>
      <nav aria-label="Course sections" className="mt-4 border-b border-slate-200">
        <div className="flex gap-4">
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
