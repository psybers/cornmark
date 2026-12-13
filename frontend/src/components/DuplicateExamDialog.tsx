import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  duplicateExam,
  listAllAssignments,
  listAllCourses,
  type Assignment,
  type ExamDuplicateResult,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { ModalDialog } from "./ModalDialog";
import { formatPoints } from "../lib/points";

type CourseRow = {
  id: string;
  name: string;
  role: string | null;
};

function isExamMapped(assignment: Assignment): boolean {
  return (
    assignment.has_template ||
    assignment.has_batches ||
    assignment.has_confirmed_matches ||
    assignment.has_outline ||
    assignment.has_grades
  );
}

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}


const DUPLICATE_EXAM_FIELD_TARGETS = {
  source_assignment_id: { id: "dup-exam-source", label: "Exam to copy" },
  assignment_id: { id: "dup-exam-target", label: "LMS assignment" },
} satisfies FieldErrorTargets;

interface DuplicateExamDialogProps {
  /** Course whose exams page the dialog was opened from; preselected as
   * both the source and target course (the common same-course case). */
  currentCourseId: string;
  onCancel: () => void;
  onDuplicated: (result: ExamDuplicateResult, targetCourseId: string) => void;
}

/** Inline "Duplicate exam" panel: pick any course → one of its exams →
 * the target course → one of its unmapped LMS assignments. Only the
 * outline and template setup are copied; batches, matches, grades, and
 * history never are. */
export function DuplicateExamDialog({
  currentCourseId,
  onCancel,
  onDuplicated,
}: DuplicateExamDialogProps) {
  const [courses, setCourses] = useState<CourseRow[] | null>(null);
  const [sourceCourseId, setSourceCourseId] = useState(currentCourseId);
  const [sourceAssignments, setSourceAssignments] = useState<Assignment[] | null>(null);
  const [sourceAssignmentId, setSourceAssignmentId] = useState("");
  const [targetCourseId, setTargetCourseId] = useState(currentCourseId);
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [assignmentId, setAssignmentId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    setFormError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to duplicate.");

  useEffect(() => {
    let cancelled = false;
    listAllCourses()
      .then((rows) => {
        if (!cancelled) {
          setCourses(
            rows
              .filter((c) => c.role === "instructor")
              .map((c) => ({ id: String(c.id), name: c.name, role: c.role })),
          );
        }
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load courses."));
      });
    return () => {
      cancelled = true;
    };
  }, [setFormError]);

  useEffect(() => {
    if (!sourceCourseId) return;
    let cancelled = false;
    listAllAssignments(sourceCourseId)
      .then((rows) => {
        if (!cancelled) setSourceAssignments(rows);
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load exams."));
      });
    return () => {
      cancelled = true;
    };
  }, [sourceCourseId, setFormError]);

  useEffect(() => {
    if (!targetCourseId) return;
    let cancelled = false;
    listAllAssignments(targetCourseId)
      .then((rows) => {
        if (!cancelled) setAssignments(rows);
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load assignments."));
      });
    return () => {
      cancelled = true;
    };
  }, [targetCourseId, setFormError]);

  const sourceExams = (sourceAssignments ?? []).filter(
    (a) => isExamMapped(a) && !a.has_pdf_assignment,
  );

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!sourceAssignmentId || !assignmentId || !targetCourseId) return;
    setSubmitting(true);
    clearErrors();
    try {
      const result = await duplicateExam(targetCourseId, Number(assignmentId), {
        source_assignment_id: Number(sourceAssignmentId),
      });
      onDuplicated(result, targetCourseId);
    } catch (e) {
      applyApiError(e, DUPLICATE_EXAM_FIELD_TARGETS, "Failed to duplicate exam.");
      setSubmitting(false);
    }
  }

  const canSubmit =
    !submitting &&
    sourceAssignmentId !== "" &&
    assignmentId !== "" &&
    sourceAssignments !== null &&
    assignments !== null;

  return (
    <ModalDialog
      ariaLabelledBy="duplicate-exam-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
      <div>
        <h2 id="duplicate-exam-title" className="text-lg font-semibold">
          Duplicate an exam
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Copies the exam's outline, rubrics, and template (including its
          versions and marked regions) onto a new LMS assignment as an
          unpublished draft. Scan batches, matches, grades, and history are
          never copied.
        </p>
      </div>
      <FieldErrorSummary errors={fieldErrors} targets={DUPLICATE_EXAM_FIELD_TARGETS} />
      <FormError message={formError} className="text-sm text-red-700" />
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="dup-exam-source-course" className="block text-sm font-medium">
            Source course
          </label>
          <select
            id="dup-exam-source-course"
            required
            value={sourceCourseId}
            onChange={(e) => {
              const value = e.target.value;
              if (value === sourceCourseId) return;
              setSourceCourseId(value);
              setSourceAssignments(null);
              setSourceAssignmentId("");
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            {(courses ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="dup-exam-source" className="block text-sm font-medium">
            Exam to copy
          </label>
          <select
            id="dup-exam-source"
            required
            value={sourceAssignmentId}
            onChange={(e) => {
              setSourceAssignmentId(e.target.value);
              clearFieldError("source_assignment_id");
            }}
            {...fieldErrorProps("dup-exam-source", fieldErrors.source_assignment_id)}
            disabled={sourceAssignments === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {sourceAssignments === null ? "Loading…" : "Select an exam…"}
            </option>
            {sourceExams.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
                {a.has_template ? " (template)" : " (outline)"}
              </option>
            ))}
          </select>
          <FieldErrors id="dup-exam-source" messages={fieldErrors.source_assignment_id} />
          {sourceAssignments !== null && sourceExams.length === 0 ? (
            <p className="mt-1 text-xs text-slate-600">
              This course has no exams to copy.
            </p>
          ) : null}
        </div>
        <div>
          <label htmlFor="dup-exam-target-course" className="block text-sm font-medium">
            Target course
          </label>
          <select
            id="dup-exam-target-course"
            required
            value={targetCourseId}
            onChange={(e) => {
              const value = e.target.value;
              if (value === targetCourseId) return;
              setTargetCourseId(value);
              setAssignments(null);
              setAssignmentId("");
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            {(courses ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="dup-exam-target" className="block text-sm font-medium">
            LMS assignment
          </label>
          <select
            id="dup-exam-target"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              clearFieldError("assignment_id");
            }}
            {...fieldErrorProps("dup-exam-target", fieldErrors.assignment_id)}
            disabled={assignments === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {assignments === null ? "Loading…" : "Select an assignment…"}
            </option>
            {(assignments ?? []).map((a) => {
              const mapped = isExamMapped(a);
              const project = a.has_code_project;
              const pdf = a.has_pdf_assignment;
              const quiz = a.has_quiz;
              const reason = mapped
                ? "already an exam"
                : project
                  ? "already a project"
                  : pdf
                    ? "already a PDF assignment"
                    : quiz
                      ? "already a quiz"
                      : null;
              return (
                <option key={a.id} value={a.id} disabled={reason !== null}>
                  {a.name} ({formatPoints(a.points_possible)}){reason ? ` — ${reason}` : ""}
                </option>
              );
            })}
          </select>
          <FieldErrors id="dup-exam-target" messages={fieldErrors.assignment_id} />
          <p className="mt-1 text-xs text-slate-600">
            The copy links to an existing LMS assignment; CornMark never creates
            assignments. Only unmapped LMS assignments are listed.
          </p>
        </div>
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={!canSubmit}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Duplicating…" : "Duplicate exam"}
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
    </ModalDialog>
  );
}
