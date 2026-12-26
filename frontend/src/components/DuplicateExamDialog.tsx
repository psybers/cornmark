import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  createLocalAssignment,
  duplicateExam,
  listAllAssignments,
  type Assignment,
  type ExamDuplicateResult,
} from "../api/client";
import {
  preferredSourceCourseId,
  splitDuplicationCourses,
  type DuplicationCourseRow,
} from "../lib/duplication";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { ModalDialog } from "./ModalDialog";
import { CoursePackageImportDialog } from "./CoursePackageDialogs";
import { Button } from "./Button";
import {
  DuplicateAssignmentTarget,
  initialDuplicateAssignmentSelection,
} from "./DuplicateAssignmentTarget";
import {
  isNewLocalAssignment,
  localAssignmentFieldErrors,
  localAssignmentPayload,
} from "./LocalAssignmentFields";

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
  assignment_id: { id: "dup-exam-target", label: "Assignment" },
  name: { id: "dup-exam-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "dup-exam-new-assignment-points", label: "Points possible" },
} satisfies FieldErrorTargets;

interface DuplicateExamDialogProps {
  /** Course whose page the dialog was opened from; preselected as the target
   * and as the source when it is an instructor-led source. */
  currentCourseId: string;
  courses: DuplicationCourseRow[];
  onCancel: () => void;
  onDuplicated: (result: ExamDuplicateResult, targetCourseId: string) => void;
  onImported?: () => void;
}

/** Inline "Duplicate exam" panel: pick an instructor-led source course → one of its exams →
 * the target course → one of its unmapped assignments. Only the
 * outline and template setup are copied; batches, matches, grades, and
 * history never are. */
export function DuplicateExamDialog({
  currentCourseId,
  courses,
  onCancel,
  onDuplicated,
  onImported,
}: DuplicateExamDialogProps) {
  const { sourceCourses, targetCourses } = splitDuplicationCourses(courses);
  const [sourceCourseId, setSourceCourseId] = useState(() =>
    preferredSourceCourseId(sourceCourses, currentCourseId),
  );
  const [sourceAssignments, setSourceAssignments] = useState<Assignment[] | null>(null);
  const [sourceAssignmentId, setSourceAssignmentId] = useState("");
  const [targetCourseId, setTargetCourseId] = useState(currentCourseId);
  const targetCourse = targetCourses.find((c) => c.id === targetCourseId);
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [assignmentId, setAssignmentId] = useState(() =>
    initialDuplicateAssignmentSelection(targetCourse),
  );
  const [newName, setNewName] = useState("");
  const [newPoints, setNewPoints] = useState("");
  const [mode, setMode] = useState<"copy" | "import">("copy");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    setFormError,
    setFieldErrors,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to duplicate.");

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
    (a) => isExamMapped(a) && !a.has_pdf_assignment && !a.has_quiz && !a.has_code_project,
  );

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!sourceAssignmentId || !assignmentId || !targetCourseId) return;
    setSubmitting(true);
    clearErrors();
    try {
      let resolvedAssignmentId = assignmentId;
      if (isNewLocalAssignment(assignmentId)) {
        const localErrors = localAssignmentFieldErrors(newName, newPoints);
        if (Object.keys(localErrors).length > 0) {
          setFieldErrors(localErrors);
          setSubmitting(false);
          return;
        }
        const created = await createLocalAssignment(
          targetCourseId,
          localAssignmentPayload(newName, newPoints),
        );
        resolvedAssignmentId = created.id;
      }
      const result = await duplicateExam(targetCourseId, Number(resolvedAssignmentId), {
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


  if (mode === "import") {
    return (
      <CoursePackageImportDialog
        courseId={currentCourseId}
        targetCourses={targetCourses}
        allowedKinds={new Set(["exam"])}
        canCreateNew={false}
        onClose={onCancel}
        onComplete={onImported ?? (() => undefined)}
        onSwitchToCopy={() => setMode("copy")}
      />
    );
  }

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
          versions and marked regions) onto a target assignment as an
          unpublished draft. Scan batches, matches, grades, and history are
          never copied.
        </p>
        <p className="mt-1 text-sm text-slate-600">
          Source courses are limited to courses where you are an instructor. The
          target may be any course where you are staff.
        </p>
      </div>
      <div>
        <Button variant="text" size="sm" type="button" onClick={() => setMode("import")}>
          Import from a CornMark package file instead
        </Button>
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
            {sourceCourses.map((c) => (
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
              setAssignmentId(
                initialDuplicateAssignmentSelection(
                  targetCourses.find((c) => c.id === value),
                ),
              );
              setNewName("");
              setNewPoints("");
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            {targetCourses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <DuplicateAssignmentTarget
          selectId="dup-exam-target"
          targetCourse={targetCourse}
          assignments={assignments}
          value={assignmentId}
          onValueChange={(value) => {
            setAssignmentId(value);
            clearFieldError("assignment_id");
          }}
          errorMessages={fieldErrors.assignment_id}
          localFieldsIdPrefix="dup-exam-new-assignment"
          newName={newName}
          newPoints={newPoints}
          onNewNameChange={(value) => {
            setNewName(value);
            clearFieldError("name");
          }}
          onNewPointsChange={(value) => {
            setNewPoints(value);
            clearFieldError("points_possible");
          }}
          nameErrorMessages={fieldErrors.name}
          pointsErrorMessages={fieldErrors.points_possible}
          unavailableReason={(a) => {
            const mapped = isExamMapped(a);
            const project = a.has_code_project;
            const pdf = a.has_pdf_assignment;
            const quiz = a.has_quiz;
            return project
              ? "already a project"
              : pdf
                ? "already a direct-upload assignment"
                : quiz
                  ? "already a quiz"
                  : mapped
                    ? "already an exam"
                    : null;
          }}
          linkSubject="The copied exam"
          additionalHelp="Only unmapped assignments can be selected."
        />
      </div>
      <div className="flex gap-2">
        <Button
          variant="primary"
          size="lg"
          type="submit"
          disabled={!canSubmit}
        >
          {submitting ? "Duplicating…" : "Duplicate exam"}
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
