import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  createLocalAssignment,
  getCourse,
  listAllAssignments,
  type Assignment,
} from "../api/client";
import {
  isNewLocalAssignment,
  localAssignmentFieldErrors,
  localAssignmentPayload,
  LocalAssignmentFields,
  NEW_LOCAL_ASSIGNMENT,
} from "../components/LocalAssignmentFields";
import {
  FieldErrorSummary,
  FormError,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { DuplicateExamDialog } from "../components/DuplicateExamDialog";
import { PageHeader, PageState } from "../components/PageHeader";
import { PhaseLink } from "../components/PhaseLink";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { usePageTitle } from "../lib/usePageTitle";
import { formatPoints } from "../lib/points";

function isExamMapped(assignment: Assignment): boolean {
  return (
    assignment.has_template ||
    assignment.has_batches ||
    assignment.has_confirmed_matches ||
    assignment.has_outline ||
    assignment.has_grades
  );
}

function currentExamPath(
  courseId: string,
  assignment: Assignment,
  isInstructor: boolean,
): string {
  const base = `/courses/${courseId}/assignments/${assignment.id}`;
  if (assignment.has_grades) return `${base}/review`;
  if (assignment.has_confirmed_matches) return `${base}/grading-matrix`;
  if (isInstructor && assignment.has_batches) return `${base}/verify-matches`;
  if (isInstructor && assignment.has_template) return `${base}/scan-batches`;
  if (isInstructor) return `${base}/exam-template`;
  return `${base}/outline`;
}

export function CourseDetailPage() {
  usePageTitle("Course exams");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [canCreateLocal, setCanCreateLocal] = useState(false);
  const [hasLms, setHasLms] = useState(true);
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
      setCanCreateLocal(
        course.role === "instructor" &&
          (course.lms_provider === "lti" || !course.has_lms),
      );
      setHasLms(course.has_lms);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load course.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !assignments) {
    return (
      <PageState title="Exams">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!assignments) {
    return (
      <PageState title="Exams">
        <LoadingState label="Loading assignments…" />
      </PageState>
    );
  }

  // PDF assignments (M7) can carry an outline but are never exams.
  const examAssignments = assignments.filter(
    (a) => isExamMapped(a) && !a.has_pdf_assignment,
  );

  return (
    <div className="space-y-6">

      <PageHeader
        title="Exams"
        description="Exams linked to existing LMS assignments. Instructors can configure templates, match scans, grade, review, and export."
        actions={
          isInstructor ? (
            <>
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
            </>
          ) : null
        }
      />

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

      {showNewExam && courseId ? (
        <NewExamForm
          courseId={courseId}
          assignments={assignments}
          canCreateLocal={canCreateLocal}
          hasLms={hasLms}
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
                ? "Use New exam to map an LMS assignment to CornMark exam grading."
                : "An instructor can map an LMS assignment to CornMark exam grading."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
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
                  Exam
                </th>
              </tr>
            </thead>
            <tbody>
              {examAssignments.map((a) => {
                const ds = deriveDisplayState(a.published, a.unlock_at, a.due_at);
                return (
                <tr key={a.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2">
                    <Link
                      to={currentExamPath(courseId ?? "", a, isInstructor)}
                      className="text-sky-700 underline underline-offset-2"
                    >
                      {a.name}
                    </Link>{" "}
                    <StatusBadge
                      state={ds === "draft" ? "unpublished" : ds}
                      className="ml-2"
                    >
                      {ds === "draft" ? "Unpublished" : displayStateLabel(ds)}
                    </StatusBadge>
                  </td>
                  <td className="px-3 py-2">{formatPoints(a.points_possible)}</td>
                  <td className="px-3 py-2">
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
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}


const NEW_EXAM_ASSIGNMENT_FIELD_TARGETS = {
  name: { id: "exam-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "exam-new-assignment-points", label: "Points possible" },
} satisfies FieldErrorTargets;

function NewExamForm({
  courseId,
  assignments,
  canCreateLocal,
  hasLms,
  onCancel,
  onContinue,
}: {
  courseId: string;
  assignments: Assignment[];
  canCreateLocal: boolean;
  hasLms: boolean;
  onCancel: () => void;
  onContinue: (assignmentId: string) => void;
}) {
  const [assignmentId, setAssignmentId] = useState(
    canCreateLocal && !hasLms ? NEW_LOCAL_ASSIGNMENT : "",
  );
  const [newName, setNewName] = useState("");
  const [newPoints, setNewPoints] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to create the assignment.");
  const assignmentSelectRef = useRef<HTMLSelectElement>(null);
  const eligibleAssignments = assignments.filter(
    (a) =>
      !isExamMapped(a) &&
      !a.has_code_project &&
      !a.has_pdf_assignment &&
      !a.has_quiz,
  );

  useEffect(() => {
    assignmentSelectRef.current?.focus();
  }, []);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!assignmentId) return;
    if (!isNewLocalAssignment(assignmentId)) {
      onContinue(assignmentId);
      return;
    }
    clearErrors();
    const localErrors = localAssignmentFieldErrors(newName, newPoints);
    if (Object.keys(localErrors).length > 0) {
      setFieldErrors(localErrors);
      return;
    }
    setSubmitting(true);
    try {
      const created = await createLocalAssignment(
        courseId,
        localAssignmentPayload(newName, newPoints),
      );
      onContinue(created.id);
    } catch (e) {
      applyApiError(e, NEW_EXAM_ASSIGNMENT_FIELD_TARGETS, "Failed to create the assignment.");
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={(event) => void handleSubmit(event)}
      className="max-w-xl space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="New exam"
    >
      <div>
        <h2 className="text-lg font-semibold">New exam</h2>
        <p className="mt-1 text-sm text-slate-600">
          {hasLms
            ? canCreateLocal
              ? "Choose an existing LMS assignment or create a new CornMark assignment, then upload its blank exam template."
              : "Choose the existing LMS assignment to map, then upload its blank exam template."
            : "Create a CornMark assignment for this exam, then upload its blank exam template."}
        </p>
      </div>
      <FieldErrorSummary errors={fieldErrors} targets={NEW_EXAM_ASSIGNMENT_FIELD_TARGETS} />
      <FormError message={formError} className="text-sm text-red-700" />
      <div>
        <label htmlFor="new-exam-assignment" className="block text-sm font-medium">
          {hasLms ? "LMS assignment" : "Assignment"}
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
          {canCreateLocal ? (
            <option value={NEW_LOCAL_ASSIGNMENT}>
              + New CornMark assignment…
            </option>
          ) : null}
          {eligibleAssignments.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name} ({formatPoints(a.points_possible)})
            </option>
          ))}
        </select>
        <p id="new-exam-assignment-hint" className="mt-1 text-xs text-slate-600">
          {hasLms
            ? canCreateLocal
              ? "Only assignments that are not already exams, quizzes, code projects, or PDF assignments are listed."
              : "Only LMS assignments that are not already exams, quizzes, code projects, or PDF assignments are listed. Exams link to an existing LMS assignment; CornMark never creates assignments."
            : "Create a CornMark assignment for this exam; it can be linked to the LMS later."}
        </p>
        {eligibleAssignments.length === 0 && !canCreateLocal ? (
          <p className="mt-1 text-xs text-amber-700">
            No unmapped LMS assignments are available.
          </p>
        ) : null}
        {isNewLocalAssignment(assignmentId) ? (
          <div className="mt-3">
            <LocalAssignmentFields
              idPrefix="exam-new-assignment"
              name={newName}
              points={newPoints}
              onNameChange={(value) => {
                setNewName(value);
                clearFieldError("name");
              }}
              onPointsChange={(value) => {
                setNewPoints(value);
                clearFieldError("points_possible");
              }}
              nameErrors={fieldErrors.name}
              pointsErrors={fieldErrors.points_possible}
            />
          </div>
        ) : null}
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={submitting || !assignmentId}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Creating…" : "Continue to template"}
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

