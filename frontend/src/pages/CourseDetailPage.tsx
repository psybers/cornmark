import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import {
  getCourse,
  listAssignments,
  type Assignment,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

export function CourseDetailPage() {
  usePageTitle("Course exams");
  const { courseId } = useParams<{ courseId: string }>();
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [courseName, setCourseName] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, a] = await Promise.all([
        getCourse(courseId),
        listAssignments(courseId),
      ]);
      setAssignments(a.results);
      setIsInstructor(course.role === "instructor");
      setCourseName(course.name);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load course.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !assignments) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!assignments) {
    return <LoadingState label="Loading assignments…" />;
  }

  const visibleAssignments = assignments.filter((a) => !a.has_code_project);

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="exams" helpSlug="exam-grading-workflow" />

      {visibleAssignments.length === 0 ? (
        <EmptyState
          title={assignments.length === 0 ? "No assignments yet" : "No unmapped assignments"}
          description={
            assignments.length === 0
              ? "Assignments appear here after a sync imports them from the LMS."
              : "Assignments linked to code projects are managed under Code projects."
          }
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
                  Status
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Exam
                </th>
              </tr>
            </thead>
            <tbody>
              {visibleAssignments.map((a) => (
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
                    <span className="flex gap-3">
                      <PhaseLink
                        to={`/courses/${courseId}/assignments/${a.id}/outline`}
                      >
                        Outline
                      </PhaseLink>
                      {isInstructor ? (
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${a.id}/exam-template`}
                        >
                          Template
                        </PhaseLink>
                      ) : null}
                      {isInstructor ? (
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${a.id}/scan-batches`}
                          enabled={a.has_template}
                          hint="Upload an exam template first"
                        >
                          Batches
                        </PhaseLink>
                      ) : null}
                      {isInstructor ? (
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${a.id}/verify-matches`}
                          enabled={a.has_batches}
                          hint="Upload and split a scan batch first"
                        >
                          Matches
                        </PhaseLink>
                      ) : null}
                      <PhaseLink
                        to={`/courses/${courseId}/assignments/${a.id}/grading-matrix`}
                        enabled={a.has_confirmed_matches}
                        hint="Confirm at least one packet match first"
                      >
                        Grading
                      </PhaseLink>
                      <PhaseLink
                        to={`/courses/${courseId}/assignments/${a.id}/review`}
                        enabled={a.has_grades}
                        hint="Save at least one grade first"
                      >
                        Review
                      </PhaseLink>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function PhaseLink({
  to,
  enabled = true,
  hint,
  children,
}: {
  to: string;
  enabled?: boolean;
  hint?: string;
  children: ReactNode;
}) {
  if (!enabled) {
    return (
      <span
        className="cursor-not-allowed text-slate-400"
        title={hint}
        aria-disabled="true"
      >
        {children}
      </span>
    );
  }
  return (
    <Link to={to} className="text-sky-700 hover:underline">
      {children}
    </Link>
  );
}
