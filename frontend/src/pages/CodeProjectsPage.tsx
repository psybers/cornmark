import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createCodeProject,
  createLocalAssignment,
  getCourse,
  listAllAssignments,
  listAllCourses,
  listCodeLanguages,
  listCodeProjectSyncPrompts,
  listCodeProjects,
  type Assignment,
  type CodeLanguage,
  type CodeProjectListItem,
  type SyncPrompt,
  type ExportableAssessment,
} from "../api/client";
import {
  isNewLocalAssignment,
  localAssignmentFieldErrors,
  localAssignmentPayload,
  LocalAssignmentFields,
  NEW_LOCAL_ASSIGNMENT,
} from "../components/LocalAssignmentFields";
import { InlineRouterLink } from "../components/InlineLink";
import { PageHeader, PageState } from "../components/PageHeader";
import { PhaseLink } from "../components/PhaseLink";
import { DuplicateProjectDialog } from "../components/DuplicateProjectDialog";
import { CoursePackageExportDialog } from "../components/CoursePackageDialogs";
import { DuplicateAction } from "../components/DuplicateAction";
import { StatusBadge } from "../components/StatusBadge";
import { SubmissionProgress } from "../components/SubmissionProgress";
import { SyncPromptsPanel } from "../components/SyncPromptsPanel";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { getLanguageUi } from "../lib/languages";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ModalDialog } from "../components/ModalDialog";
import { formatPoints } from "../lib/points";
import { type DuplicationCourseRow } from "../lib/duplication";
import { ScrollRegion } from "../components/ScrollRegion";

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
  const [courses, setCourses] = useState<DuplicationCourseRow[] | null>(null);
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
  const [exportRef, setExportRef] = useState<ExportableAssessment[] | null>(null);
  const initialAssignmentId = searchParams.get("assignment") ?? undefined;

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, p, a, langs, prompts, courseRows] = await Promise.all([
        getCourse(courseId),
        listCodeProjects(courseId),
        listAllAssignments(courseId),
        listCodeLanguages(courseId),
        listCodeProjectSyncPrompts(courseId),
        listAllCourses(),
      ]);
      setProjects(p);
      setCourses(courseRows);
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
    return (
      <PageState title="Code projects">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!projects) {
    return (
      <PageState title="Code projects">
        <LoadingState label="Loading code projects…" />
      </PageState>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Code projects"
        description="Instructors and TAs can configure tests, criteria, and publishing."
        actions={
          isStaff ? (
            <>
              <DuplicateAction onClick={() => setShowDuplicate(true)} />
              <Button variant="primary" size="lg"
                onClick={() => setShowCreate(true)}
              >
                New code project
              </Button>
            </>
          ) : null
        }
      />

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
        <InlineError>{error}</InlineError>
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

      {exportRef && courseId ? (
        <CoursePackageExportDialog
          courseId={courseId}
          initialRefs={exportRef}
          onClose={() => setExportRef(null)}
        />
      ) : null}

      {showDuplicate && courseId ? (
        <DuplicateProjectDialog
          currentCourseId={courseId}
          courses={courses ?? []}
          onCancel={() => setShowDuplicate(false)}
          onImported={load}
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
              ? "Create a project to link an LMS assignment to CornMark test authoring."
              : "No code projects have been configured for this course."
          }
        />
      ) : (
        <ScrollRegion label="Code projects table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Code Project
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Points
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Open / Due
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Actions
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Submissions
                </th>
              </tr>
            </thead>
            <tbody>
              {projects.map((p) => (
                <tr key={p.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2">
                    <InlineRouterLink
                      to={`/courses/${courseId}/code-projects/${p.id}`}
                    >
                      {p.assignment_name}
                    </InlineRouterLink>
                    <ProjectStateCell project={p} />
                  </td>
                  <td className="px-3 py-2">{formatPoints(p.points_possible)}</td>
                  <td className="px-3 py-2 text-slate-600">
                    {p.open_at ? formatDateTimeInTimeZone(p.open_at, lmsTimeZone) : "—"}
                    {" / "}
                    {p.due_at ? formatDateTimeInTimeZone(p.due_at, lmsTimeZone) : "—"}
                  </td>
                  <td className="px-3 py-2">
                    <span className="flex gap-3">
                      <PhaseLink to={`/courses/${courseId}/code-projects/${p.id}/tests`}>
                        Tests
                      </PhaseLink>
                      {role === "instructor" ? (
                        <Button
                          variant="text"
                          size="sm"
                          onClick={() => setExportRef([{
                            kind: "code_project",
                            id: Number(p.id),
                            assignment_id: Number(p.assignment_id),
                            name: p.assignment_name,
                            points_possible: p.points_possible,
                          }])}
                        >
                          Export
                        </Button>
                      ) : null}
                      <PhaseLink to={`/courses/${courseId}/code-projects/${p.id}/submissions`}>
                        Submissions
                      </PhaseLink>
                      <PhaseLink to={`/courses/${courseId}/code-projects/${p.id}/grading`}>
                        Grading
                      </PhaseLink>
                      <PhaseLink to={`/courses/${courseId}/code-projects/${p.id}/review`}>
                        Review
                      </PhaseLink>
                    </span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    <SubmissionProgress
                      submitted={p.submitted_count}
                      enrolled={p.enrolled_count}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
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


const CREATE_PROJECT_FIELD_TARGETS = {
  assignment_id: { id: "cp-assignment", label: "Assignment" },
  name: { id: "cp-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "cp-new-assignment-points", label: "Points possible" },
  language: { id: "cp-language", label: "Language" },
  open_at: { id: "cp-open-at", label: "Opens at" },
  due_at: { id: "cp-due-at", label: "Due at" },
  attempt_limit: { id: "cp-attempt-limit", label: "Attempt limit" },
  cooldown: { id: "cp-cooldown", label: "Cooldown between attempts" },
  required_packages: { id: "cp-packages", label: "Required packages" },
  allow_student_dependencies: {
    id: "cp-allow-student-dependencies",
    label: "Allow students to add dependencies",
  },
} satisfies FieldErrorTargets;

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
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to create project.");
  const packagesPlaceholder = languages.find((l) => l.name === language)
    ?.required_packages_placeholder;
  const supportsDependencies = getLanguageUi(language).supportsDependencies;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    setSubmitting(true);
    const limit = attemptLimit.trim() === "" ? null : Number(attemptLimit);
    const cooldown = cooldownSeconds.trim() === "" ? null : Number(cooldownSeconds);
    if (limit !== null && (!Number.isFinite(limit) || !Number.isInteger(limit) || limit < 1)) {
      setLocalFieldError("attempt_limit", "Enter a positive whole-number attempt limit.");
      setSubmitting(false);
      return;
    }
    if (cooldown !== null && (!Number.isFinite(cooldown) || !Number.isInteger(cooldown) || cooldown < 1)) {
      setLocalFieldError("cooldown", "Enter a positive whole-number cooldown in seconds.");
      setSubmitting(false);
      return;
    }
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
      applyApiError(e, CREATE_PROJECT_FIELD_TARGETS, "Failed to create project.");
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      ariaLabelledBy="create-project-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4"
      >
        <h2 id="create-project-title" className="text-lg font-semibold">New code project</h2>
        <FieldErrorSummary errors={fieldErrors} targets={CREATE_PROJECT_FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="cp-language" className="block text-sm font-medium">
              Language
            </label>
            <select
              id="cp-language"
              required
              value={language}
              onChange={(e) => {
                setLanguage(e.target.value);
                clearFieldError("language");
              }}
              {...fieldErrorProps("cp-language", fieldErrors.language)}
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
            <FieldErrors id="cp-language" messages={fieldErrors.language} />
            <p className="mt-1 text-xs text-slate-600">
              Can be changed later until the project has submissions.
            </p>
            {languages.length === 0 ? (
              <InlineError size="xs" className="mt-1">
                No code-project languages are currently enabled.
              </InlineError>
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
                clearFieldError("assignment_id");
                const selected = assignments.find((a) => a.id === e.target.value);
                // Prefill the project window from the LMS assignment's
                // availability dates, shown in the course timezone like
                // LMS; leave fields untouched when unset.
                if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
                if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
              }}
              {...fieldErrorProps("cp-assignment", fieldErrors.assignment_id)}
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
                      ? "already a direct-upload assignment"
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
            <FieldErrors id="cp-assignment" messages={fieldErrors.assignment_id} />
            <p className="mt-1 text-xs text-slate-600">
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
          <div>
            <label htmlFor="cp-open-at" className="block text-sm font-medium">
              Opens at (optional)
            </label>
            <input
              id="cp-open-at"
              type="datetime-local"
              value={openAt}
              onChange={(e) => {
                setOpenAt(e.target.value);
                clearFieldError("open_at");
              }}
              {...fieldErrorProps("cp-open-at", fieldErrors.open_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="cp-open-at" messages={fieldErrors.open_at} />
          </div>
          <div>
            <label htmlFor="cp-due-at" className="block text-sm font-medium">
              Due at (optional)
            </label>
            <input
              id="cp-due-at"
              type="datetime-local"
              value={dueAt}
              onChange={(e) => {
                setDueAt(e.target.value);
                clearFieldError("due_at");
              }}
              {...fieldErrorProps("cp-due-at", fieldErrors.due_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="cp-due-at" messages={fieldErrors.due_at} />
          </div>
          <div>
            <label htmlFor="cp-attempt-limit" className="block text-sm font-medium">
              Attempt limit
            </label>
            <input
              id="cp-attempt-limit"
              type="number"
              min={1}
              step={1}
              value={attemptLimit}
              onChange={(e) => {
                setAttemptLimit(e.target.value);
                clearFieldError("attempt_limit");
              }}
              {...fieldErrorProps("cp-attempt-limit", fieldErrors.attempt_limit)}
              placeholder="Unlimited"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="cp-attempt-limit" messages={fieldErrors.attempt_limit} />
          </div>
          <div>
            <label htmlFor="cp-cooldown" className="block text-sm font-medium">
              Cooldown between attempts (seconds, optional)
            </label>
            <input
              id="cp-cooldown"
              type="number"
              min={1}
              step={1}
              value={cooldownSeconds}
              onChange={(e) => {
                setCooldownSeconds(e.target.value);
                clearFieldError("cooldown");
              }}
              {...fieldErrorProps("cp-cooldown", fieldErrors.cooldown)}
              placeholder="None"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="cp-cooldown" messages={fieldErrors.cooldown} />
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
                  onChange={(e) => {
                    setPackages(e.target.value);
                    clearFieldError("required_packages");
                  }}
                  {...fieldErrorProps("cp-packages", fieldErrors.required_packages)}
                  rows={3}
                  placeholder={packagesPlaceholder}
                  className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 font-mono text-sm"
                />
                <FieldErrors id="cp-packages" messages={fieldErrors.required_packages} />
                <p className="mt-1 text-xs text-slate-600">
                  Instructor-mandated packages every submission must satisfy; student requirements may
                  only add to these.
                </p>
              </div>
              <label className="flex items-center gap-2 text-sm font-medium">
                <input
                  id="cp-allow-student-dependencies"
                  type="checkbox"
                  checked={allowStudentDeps}
                  onChange={(e) => {
                    setAllowStudentDeps(e.target.checked);
                    clearFieldError("allow_student_dependencies");
                  }}
                  {...fieldErrorProps("cp-allow-student-dependencies", fieldErrors.allow_student_dependencies)}
                />
                Allow students to add dependencies
              </label>
              <FieldErrors id="cp-allow-student-dependencies" messages={fieldErrors.allow_student_dependencies} />
            </div>
          ) : null}
        </div>
        <div className="flex gap-2">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={submitting || !language || !assignmentId || languages.length === 0}
          >
            {submitting ? "Creating…" : "Create project"}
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

export { toDateTimeLocal };
