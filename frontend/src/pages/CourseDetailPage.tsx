import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";

import {
  createLocalAssignment,
  getCourse,
  listAllAssignments,
  listAllCourses,
  listExamAttention,
  type Assignment,
  type ExamAttention,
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
import { PhaseStepper } from "../components/PhaseStepper";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ModalDialog } from "../components/ModalDialog";
import { DuplicateAction } from "../components/DuplicateAction";
import { InlineRouterLink } from "../components/InlineLink";
import { formatPoints } from "../lib/points";
import { examWorkflowSteps } from "../lib/assessmentWorkflows";
import { type DuplicationCourseRow } from "../lib/duplication";
import { ScrollRegion } from "../components/ScrollRegion";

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
  isStaff: boolean,
): string {
  const sharedBase = `/courses/${courseId}/assignments/${assignment.id}`;
  const examBase = `/courses/${courseId}/exams/${assignment.id}`;
  if (assignment.has_grades) return `${sharedBase}/review`;
  if (assignment.has_confirmed_matches) return `${sharedBase}/grading-matrix`;
  if (isStaff && assignment.has_batches) return `${examBase}/verify-matches`;
  if (isStaff && assignment.has_template) return `${examBase}/scan-batches`;
  if (isStaff) return `${examBase}/exam-template`;
  return `${examBase}/outline`;
}

function plural(count: number, singular: string, pluralWord?: string): string {
  return count === 1 ? singular : (pluralWord ?? `${singular}s`);
}

type ExamAttentionLink = { to: string; label: string };

function examApprovalNeedsAttention(
  assignment: Assignment,
  attention: ExamAttention,
): boolean {
  return (
    assignment.has_grades &&
    (attention.approval_state === "stale" ||
      (attention.approval_state === "missing" &&
        attention.eligible_count > 0 &&
        attention.incomplete_count === 0))
  );
}

function examAttentionLinks(
  courseId: string,
  assignment: Assignment,
  attention: ExamAttention,
): ExamAttentionLink[] {
  const sharedBase = `/courses/${courseId}/assignments/${assignment.id}`;
  const examBase = `/courses/${courseId}/exams/${assignment.id}`;
  const links: ExamAttentionLink[] = [];
  if (attention.unresolved_batch_count > 0) {
    links.push({
      to: `${examBase}/scan-batches`,
      label: `${attention.unresolved_batch_count} scan ${plural(attention.unresolved_batch_count, "batch", "batches")} awaiting processing or failed`,
    });
  }
  if (attention.unverified_packet_count > 0) {
    links.push({
      to: `${examBase}/verify-matches`,
      label: `${attention.unverified_packet_count} unverified packet ${plural(attention.unverified_packet_count, "match", "matches")}`,
    });
  }
  if (attention.eligible_count > 0) {
    links.push({
      to: `${sharedBase}/grading-matrix`,
      label: `${attention.complete_count} of ${attention.eligible_count} eligible ${plural(attention.eligible_count, "submission")} fully graded`,
    });
  }
  if (examApprovalNeedsAttention(assignment, attention)) {
    links.push({
      to: `${sharedBase}/review`,
      label:
        attention.approval_state === "stale"
          ? "Review approval is stale"
          : "Review approval is missing",
    });
  }
  if (attention.export_uncertain_count > 0) {
    links.push({
      to: `${sharedBase}/review`,
      label: `${attention.export_uncertain_count} export ${plural(attention.export_uncertain_count, "write")} ${attention.export_uncertain_count === 1 ? "needs" : "need"} reconciliation`,
    });
  }
  if (attention.export_failed_count > 0) {
    links.push({
      to: `${sharedBase}/review`,
      label: `${attention.export_failed_count} export ${plural(attention.export_failed_count, "write")} failed`,
    });
  }
  if (attention.needs_reexport_count > 0) {
    links.push({
      to: `${sharedBase}/review`,
      label: `${attention.needs_reexport_count} exported ${plural(attention.needs_reexport_count, "grade")} changed`,
    });
  }
  return links;
}

function nextExamStep(
  courseId: string,
  assignment: Assignment,
  attention: ExamAttention | undefined,
  access: { role: string | null; canExportGrades: boolean },
): ExamAttentionLink | null {
  if (!attention) return null;
  const canApproveReview = access.role === "instructor";
  const sharedBase = `/courses/${courseId}/assignments/${assignment.id}`;
  const examBase = `/courses/${courseId}/exams/${assignment.id}`;
  if (attention.unresolved_batch_count > 0) {
    return { to: `${examBase}/scan-batches`, label: "Next: resolve scan batch blockers" };
  }
  if (attention.unverified_packet_count > 0) {
    return { to: `${examBase}/verify-matches`, label: "Next: review unverified packet matches" };
  }
  if (attention.incomplete_count > 0) {
    return { to: `${sharedBase}/grading-matrix`, label: "Next: continue grading" };
  }
  if (examApprovalNeedsAttention(assignment, attention)) {
    return {
      to: `${sharedBase}/review`,
      label: canApproveReview
        ? attention.approval_state === "stale"
          ? "Next: re-approve the current review"
          : "Next: review and approve grades"
        : attention.approval_state === "stale"
          ? "Next: instructor re-approval of the current review is needed"
          : "Next: instructor review approval is needed",
    };
  }
  if (attention.export_uncertain_count > 0) {
    return {
      to: `${sharedBase}/review`,
      label: access.canExportGrades
        ? "Next: reconcile uncertain exports"
        : "Next: uncertain exports await export-permitted staff",
    };
  }
  if (attention.export_failed_count > 0) {
    return {
      to: `${sharedBase}/review`,
      label: access.canExportGrades
        ? "Next: retry failed exports"
        : "Next: failed exports await export-permitted staff",
    };
  }
  if (attention.needs_reexport_count > 0) {
    return {
      to: `${sharedBase}/review`,
      label:
        canApproveReview && access.canExportGrades
          ? "Next: review changed grades for re-export"
          : "Next: changed grades await instructor approval and export-permitted re-export",
    };
  }
  return null;
}

export function CourseDetailPage() {
  usePageTitle("Course exams");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [attention, setAttention] = useState<ExamAttention[]>([]);
  const [attentionError, setAttentionError] = useState<string | null>(null);
  const [courses, setCourses] = useState<DuplicationCourseRow[] | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [isStaff, setIsStaff] = useState(false);
  const [courseRole, setCourseRole] = useState<string | null>(null);
  const [canExportGrades, setCanExportGrades] = useState(false);
  const [canCreateLocal, setCanCreateLocal] = useState(false);
  const [hasLms, setHasLms] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showNewExam, setShowNewExam] = useState(false);
  const [showDuplicate, setShowDuplicate] = useState(false);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const attentionResult = listExamAttention(courseId).then(
        (rows) => ({ rows, error: null as string | null }),
        (e: unknown) => ({
          rows: [] as ExamAttention[],
          error: e instanceof Error ? e.message : "Could not load exam attention counts.",
        }),
      );
      const [course, a, courseRows, examAttention] = await Promise.all([
        getCourse(courseId),
        listAllAssignments(courseId),
        listAllCourses(),
        attentionResult,
      ]);
      setAssignments(a);
      setAttention(examAttention.rows);
      setAttentionError(examAttention.error);
      setCourses(courseRows);
      setIsInstructor(course.role === "instructor");
      setIsStaff(course.role === "instructor" || course.role === "ta");
      setCourseRole(course.role);
      setCanExportGrades(course.can_export_grades === true);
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

  // Graded PDF assignments, quizzes, and code projects can satisfy generic
  // outline/grade signals, but their workflows are never exams.
  const examAssignments = assignments.filter(
    (a) => isExamMapped(a) && !a.has_pdf_assignment && !a.has_quiz && !a.has_code_project,
  );
  const attentionByAssignmentId = new Map(
    attention.map((row) => [String(row.assignment_id), row]),
  );

  return (
    <div className="space-y-6">

      <PageHeader
        title="Exams"
        description="Instructors configure templates and exports; instructors and TAs upload scans, match, grade, and review."
        actions={
          isStaff ? (
            <>
              <DuplicateAction onClick={() => setShowDuplicate(true)} />
              <Button variant="primary" size="lg"
                onClick={() => setShowNewExam(true)}
              >
                New exam
              </Button>
            </>
          ) : null
        }
      />


      {showDuplicate && courseId ? (
        <DuplicateExamDialog
          currentCourseId={courseId}
          courses={courses ?? []}
          onCancel={() => setShowDuplicate(false)}
          onImported={load}
          onDuplicated={(result, targetCourseId) => {
            void navigate(
              result.template_copied
                ? `/courses/${targetCourseId}/exams/${result.assignment_id}/exam-template`
                : `/courses/${targetCourseId}/exams/${result.assignment_id}/outline`,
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
                `/courses/${courseId}/exams/${assignmentId}/exam-template`,
              );
            }
          }}
        />
      ) : null}

      {attentionError ? (
        <p role="status" className="text-sm text-amber-700">
          Exam attention counts are unavailable: {attentionError}
        </p>
      ) : null}

      {examAssignments.length === 0 ? (
        <EmptyState
          title={assignments.length === 0 ? "No assignments yet" : "No exams yet"}
          description={
            assignments.length === 0
              ? "Assignments appear here after a sync imports them from the LMS."
              : isInstructor
                ? "Use New exam to map an LMS assignment to CornMark exam grading."
                : "An instructor or TA can map an LMS assignment to CornMark exam grading."
          }
        />
      ) : (
        <ScrollRegion label="Exams table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold whitespace-nowrap">
                  Exam
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold whitespace-nowrap">
                  Points
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody>
              {examAssignments.map((a) => {
                const ds = deriveDisplayState(a.published, a.unlock_at, a.due_at);
                const attentionRow = attentionByAssignmentId.get(a.id);
                const attentionLinks = attentionRow
                  ? examAttentionLinks(courseId ?? "", a, attentionRow)
                  : [];
                const nextStep = nextExamStep(courseId ?? "", a, attentionRow, {
                  role: courseRole,
                  canExportGrades,
                });
                return (
                <tr key={a.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2 whitespace-nowrap">
                    <InlineRouterLink
                      to={currentExamPath(courseId ?? "", a, isStaff)}
                    >
                      {a.name}
                    </InlineRouterLink>{" "}
                    <StatusBadge
                      state={ds === "draft" ? "unpublished" : ds}
                      className="ml-2"
                    >
                      {ds === "draft" ? "Unpublished" : displayStateLabel(ds)}
                    </StatusBadge>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">{formatPoints(a.points_possible)}</td>
                  <td className="px-3 py-2">
                    <div className="space-y-2">
                      <PhaseStepper
                        steps={examWorkflowSteps(courseId ?? "", a, isStaff)}
                      />
                      {nextStep ? (
                        <p className="text-xs">
                          <InlineRouterLink to={nextStep.to} className="font-medium">
                            {nextStep.label}
                          </InlineRouterLink>
                        </p>
                      ) : null}
                      {attentionLinks.length > 0 ? (
                        <ul
                          aria-label={`${a.name} attention counts`}
                          className="space-y-1 text-xs text-slate-700"
                        >
                          {attentionLinks.map((item) => (
                            <li key={`${item.to}-${item.label}`}>
                              <InlineRouterLink to={item.to}>{item.label}</InlineRouterLink>
                            </li>
                          ))}
                        </ul>
                      ) : attentionRow ? (
                        <p className="text-xs text-slate-600">
                          No outstanding scan, grading, review, or export work.
                        </p>
                      ) : null}
                    </div>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollRegion>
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
  const eligibleAssignments = assignments.filter(
    (a) =>
      !isExamMapped(a) &&
      !a.has_code_project &&
      !a.has_pdf_assignment &&
      !a.has_quiz,
  );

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
    <ModalDialog
      ariaLabelledBy="new-exam-title"
      className="w-full max-w-xl"
      onClose={onCancel}
    >
      <form
        onSubmit={(event) => void handleSubmit(event)}
        className="space-y-4"
      >
        <div>
          <h2 id="new-exam-title" className="text-lg font-semibold">New exam</h2>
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
                ? "Only assignments not already used by another workflow are listed."
                : "Only LMS assignments not already used by another workflow are listed. Exams link to an existing LMS assignment; CornMark never creates assignments."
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
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={submitting || !assignmentId}
          >
            {submitting ? "Creating…" : "Continue to template"}
          </Button>
          <Button
            variant="secondary"
            size="lg"
            type="button"
            onClick={onCancel}
          >
            Cancel
          </Button>
        </div>
      </form>
    </ModalDialog>
  );
}

