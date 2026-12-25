import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  createLocalAssignment,
  duplicateCodeProject,
  listAllAssignments,
  listCodeProjects,
  type Assignment,
  type CodeProject,
  type CodeProjectListItem,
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


const DUPLICATE_PROJECT_FIELD_TARGETS = {
  source_project_id: { id: "dup-source-project", label: "Code project to copy" },
  assignment_id: { id: "dup-target-assignment", label: "Assignment" },
  name: { id: "dup-project-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "dup-project-new-assignment-points", label: "Points possible" },
} satisfies FieldErrorTargets;

interface DuplicateProjectDialogProps {
  /** Course whose page the dialog was opened from; preselected as the target
   * and as the source when it is an instructor-led source. */
  currentCourseId: string;
  courses: DuplicationCourseRow[];
  onCancel: () => void;
  onDuplicated: (project: CodeProject, targetCourseId: string) => void;
  onImported?: () => void;
}

/** Inline "Duplicate project" panel: pick an instructor-led source course → one of its code
 * projects → the target course → one of its assignments. Only the
 * draft settings/tests are copied; submissions and history never are. */
export function DuplicateProjectDialog({
  currentCourseId,
  courses,
  onCancel,
  onDuplicated,
  onImported,
}: DuplicateProjectDialogProps) {
  const { sourceCourses, targetCourses } = splitDuplicationCourses(courses);
  const [sourceCourseId, setSourceCourseId] = useState(() =>
    preferredSourceCourseId(sourceCourses, currentCourseId),
  );
  const [sourceProjects, setSourceProjects] = useState<CodeProjectListItem[] | null>(null);
  const [sourceProjectId, setSourceProjectId] = useState("");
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
    listCodeProjects(sourceCourseId)
      .then((rows) => {
        if (!cancelled) setSourceProjects(rows);
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load code projects."));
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
    if (!sourceProjectId || !assignmentId || !targetCourseId) return;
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
      const project = await duplicateCodeProject(targetCourseId, {
        source_project_id: Number(sourceProjectId),
        assignment_id: Number(resolvedAssignmentId),
      });
      onDuplicated(project, targetCourseId);
    } catch (e) {
      applyApiError(e, DUPLICATE_PROJECT_FIELD_TARGETS, "Failed to duplicate project.");
      setSubmitting(false);
    }
  }

  const canSubmit =
    !submitting &&
    sourceProjectId !== "" &&
    assignmentId !== "" &&
    sourceProjects !== null &&
    assignments !== null;


  if (mode === "import") {
    return (
      <CoursePackageImportDialog
        courseId={currentCourseId}
        targetCourses={targetCourses}
        allowedKinds={new Set(["code_project"])}
        canCreateNew={false}
        onClose={onCancel}
        onComplete={onImported ?? (() => undefined)}
        onSwitchToCopy={() => setMode("copy")}
      />
    );
  }

  return (
    <ModalDialog
      ariaLabelledBy="duplicate-project-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
      <div>
        <h2 id="duplicate-project-title" className="text-lg font-semibold">
          Duplicate a project
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Copies the project's settings, tests, and manual criteria into a new draft
          project. Submissions, grades, and version history are never copied.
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
      <FieldErrorSummary errors={fieldErrors} targets={DUPLICATE_PROJECT_FIELD_TARGETS} />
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
              setSourceProjects(null);
              setSourceProjectId("");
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
          <label htmlFor="dup-source-project" className="block text-sm font-medium">
            Code project to copy
          </label>
          <select
            id="dup-source-project"
            required
            value={sourceProjectId}
            onChange={(e) => {
              setSourceProjectId(e.target.value);
              clearFieldError("source_project_id");
            }}
            {...fieldErrorProps("dup-source-project", fieldErrors.source_project_id)}
            disabled={sourceProjects === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {sourceProjects === null ? "Loading…" : "Select a project…"}
            </option>
            {(sourceProjects ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.assignment_name} ({p.language}
                {p.state === "published" ? ", published" : ", draft"})
              </option>
            ))}
          </select>
          <FieldErrors id="dup-source-project" messages={fieldErrors.source_project_id} />
          {sourceProjects !== null && sourceProjects.length === 0 ? (
            <p className="mt-1 text-xs text-slate-600">
              This course has no code projects to copy.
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
          localFieldsIdPrefix="dup-project-new-assignment"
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
            const linked = a.has_code_project;
            const exam = a.has_template;
            const pdf = a.has_pdf_assignment;
            const quiz = a.has_quiz;
            return linked
              ? "already a project"
              : exam
                ? "already an exam"
                : pdf
                  ? "already a direct-upload assignment"
                  : quiz
                    ? "already a quiz"
                    : null;
          }}
          linkSubject="The new project"
          additionalHelp="Copied points must be rebalanced to match the assignment before publishing."
        />
      </div>
      <div className="flex gap-2">
        <Button
          variant="primary"
          size="lg"
          type="submit"
          disabled={!canSubmit}
        >
          {submitting ? "Duplicating…" : "Duplicate project"}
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
