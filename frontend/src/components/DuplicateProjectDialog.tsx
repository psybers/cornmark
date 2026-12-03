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
  const [error, setError] = useState<string | null>(null);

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
        if (!cancelled) setError(errorDetail(e, "Failed to load courses."));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!sourceCourseId) return;
    let cancelled = false;
    listCodeProjects(sourceCourseId)
      .then((rows) => {
        if (!cancelled) setSourceProjects(rows);
      })
      .catch((e) => {
        if (!cancelled) setError(errorDetail(e, "Failed to load code projects."));
      });
    return () => {
      cancelled = true;
    };
  }, [sourceCourseId]);

  useEffect(() => {
    if (!targetCourseId) return;
    let cancelled = false;
    listAllAssignments(targetCourseId)
      .then((rows) => {
        if (!cancelled) setAssignments(rows);
      })
      .catch((e) => {
        if (!cancelled) setError(errorDetail(e, "Failed to load assignments."));
      });
    return () => {
      cancelled = true;
    };
  }, [targetCourseId]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!sourceProjectId || !assignmentId || !targetCourseId) return;
    setSubmitting(true);
    setError(null);
    try {
      const project = await duplicateCodeProject(targetCourseId, {
        source_project_id: Number(sourceProjectId),
        assignment_id: Number(assignmentId),
      });
      onDuplicated(project, targetCourseId);
    } catch (e) {
      setError(errorDetail(e, "Failed to duplicate project."));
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
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="Duplicate code project"
    >
      <div>
        <h2 className="text-lg font-semibold">Duplicate a project</h2>
        <p className="mt-1 text-sm text-slate-600">
          Copies the project's settings, tests, and manual criteria into a new draft
          project. Submissions, grades, and version history are never copied.
        </p>
      </div>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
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
            onChange={(e) => setSourceProjectId(e.target.value)}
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
          {sourceProjects !== null && sourceProjects.length === 0 ? (
            <p className="mt-1 text-xs text-slate-500">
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
            onChange={(e) => setAssignmentId(e.target.value)}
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
                  {a.name} ({a.points_possible} pts){reason ? ` — ${reason}` : ""}
                </option>
              );
            })}
          </select>
          <p className="mt-1 text-xs text-slate-500">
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
  );
}
