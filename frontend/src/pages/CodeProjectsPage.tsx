import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createCodeProject,
  createLocalAssignment,
  getCourse,
  listAllAssignments,
  listCodeLanguages,
  listCodeProjectSyncPrompts,
  listCodeProjects,
  type Assignment,
  type CodeLanguage,
  type CodeProjectListItem,
  type SyncPrompt,
} from "../api/client";
import {
  isNewLocalAssignment,
  localAssignmentError,
  localAssignmentPayload,
  LocalAssignmentFields,
  NEW_LOCAL_ASSIGNMENT,
} from "../components/LocalAssignmentFields";
import { DuplicateProjectDialog } from "../components/DuplicateProjectDialog";
import { StatusBadge } from "../components/StatusBadge";
import { SubmissionProgress } from "../components/SubmissionProgress";
import { SyncPromptsPanel } from "../components/SyncPromptsPanel";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { getLanguageUi } from "../lib/languages";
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

function toDateTimeLocal(iso: string | null): string {
  return iso ? formatInTimeZone(iso) : "";
}

function ProjectStateCell({ project }: { project: CodeProjectListItem }) {
  const ds = deriveDisplayState(
    project.state === "published",
    project.open_at,
    project.due_at,
  );
  const label =
    ds === "published"
      ? `Published${project.active_version ? ` (v${project.active_version.version})` : ""}`
      : displayStateLabel(ds);
  return <StatusBadge state={ds} className="ml-2">{label}</StatusBadge>;
}

export function CodeProjectsPage() {
  usePageTitle("Code projects");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [projects, setProjects] = useState<CodeProjectListItem[] | null>(null);
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [syncPrompts, setSyncPrompts] = useState<SyncPrompt[]>([]);
  const [role, setRole] = useState<string | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [canCreateLocal, setCanCreateLocal] = useState(false);
  const [hasLms, setHasLms] = useState(true);
  const [languages, setLanguages] = useState<CodeLanguage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [searchParams] = useSearchParams();
  const [showCreate, setShowCreate] = useState(
    () => searchParams.get("new") === "1",
  );
  const [showDuplicate, setShowDuplicate] = useState(false);
  const initialAssignmentId = searchParams.get("assignment") ?? undefined;

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, p, a, langs, prompts] = await Promise.all([
        getCourse(courseId),
        listCodeProjects(courseId),
        listAllAssignments(courseId),
        listCodeLanguages(courseId),
        listCodeProjectSyncPrompts(courseId),
      ]);
      setProjects(p);
      setAssignments(a);
      setLanguages(langs);
      setSyncPrompts(prompts);
      setRole(course.role);
      setLmsTimeZone(course.lms_time_zone ?? null);
      setCanCreateLocal(
        course.role === "instructor" &&
          (course.lms_provider === "lti" || !course.has_lms),
      );
      setHasLms(course.has_lms);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load code projects."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const isStaff = role === "instructor" || role === "ta";
  const linkedAssignmentIds = new Set(projects?.map((p) => p.assignment_id) ?? []);

  if (error && !projects) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!projects) {
    return <LoadingState label="Loading code projects…" />;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-600">
          Code projects linked to existing LMS assignments. Instructors and TAs can
          configure tests, criteria, and publishing.
        </p>
        {isStaff && !showCreate && !showDuplicate ? (
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(true)}
              className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
            >
              New project
            </button>
            <button
              type="button"
              onClick={() => setShowDuplicate(true)}
              className="rounded border border-sky-700 px-4 py-2 text-sm font-medium text-sky-700 hover:bg-sky-50"
            >
              Duplicate
            </button>
          </div>
        ) : null}
      </div>

      {isStaff && syncPrompts.length > 0 && courseId ? (
        <SyncPromptsPanel
          courseId={courseId}
          timeZone={lmsTimeZone}
          prompts={syncPrompts}
          onResolved={(promptId) => {
            setSyncPrompts((prev) => prev.filter((p) => p.id !== promptId));
            // Accepting a date changes project settings — refresh the
            // table's Open/Due column.
            void load();
          }}
        />
      ) : null}

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {showCreate && isStaff && courseId ? (
        <CreateProjectForm
          courseId={courseId}
          assignments={assignments}
          languages={languages}
          linkedAssignmentIds={linkedAssignmentIds}
          timeZone={lmsTimeZone}
          canCreateLocal={canCreateLocal}
          hasLms={hasLms}
          initialAssignmentId={initialAssignmentId}
          onCancel={() => setShowCreate(false)}
          onCreated={(project) => {
            setShowCreate(false);
            void navigate(`/courses/${courseId}/code-projects/${project.id}`);
          }}
        />
      ) : null}

      {showDuplicate && courseId ? (
        <DuplicateProjectDialog
          currentCourseId={courseId}
          onCancel={() => setShowDuplicate(false)}
          onDuplicated={(project, targetCourseId) => {
            setShowDuplicate(false);
            void navigate(`/courses/${targetCourseId}/code-projects/${project.id}`);
          }}
        />
      ) : null}

      {projects.length === 0 ? (
        <EmptyState
          title="No code projects yet"
          description={
            isStaff
              ? "Create a project to link a LMS assignment to CornMark test authoring."
              : "No code projects have been configured for this course."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Assignment
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Points
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Open / Due
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Attempts
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Submissions
                </th>
              </tr>
            </thead>
            <tbody>
              {projects.map((p) => (
                <tr key={p.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-3">
                    <Link
                      to={`/courses/${courseId}/code-projects/${p.id}`}
                      className="text-sky-700 hover:underline"
                    >
                      {p.assignment_name}
                    </Link>
                    <ProjectStateCell project={p} />
                  </td>
                  <td className="px-4 py-3">{p.points_possible}</td>
                  <td className="px-4 py-3 text-slate-600">
                    {p.open_at ? formatDateTimeInTimeZone(p.open_at, lmsTimeZone) : "—"}
                    {" / "}
                    {p.due_at ? formatDateTimeInTimeZone(p.due_at, lmsTimeZone) : "—"}
                  </td>
                  <td className="px-4 py-3">
                    {p.attempt_limit === null ? "Unlimited" : p.attempt_limit}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <SubmissionProgress
                      submitted={p.submitted_count}
                      enrolled={p.enrolled_count}
                    />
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

interface CreateProjectFormProps {
  courseId: string;
  assignments: Assignment[];
  languages: CodeLanguage[];
  linkedAssignmentIds: Set<number>;
  timeZone: string | null;
  canCreateLocal: boolean;
  hasLms: boolean;
  initialAssignmentId?: string;
  onCancel: () => void;
  onCreated: (project: { id: number }) => void;
}

function CreateProjectForm({
  courseId,
  assignments,
  languages,
  linkedAssignmentIds,
  timeZone,
  canCreateLocal,
  hasLms,
  initialAssignmentId,
  onCancel,
  onCreated,
}: CreateProjectFormProps) {
  const candidate = assignments.find((a) => a.id === initialAssignmentId);
  // Only preselect an assignment whose option would be enabled; a mapped
  // assignment must not submit into a guaranteed backend conflict.
  const initial =
    candidate &&
    !linkedAssignmentIds.has(Number(candidate.id)) &&
    !candidate.has_template &&
    !candidate.has_pdf_assignment &&
    !candidate.has_quiz
      ? candidate
      : undefined;
  const [assignmentId, setAssignmentId] = useState(
    initial?.id ?? (canCreateLocal && !hasLms ? NEW_LOCAL_ASSIGNMENT : ""),
  );
  const [language, setLanguage] = useState("");
  const [openAt, setOpenAt] = useState(() =>
    initial?.unlock_at ? formatInTimeZone(initial.unlock_at, timeZone) : "",
  );
  const [dueAt, setDueAt] = useState(() =>
    initial?.due_at ? formatInTimeZone(initial.due_at, timeZone) : "",
  );
  const [attemptLimit, setAttemptLimit] = useState("");
  const [cooldownSeconds, setCooldownSeconds] = useState("");
  const [packages, setPackages] = useState("");
  const [allowStudentDeps, setAllowStudentDeps] = useState(false);
  const [newName, setNewName] = useState("");
  const [newPoints, setNewPoints] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const packagesPlaceholder = languages.find((l) => l.name === language)
    ?.required_packages_placeholder;
  const supportsDependencies = getLanguageUi(language).supportsDependencies;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    const limit = attemptLimit.trim() === "" ? null : Number(attemptLimit);
    const cooldown = cooldownSeconds.trim() === "" ? null : Number(cooldownSeconds);
    if ((limit !== null && !Number.isFinite(limit)) || (cooldown !== null && !Number.isFinite(cooldown))) {
      setError("Attempt limit and cooldown must be numbers.");
      setSubmitting(false);
      return;
    }
    try {
      let resolvedAssignmentId = assignmentId;
      if (isNewLocalAssignment(assignmentId)) {
        const fieldError = localAssignmentError(newName, newPoints);
        if (fieldError) {
          setError(fieldError);
          setSubmitting(false);
          return;
        }
        const created = await createLocalAssignment(
          courseId,
          localAssignmentPayload(newName, newPoints),
        );
        resolvedAssignmentId = created.id;
      }
      const project = await createCodeProject(courseId, {
        assignment_id: Number(resolvedAssignmentId),
        language: language || undefined,
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        attempt_limit: limit,
        // DurationField accepts a plain seconds count.
        cooldown: cooldown === null ? null : String(cooldown),
        required_packages: supportsDependencies
          ? packages
              .split("\n")
              .map((line) => line.trim())
              .filter((line) => line.length > 0)
          : [],
        allow_student_dependencies: allowStudentDeps,
      });
      onCreated(project);
    } catch (e) {
      setError(errorDetail(e, "Failed to create project."));
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="New code project"
    >
      <h2 className="text-lg font-semibold">New code project</h2>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="cp-language" className="block text-sm font-medium">
            Language
          </label>
          <select
            id="cp-language"
            required
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="" disabled>
              Select a language…
            </option>
            {languages.map((l) => (
              <option key={l.name} value={l.name}>
                {l.label}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-slate-500">
            Can be changed later until the project has submissions.
          </p>
          {languages.length === 0 ? (
            <p role="alert" className="mt-1 text-xs text-red-700">
              No code-project languages are currently enabled.
            </p>
          ) : null}
        </div>
        <div>
          <label htmlFor="cp-assignment" className="block text-sm font-medium">
            {hasLms ? "LMS assignment" : "Assignment"}
          </label>
          <select
            id="cp-assignment"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              const selected = assignments.find((a) => a.id === e.target.value);
              // Prefill the project window from the LMS assignment's
              // availability dates, shown in the course timezone like
              // LMS; leave fields untouched when unset.
              if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
              if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">Select an assignment…</option>
            {canCreateLocal ? (
              <option value={NEW_LOCAL_ASSIGNMENT}>
                + New CornMark assignment…
              </option>
            ) : null}
            {assignments.map((a) => {
              const linked = linkedAssignmentIds.has(Number(a.id));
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
            {hasLms
              ? canCreateLocal
                ? "Projects link to an existing LMS assignment or a new CornMark assignment. An assignment worth 0 points cannot be published with scored tests. LMS dates are shown in the course timezone."
                : "Projects link to an existing LMS assignment; CornMark never creates assignments. An assignment worth 0 points cannot be published with scored tests. LMS dates are shown in the course timezone."
              : "Projects link to a CornMark assignment. An assignment worth 0 points cannot be published with scored tests. Dates are shown in the course timezone."}
          </p>
          {isNewLocalAssignment(assignmentId) ? (
            <div className="mt-3">
              <LocalAssignmentFields
                idPrefix="cp-new-assignment"
                name={newName}
                points={newPoints}
                onNameChange={setNewName}
                onPointsChange={setNewPoints}
              />
            </div>
          ) : null}
        </div>
        <div>
          <label htmlFor="cp-open-at" className="block text-sm font-medium">
            Opens at (optional)
          </label>
          <input
            id="cp-open-at"
            type="datetime-local"
            value={openAt}
            onChange={(e) => setOpenAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="cp-due-at" className="block text-sm font-medium">
            Due at (optional)
          </label>
          <input
            id="cp-due-at"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => setDueAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="cp-attempt-limit" className="block text-sm font-medium">
            Attempt limit
          </label>
          <input
            id="cp-attempt-limit"
            type="number"
            min={1}
            value={attemptLimit}
            onChange={(e) => setAttemptLimit(e.target.value)}
            placeholder="Unlimited"
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="cp-cooldown" className="block text-sm font-medium">
            Cooldown between attempts (seconds, optional)
          </label>
          <input
            id="cp-cooldown"
            type="number"
            min={1}
            value={cooldownSeconds}
            onChange={(e) => setCooldownSeconds(e.target.value)}
            placeholder="None"
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        {supportsDependencies ? (
          <div className="space-y-2">
            <div>
              <label htmlFor="cp-packages" className="block text-sm font-medium">
                Required packages (one per line, optional)
              </label>
              <textarea
                id="cp-packages"
                value={packages}
                onChange={(e) => setPackages(e.target.value)}
                rows={3}
                placeholder={packagesPlaceholder}
                className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 font-mono text-sm"
              />
              <p className="mt-1 text-xs text-slate-500">
                Instructor-mandated packages every submission must satisfy; student requirements may
                only add to these.
              </p>
            </div>
            <label className="flex items-center gap-2 text-sm font-medium">
              <input
                type="checkbox"
                checked={allowStudentDeps}
                onChange={(e) => setAllowStudentDeps(e.target.checked)}
              />
              Allow students to add dependencies
            </label>
          </div>
        ) : null}
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={submitting || !language || !assignmentId || languages.length === 0}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Creating…" : "Create project"}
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

export { toDateTimeLocal };
