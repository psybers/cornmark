import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  createProjectExtension,
  deleteProjectExtension,
  getCourse,
  listAllRoster,
  listCodeProjects,
  listProjectExtensions,
  updateProjectExtension,
  type CodeProjectListItem,
  type ProjectExtension,
  type ProjectExtensionCreateBody,
  type ProjectExtensionUpdateBody,
  type RosterEnrollment,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";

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

function grantSummary(extension: ProjectExtension, timeZone: string | null): string {
  const parts: string[] = [];
  if (extension.extra_attempts !== null) {
    parts.push(`+${extension.extra_attempts} attempt${extension.extra_attempts === 1 ? "" : "s"}`);
  }
  if (extension.extended_due_at !== null) {
    parts.push(`due ${formatDateTimeInTimeZone(extension.extended_due_at, timeZone)}`);
  }
  return parts.join(" · ") || "—";
}

function targetSummary(extension: ProjectExtension): string {
  if (extension.target.type === "student") {
    return extension.target.name;
  }
  const members = extension.target.members.map((m) => m.name).join(", ");
  return members ? `${extension.target.name} — ${members}` : extension.target.name;
}

function parseAttempts(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed);
  return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
}

export function ExtensionsPage() {
  usePageTitle("Extensions");
  const { courseId } = useParams<{ courseId: string }>();
  const [courseName, setCourseName] = useState("");
  const [role, setRole] = useState<string | null>(null);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [extensions, setExtensions] = useState<ProjectExtension[] | null>(null);
  const [projects, setProjects] = useState<CodeProjectListItem[]>([]);
  const [roster, setRoster] = useState<RosterEnrollment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, ext, p, r] = await Promise.all([
        getCourse(courseId),
        listProjectExtensions(courseId),
        listCodeProjects(courseId),
        listAllRoster(courseId),
      ]);
      setCourseName(course.name);
      setRole(course.role);
      setTimeZone(course.lms_time_zone ?? null);
      setExtensions(ext);
      setProjects(p);
      setRoster(r);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load extensions."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (!courseId) {
    return <LoadingState label="Loading extensions…" />;
  }

  async function remove(extension: ProjectExtension) {
    if (!courseId) return;
    setBusyId(extension.id);
    setActionError(null);
    try {
      await deleteProjectExtension(courseId, extension.id);
      setConfirmDeleteId(null);
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "Failed to delete extension."));
      setConfirmDeleteId(null);
    } finally {
      setBusyId(null);
    }
  }

  if (error && !extensions) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!extensions) {
    return <LoadingState label="Loading extensions…" />;
  }

  const isInstructor = role === "instructor";

  return (
    <div className="space-y-6">
      <CourseTabs
        courseName={courseName}
        active="extensions"
        helpSlug="code-projects-staff"
      />
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-slate-600">
          Pick a student to give extra attempts and/or a later submission deadline on one
          code project — if the student is in a project group, the whole group gets the
          extension; otherwise just that student. Instructors manage extensions; TAs can
          view them.
        </p>
        {isInstructor && !showCreate ? (
          <button
            type="button"
            onClick={() => setShowCreate(true)}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
          >
            New extension
          </button>
        ) : null}
      </div>

      {actionError ? (
        <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          {actionError}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {showCreate && courseId ? (
        <ExtensionForm
          courseId={courseId}
          projects={projects}
          roster={roster}
          timeZone={timeZone}
          onCancel={() => setShowCreate(false)}
          onSaved={async () => {
            setShowCreate(false);
            await load();
          }}
        />
      ) : null}

      {extensions.length === 0 ? (
        <EmptyState
          title="No extensions yet"
          description={
            isInstructor
              ? "Create an extension to grant extra attempts or more time to a student or group."
              : "No code-project extensions have been created for this course."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Project
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Target
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Grant
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Effective limit / due
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Created
                </th>
                {isInstructor ? (
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Actions
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {extensions.map((extension) => (
                <tr key={extension.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-3">
                    <Link
                      to={`/courses/${courseId}/code-projects/${extension.project_id}`}
                      className="text-sky-700 hover:underline"
                    >
                      {extension.project_name}
                    </Link>
                  </td>
                  <td className="px-4 py-3">{targetSummary(extension)}</td>
                  <td className="px-4 py-3">{grantSummary(extension, timeZone)}</td>
                  <td className="px-4 py-3 text-slate-600">
                    {extension.effective_attempt_limit === null
                      ? "Unlimited"
                      : extension.effective_attempt_limit}{" "}
                    /{" "}
                    {extension.effective_due_at
                      ? formatDateTimeInTimeZone(extension.effective_due_at, timeZone)
                      : "—"}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {extension.created_by_email ?? "—"}
                    <span className="block text-xs text-slate-500">
                      {formatDateTimeInTimeZone(extension.created_at, timeZone)}
                    </span>
                  </td>
                  {isInstructor ? (
                    <td className="px-4 py-3">
                      {editingId === extension.id ? (
                        <ExtensionEditForm
                          courseId={courseId}
                          extension={extension}
                          timeZone={timeZone}
                          onCancel={() => setEditingId(null)}
                          onSaved={async () => {
                            setEditingId(null);
                            await load();
                          }}
                        />
                      ) : confirmDeleteId === extension.id ? (
                        <span className="flex items-center gap-2">
                          <span className="text-xs text-red-700">Delete?</span>
                          <button
                            type="button"
                            disabled={busyId === extension.id}
                            onClick={() => void remove(extension)}
                            className="text-xs font-medium text-red-700 hover:underline disabled:opacity-50"
                          >
                            Confirm
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(null)}
                            className="text-xs text-slate-600 hover:underline"
                          >
                            Keep
                          </button>
                        </span>
                      ) : (
                        <span className="flex items-center gap-3">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingId(extension.id);
                              setConfirmDeleteId(null);
                            }}
                            className="text-xs text-sky-700 hover:underline"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setConfirmDeleteId(extension.id);
                              setEditingId(null);
                            }}
                            className="text-xs text-red-700 hover:underline"
                          >
                            Delete
                          </button>
                        </span>
                      )}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

interface ExtensionFormProps {
  courseId: string;
  projects: CodeProjectListItem[];
  roster: RosterEnrollment[];
  timeZone: string | null;
  onCancel: () => void;
  onSaved: () => Promise<void>;
}

function ExtensionForm({
  courseId,
  projects,
  roster,
  timeZone,
  onCancel,
  onSaved,
}: ExtensionFormProps) {
  const [projectId, setProjectId] = useState("");
  const [studentId, setStudentId] = useState("");
  const [extraAttempts, setExtraAttempts] = useState("");
  const [extendedDueAt, setExtendedDueAt] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const attempts = parseAttempts(extraAttempts);
  const attemptsInvalid = extraAttempts.trim() !== "" && attempts === null;
  const hasGrant = attempts !== null || extendedDueAt !== "";
  const studentOptions = roster.filter((r) => r.state === "active");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (attemptsInvalid) {
      setError("Enter a positive whole number of extra attempts.");
      return;
    }
    if (!studentId) {
      setError("Choose a student.");
      return;
    }
    if (!hasGrant) {
      setError("Provide extra attempts and/or an extended due date.");
      return;
    }
    const dueAt = parseInTimeZone(extendedDueAt, timeZone);
    if (extendedDueAt !== "" && dueAt === null) {
      setError("Enter a valid extended due date.");
      return;
    }
    const body: ProjectExtensionCreateBody = {
      project_id: Number(projectId),
      target_type: "learner",
      target_id: Number(studentId),
      extra_attempts: attempts,
      extended_due_at: dueAt,
    };
    setSubmitting(true);
    setError(null);
    try {
      await createProjectExtension(courseId, body);
      await onSaved();
    } catch (e) {
      setError(errorDetail(e, "Failed to create extension."));
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="New extension"
    >
      <h2 className="text-lg font-semibold">New extension</h2>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="ext-project" className="block text-sm font-medium">
            Code project
          </label>
          <select
            id="ext-project"
            required
            value={projectId}
            onChange={(e) => {
              setProjectId(e.target.value);
              setStudentId("");
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">Select a project…</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.assignment_name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="ext-student" className="block text-sm font-medium">
            Student
          </label>
          <select
            id="ext-student"
            required
            value={studentId}
            onChange={(e) => setStudentId(e.target.value)}
            disabled={!projectId}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">Select a student…</option>
            {studentOptions.map((r) => (
              <option key={r.id} value={r.id}>
                {r.student_name}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-slate-500">
            If this student belongs to a project group, the extension applies to the whole
            group; otherwise it applies to just this student.
          </p>
        </div>
        <div>
          <label htmlFor="ext-attempts" className="block text-sm font-medium">
            Extra attempts (optional)
          </label>
          <input
            id="ext-attempts"
            type="number"
            min={1}
            value={extraAttempts}
            onChange={(e) => setExtraAttempts(e.target.value)}
            placeholder="None"
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <p className="mt-1 text-xs text-slate-500">
            Added to the project attempt limit for this student/group only.
          </p>
        </div>
        <div>
          <label htmlFor="ext-due-at" className="block text-sm font-medium">
            Extended due date/time (optional)
          </label>
          <input
            id="ext-due-at"
            type="datetime-local"
            value={extendedDueAt}
            onChange={(e) => setExtendedDueAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <p className="mt-1 text-xs text-slate-500">
            Absolute deadline for this student/group; must be later than the project due date.
          </p>
        </div>
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={submitting || !projectId || !studentId || !hasGrant || attemptsInvalid}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Saving…" : "Create extension"}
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

interface ExtensionEditFormProps {
  courseId: string;
  extension: ProjectExtension;
  timeZone: string | null;
  onCancel: () => void;
  onSaved: () => Promise<void>;
}

function ExtensionEditForm({
  courseId,
  extension,
  timeZone,
  onCancel,
  onSaved,
}: ExtensionEditFormProps) {
  const [extraAttempts, setExtraAttempts] = useState(
    extension.extra_attempts === null ? "" : String(extension.extra_attempts),
  );
  const [extendedDueAt, setExtendedDueAt] = useState(
    extension.extended_due_at ? formatInTimeZone(extension.extended_due_at, timeZone) : "",
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const attempts = parseAttempts(extraAttempts);
  const attemptsInvalid = extraAttempts.trim() !== "" && attempts === null;
  const hasGrant = attempts !== null || extendedDueAt !== "";

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (attemptsInvalid) {
      setError("Enter a positive whole number of extra attempts.");
      return;
    }
    if (!hasGrant) {
      setError("Provide extra attempts and/or an extended due date.");
      return;
    }
    const dueAt = parseInTimeZone(extendedDueAt, timeZone);
    if (extendedDueAt !== "" && dueAt === null) {
      setError("Enter a valid extended due date.");
      return;
    }
    const body: ProjectExtensionUpdateBody = {
      extra_attempts: attempts,
      extended_due_at: dueAt,
    };
    setSubmitting(true);
    setError(null);
    try {
      await updateProjectExtension(courseId, extension.id, body);
      await onSaved();
    } catch (e) {
      setError(errorDetail(e, "Failed to update extension."));
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="mt-2 space-y-2">
      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : null}
      <div className="grid gap-2 sm:grid-cols-2">
        <input
          aria-label="Extra attempts"
          type="number"
          min={1}
          value={extraAttempts}
          onChange={(e) => setExtraAttempts(e.target.value)}
          placeholder="Extra attempts"
          className="rounded border border-slate-300 px-2 py-1 text-xs"
        />
        <input
          aria-label="Extended due date"
          type="datetime-local"
          value={extendedDueAt}
          onChange={(e) => setExtendedDueAt(e.target.value)}
          className="rounded border border-slate-300 px-2 py-1 text-xs"
        />
      </div>
      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={submitting || !hasGrant || attemptsInvalid}
          className="rounded bg-sky-700 px-2 py-1 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Saving…" : "Save"}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="text-xs text-slate-600 hover:underline"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
