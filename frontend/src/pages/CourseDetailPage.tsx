import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  getCourse,
  listAllAssignments,
  type Assignment,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { DuplicateExamDialog } from "../components/DuplicateExamDialog";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

function isExamMapped(assignment: Assignment): boolean {
  return (
    assignment.has_template ||
    assignment.has_batches ||
    assignment.has_confirmed_matches ||
    assignment.has_outline ||
    assignment.has_grades
  );
}

export function CourseDetailPage() {
  usePageTitle("Course exams");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [courseName, setCourseName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [showNewExam, setShowNewExam] = useState(false);
  const [showDuplicate, setShowDuplicate] = useState(false);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, a] = await Promise.all([
        getCourse(courseId),
        listAllAssignments(courseId),
      ]);
      setAssignments(a);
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

  // PDF assignments (M7) can carry an outline but are never exams.
  const examAssignments = assignments.filter(
    (a) => isExamMapped(a) && !a.has_pdf_assignment,
  );

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="exams" helpSlug="exam-grading-workflow" />

      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-slate-600">
          Exams linked to existing Canvas assignments. Instructors can configure
          templates, match scans, grade, review, and export.
        </p>
        {isInstructor ? (
          <span className="flex gap-2">
            <button
              type="button"
              onClick={() => setShowDuplicate(true)}
              className="rounded border border-sky-700 px-4 py-2 text-sm font-medium text-sky-700 hover:bg-sky-50"
            >
              Duplicate
            </button>
            {!showNewExam ? (
              <button
                type="button"
                onClick={() => setShowNewExam(true)}
                className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
              >
                New exam
              </button>
            ) : null}
          </span>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {showDuplicate && courseId ? (
        <DuplicateExamDialog
          currentCourseId={courseId}
          onCancel={() => setShowDuplicate(false)}
          onDuplicated={(result, targetCourseId) => {
            void navigate(
              result.template_copied
                ? `/courses/${targetCourseId}/assignments/${result.assignment_id}/exam-template`
                : `/courses/${targetCourseId}/assignments/${result.assignment_id}/outline`,
            );
          }}
        />
      ) : null}

      {showNewExam ? (
        <NewExamForm
          assignments={assignments}
          onCancel={() => setShowNewExam(false)}
          onContinue={(assignmentId) => {
            if (courseId) {
              void navigate(
                `/courses/${courseId}/assignments/${assignmentId}/exam-template`,
              );
            }
          }}
        />
      ) : null}

      {examAssignments.length === 0 ? (
        <EmptyState
          title={assignments.length === 0 ? "No assignments yet" : "No exams yet"}
          description={
            assignments.length === 0
              ? "Assignments appear here after a sync imports them from the LMS."
              : isInstructor
                ? "Use New exam to map a Canvas assignment to CornMark exam grading."
                : "An instructor can map a Canvas assignment to CornMark exam grading."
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
              {examAssignments.map((a) => (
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

function NewExamForm({
  assignments,
  onCancel,
  onContinue,
}: {
  assignments: Assignment[];
  onCancel: () => void;
  onContinue: (assignmentId: string) => void;
}) {
  const [assignmentId, setAssignmentId] = useState("");
  const assignmentSelectRef = useRef<HTMLSelectElement>(null);
  const eligibleAssignments = assignments.filter(
    (a) => !isExamMapped(a) && !a.has_code_project && !a.has_pdf_assignment,
  );

  useEffect(() => {
    assignmentSelectRef.current?.focus();
  }, []);

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (assignmentId) onContinue(assignmentId);
      }}
      className="max-w-xl space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="New exam"
    >
      <div>
        <h2 className="text-lg font-semibold">New exam</h2>
        <p className="mt-1 text-sm text-slate-600">
          Choose the existing Canvas assignment to map, then upload its blank
          exam template.
        </p>
      </div>
      <div>
        <label htmlFor="new-exam-assignment" className="block text-sm font-medium">
          Canvas assignment
        </label>
        <select
          id="new-exam-assignment"
          ref={assignmentSelectRef}
          required
          aria-describedby="new-exam-assignment-hint"
          value={assignmentId}
          onChange={(event) => setAssignmentId(event.target.value)}
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        >
          <option value="">Select an assignment…</option>
          {eligibleAssignments.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name} ({a.points_possible} pts)
            </option>
          ))}
        </select>
        <p id="new-exam-assignment-hint" className="mt-1 text-xs text-slate-500">
          Only Canvas assignments that are not already exams, code projects, or
          PDF assignments are listed. Exams link to an existing LMS assignment;
          CornMark never creates assignments.
        </p>
        {eligibleAssignments.length === 0 ? (
          <p className="mt-1 text-xs text-amber-700">
            No unmapped Canvas assignments are available.
          </p>
        ) : null}
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={!assignmentId}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          Continue to template
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Cancel
        </button>
      </div>
    </form>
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
