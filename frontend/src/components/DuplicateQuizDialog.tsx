import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  createLocalAssignment,
  duplicateQuiz,
  listAllAssignments,
  listQuizzes,
  type Assignment,
  type Quiz,
  type QuizListItem,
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


const DUPLICATE_QUIZ_FIELD_TARGETS = {
  source_quiz_id: { id: "dup-quiz-source-quiz", label: "Quiz to copy" },
  assignment_id: { id: "dup-target-assignment", label: "Assignment" },
  name: { id: "dup-quiz-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "dup-quiz-new-assignment-points", label: "Points possible" },
} satisfies FieldErrorTargets;

interface DuplicateQuizDialogProps {
  /** Course whose page the dialog was opened from; preselected as the target
   * and as the source when it is an instructor-led source. */
  currentCourseId: string;
  courses: DuplicationCourseRow[];
  onCancel: () => void;
  onDuplicated: (quiz: Quiz, targetCourseId: string) => void;
  onImported?: () => void;
}

/** Inline "Duplicate quiz" panel: pick an instructor-led source course → one of its
 * quizzes → the target course → one of its assignments. Only the
 * draft setup is copied; attempts and history never are. */
export function DuplicateQuizDialog({
  currentCourseId,
  courses,
  onCancel,
  onDuplicated,
  onImported,
}: DuplicateQuizDialogProps) {
  const { sourceCourses, targetCourses } = splitDuplicationCourses(courses);
  const [sourceCourseId, setSourceCourseId] = useState(() =>
    preferredSourceCourseId(sourceCourses, currentCourseId),
  );
  const [sourceQuizzes, setSourceQuizzes] = useState<QuizListItem[] | null>(null);
  const [sourceQuizId, setSourceQuizId] = useState("");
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
    listQuizzes(sourceCourseId)
      .then((rows) => {
        if (!cancelled) setSourceQuizzes(rows);
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load quizzes."));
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

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!sourceQuizId || !assignmentId || !targetCourseId) return;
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
      const quiz = await duplicateQuiz(targetCourseId, {
        source_quiz_id: Number(sourceQuizId),
        assignment_id: Number(resolvedAssignmentId),
      });
      onDuplicated(quiz, targetCourseId);
    } catch (e) {
      applyApiError(e, DUPLICATE_QUIZ_FIELD_TARGETS, "Failed to duplicate quiz.");
      setSubmitting(false);
    }
  }

  const canSubmit =
    !submitting &&
    sourceQuizId !== "" &&
    assignmentId !== "" &&
    sourceQuizzes !== null &&
    assignments !== null;


  if (mode === "import") {
    return (
      <CoursePackageImportDialog
        courseId={currentCourseId}
        targetCourses={targetCourses}
        allowedKinds={new Set(["quiz"])}
        canCreateNew={false}
        onClose={onCancel}
        onComplete={onImported ?? (() => undefined)}
        onSwitchToCopy={() => setMode("copy")}
      />
    );
  }

  return (
    <ModalDialog
      ariaLabelledBy="duplicate-quiz-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
      <div>
        <h2 id="duplicate-quiz-title" className="text-lg font-semibold">
          Duplicate a quiz
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Copies the quiz's settings, questions, answer configuration, and images
          into a new draft quiz. Attempts, responses, grades, releases, and
          history are never copied.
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
      <FieldErrorSummary errors={fieldErrors} targets={DUPLICATE_QUIZ_FIELD_TARGETS} />
      <FormError message={formError} className="text-sm text-red-700" />
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="dup-source-course" className="block text-sm font-medium">
            Source course
          </label>
          <select
            id="dup-source-course"
            required
            value={sourceCourseId}
            onChange={(e) => {
              const value = e.target.value;
              if (value === sourceCourseId) return;
              setSourceCourseId(value);
              setSourceQuizzes(null);
              setSourceQuizId("");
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
          <label htmlFor="dup-quiz-source-quiz" className="block text-sm font-medium">
            Quiz to copy
          </label>
          <select
            id="dup-quiz-source-quiz"
            required
            value={sourceQuizId}
            onChange={(e) => {
              setSourceQuizId(e.target.value);
              clearFieldError("source_quiz_id");
            }}
            {...fieldErrorProps("dup-quiz-source-quiz", fieldErrors.source_quiz_id)}
            disabled={sourceQuizzes === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {sourceQuizzes === null ? "Loading…" : "Select a quiz…"}
            </option>
            {(sourceQuizzes ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.assignment_name} ({p.state === "published" ? "published" : "draft"})
              </option>
            ))}
          </select>
          <FieldErrors id="dup-quiz-source-quiz" messages={fieldErrors.source_quiz_id} />
          {sourceQuizzes !== null && sourceQuizzes.length === 0 ? (
            <p className="mt-1 text-xs text-slate-600">
              This course has no quizzes to copy.
            </p>
          ) : null}
        </div>
        <div>
          <label htmlFor="dup-target-course" className="block text-sm font-medium">
            Target course
          </label>
          <select
            id="dup-target-course"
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
          selectId="dup-target-assignment"
          targetCourse={targetCourse}
          assignments={assignments}
          value={assignmentId}
          onValueChange={(value) => {
            setAssignmentId(value);
            clearFieldError("assignment_id");
          }}
          errorMessages={fieldErrors.assignment_id}
          localFieldsIdPrefix="dup-quiz-new-assignment"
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
            const linked = a.has_quiz;
            const project = a.has_code_project;
            const exam = a.has_template;
            const pdf = a.has_pdf_assignment;
            return linked
              ? "already a quiz"
              : project
                ? "already a code project"
                : exam
                  ? "already an exam"
                  : pdf
                    ? "already a direct-upload assignment"
                    : null;
          }}
          linkSubject="The new quiz"
          additionalHelp="Copied question points must be rebalanced to match the assignment before publishing."
        />
      </div>
      <div className="flex gap-2">
        <Button
          variant="primary"
          size="lg"
          type="submit"
          disabled={!canSubmit}
        >
          {submitting ? "Duplicating…" : "Duplicate quiz"}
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
