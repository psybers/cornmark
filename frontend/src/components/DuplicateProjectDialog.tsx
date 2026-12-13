import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  duplicateCodeProject,
  listAllAssignments,
  listAllCourses,
  listCodeProjects,
  type Assignment,
  type CodeProject,
  type CodeProjectListItem,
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
  assignment_id: { id: "dup-target-assignment", label: "LMS assignment" },
} satisfies FieldErrorTargets;

interface DuplicateProjectDialogProps {
  /** Course whose page the dialog was opened from; preselected as both
   * the source and target course (the common same-course case). */
  currentCourseId: string;
  onCancel: () => void;
  onDuplicated: (project: CodeProject, targetCourseId: string) => void;
}

/** Inline "Duplicate project" panel: pick any course → one of its code
 * projects → the target course → one of its LMS assignments. Only the
 * draft settings/tests are copied; submissions and history never are. */
export function DuplicateProjectDialog({
  currentCourseId,
  onCancel,
  onDuplicated,
}: DuplicateProjectDialogProps) {
  const [courses, setCourses] = useState<CourseRow[] | null>(null);
  const [sourceCourseId, setSourceCourseId] = useState(currentCourseId);
  const [sourceProjects, setSourceProjects] = useState<CodeProjectListItem[] | null>(null);
  const [sourceProjectId, setSourceProjectId] = useState("");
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
              .filter((c) => c.role === "instructor" || c.role === "ta")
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
      const project = await duplicateCodeProject(targetCourseId, {
        source_project_id: Number(sourceProjectId),
        assignment_id: Number(assignmentId),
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
            {(courses ?? []).map((c) => (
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
          <label htmlFor="dup-target-assignment" className="block text-sm font-medium">
            LMS assignment
          </label>
          <select
            id="dup-target-assignment"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              clearFieldError("assignment_id");
            }}
            {...fieldErrorProps("dup-target-assignment", fieldErrors.assignment_id)}
            disabled={assignments === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {assignments === null ? "Loading…" : "Select an assignment…"}
            </option>
            {(assignments ?? []).map((a) => {
              const linked = a.has_code_project;
              const exam = a.has_template;
              const pdf = a.has_pdf_assignment;
              const quiz = a.has_quiz;
              const reason = linked
                ? "already a project"
                : exam
                  ? "already an exam"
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
          <FieldErrors id="dup-target-assignment" messages={fieldErrors.assignment_id} />
          <p className="mt-1 text-xs text-slate-600">
            The new project links to an existing LMS assignment; CornMark never creates
            assignments. Copied points must be rebalanced to match the assignment before
            publishing.
          </p>
        </div>
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={!canSubmit}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Duplicating…" : "Duplicate project"}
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
