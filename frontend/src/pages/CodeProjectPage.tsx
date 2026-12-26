import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  deleteCodeProject,
  getCodeProject,
  getCourse,
  getProjectVersion,
  listCodeLanguages,
  listProjectVersions,
  updateCodeProject,
  type CodeLanguage,
  type CodeProject,
  type ProjectVersion,
  type ProjectVersionDetail,
} from "../api/client";
import { MarkdownField } from "../components/MarkdownField";
import { MaxPointsField } from "../components/MaxPointsField";
import { pointsPossibleValidationError } from "../components/LocalAssignmentFields";
import { ProjectPublishControls } from "../components/ProjectPublishControls";
import { StatusText } from "../components/StatusText";
import {
  assessmentWindowPayload,
  RegradeWindowFields,
  windowModeFromAssessment,
  type RegradeWindowMode,
} from "../components/RegradeWindowFields";
import {
  LateSubmissionSettings,
  lateFormFromDocument,
  latePayloadFromForm,
  type LateSubmissionFormValue,
} from "../components/LateSubmissionSettings";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { HelpLink } from "../components/HelpLink";
import { ErrorState, InlineError, InlineLoading, LoadingState } from "../components/states";
import { getLanguageUi } from "../lib/languages";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { useSavedFeedback } from "../lib/useSavedFeedback";
import { Button } from "../components/Button";
import { formatPoints } from "../lib/points";
import { ScrollablePre } from "../components/ScrollRegion";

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

function toDateTimeLocal(iso: string | null, timeZone?: string | null): string {
  return iso ? formatInTimeZone(iso, timeZone) : "";
}

function cooldownSeconds(duration: string | null): string {
  if (!duration) return "";
  // DRF serializes DurationField via str(timedelta): "H:MM:SS[.ffffff]",
  // "D day(s), H:MM:SS", etc. Normalize to total seconds for the input.
  const cleaned = duration.replace(/days?,?/g, " ").trim();
  const parts = cleaned.split(/[:\s]+/).filter(Boolean).map(Number);
  if (parts.length === 0 || parts.some((n) => Number.isNaN(n))) return "";
  if (parts.length === 3) {
    return String(Math.round(parts[0] * 3600 + parts[1] * 60 + parts[2]));
  }
  if (parts.length === 4) {
    return String(
      Math.round(parts[0] * 86400 + parts[1] * 3600 + parts[2] * 60 + parts[3]),
    );
  }
  return "";
}

const inputClass = "mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm";
const labelClass = "block text-sm font-medium";

/** Enabled languages plus the project's current one when it has since
 * been disabled — the select must still display the stored value. */
function languageOptions(
  current: string,
  languages: CodeLanguage[],
): { name: string; label: string }[] {
  const options = languages.map((l) => ({ name: l.name, label: l.label }));
  if (!options.some((l) => l.name === current)) {
    options.unshift({ name: current, label: getLanguageUi(current).label });
  }
  return options;
}

export function CodeProjectPage() {
  usePageTitle("Code project");
  const { courseId: courseIdParam, projectId } = useParams<{
    courseId: string;
    projectId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(projectId ?? "");

  const [project, setProject] = useState<CodeProject | null>(null);
  const [languages, setLanguages] = useState<CodeLanguage[]>([]);
  const [versions, setVersions] = useState<ProjectVersion[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmingDeleteProject, setConfirmingDeleteProject] = useState(false);
  const [expandedVersion, setExpandedVersion] = useState<number | null>(null);
  const [versionDetail, setVersionDetail] = useState<ProjectVersionDetail | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [p, v, c, langs] = await Promise.all([
        getCodeProject(courseId, pid),
        listProjectVersions(courseId, pid),
        getCourse(courseId),
        listCodeLanguages(courseId),
      ]);
      setProject(p);
      setVersions(v);
      setLanguages(langs);
      setLmsTimeZone(c.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load project."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !project) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!project) {
    return <LoadingState label="Loading project…" />;
  }
  if (!courseId) return null;

  const revision = project.revision;

  async function handleDeleteProject() {
    setConfirmingDeleteProject(false);
    setBusy(true);
    try {
      await deleteCodeProject(courseId, pid, revision);
      window.location.assign(`/courses/${courseId}/code-projects`);
    } catch (e) {
      setActionError(errorDetail(e, "Failed to delete project."));
      setBusy(false);
      // A submission may have landed since load — refetch so
      // ``can_delete`` disables the button with its reason instead of
      // 409ing again.
      void load();
    }
  }

  async function toggleVersion(version: ProjectVersion) {
    if (expandedVersion === version.id) {
      setExpandedVersion(null);
      setVersionDetail(null);
      return;
    }
    setExpandedVersion(version.id);
    setVersionDetail(null);
    try {
      setVersionDetail(await getProjectVersion(courseId, pid, version.id));
    } catch {
      setVersionDetail(null);
    }
  }

  const nextVersion = (versions[0]?.version ?? 0) + 1;

  return (
    <div className="space-y-8">
      <div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-bold">Settings</h1>
              <HelpLink {...STAFF_HELP.projectSettings} />
            </div>
            <p className="text-sm text-slate-600">
              {project.state === "published" ? (
                <StatusText as="span" className="text-emerald-700">
                  Published
                  {project.active_version ? ` — version ${project.active_version.version}` : ""}
                </StatusText>
              ) : (
                <StatusText as="span" className="text-slate-600">Draft — not accepting submissions</StatusText>
              )}
              {" · "}
              {project.lms_linked ? "LMS max" : "Max points"} {formatPoints(project.points_possible)}
              {" · "}
              {getLanguageUi(project.language).label} project
            </p>
          </div>
          <ProjectPublishControls
            courseId={courseId}
            projectId={pid}
            project={project}
            nextVersion={nextVersion}
            busy={busy}
            onBusyChange={setBusy}
            onProjectChange={async (doc) => {
              setProject(doc);
              setVersions(await listProjectVersions(courseId, pid));
            }}
          />
        </div>
        {actionError ? (
          <InlineError className="mt-2">{actionError}</InlineError>
        ) : null}
      </div>

      <ProjectSettingsForm
        key={project.language}
        project={project}
        languages={languages}
        busy={busy}
        timeZone={lmsTimeZone}
        onSave={async (payload) => {
          setBusy(true);
          try {
            const doc = await updateCodeProject(courseId, pid, payload);
            setProject(doc);
            setVersions(await listProjectVersions(courseId, pid));
            return true;
          } finally {
            setBusy(false);
          }
        }}
      />

      <section aria-labelledby="versions-heading" className="space-y-2">
        <h2 id="versions-heading" className="text-lg font-semibold">
          Published versions
        </h2>
        {versions.length === 0 ? (
          <p className="text-sm text-slate-600">No versions published yet.</p>
        ) : (
          <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
            {versions.map((version) => (
              <li key={version.id} className="px-3 py-2">
                <button
                  type="button"
                  onClick={() => void toggleVersion(version)}
                  className="flex w-full flex-wrap items-center gap-3 text-left text-sm"
                  aria-expanded={expandedVersion === version.id}
                >
                  <span className="font-medium">v{version.version}</span>
                  <span className="text-slate-600">
                    {formatDateTimeInTimeZone(version.published_at, lmsTimeZone)}
                  </span>
                  <span className="text-slate-600">
                    by {version.published_by_email ?? "unknown"}
                  </span>
                  <span className="font-mono text-xs text-slate-600">
                    {version.checksum.slice(0, 12)}…
                  </span>
                  {project.active_version?.id === version.id ? (
                    <span className="text-xs font-medium text-emerald-700">active</span>
                  ) : null}
                </button>
                {expandedVersion === version.id ? (
                  <div className="mt-2">
                    {versionDetail?.id === version.id ? (
                      <ScrollablePre
                        label="Version snapshot JSON"
                        className="max-h-96 overflow-auto rounded bg-slate-50 p-3 text-xs"
                      >
                        {JSON.stringify(versionDetail.snapshot, null, 2)}
                      </ScrollablePre>
                    ) : (
                      <InlineLoading as="p" label="Loading snapshot…" />
                    )}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section
        aria-labelledby="danger-heading"
        className="rounded-lg border border-red-200 bg-red-50 p-4"
      >
        <h2 id="danger-heading" className="text-sm font-semibold text-red-800">
          Danger zone
        </h2>
        {project.can_delete ? (
          confirmingDeleteProject ? (
            <div className="mt-2 flex items-center gap-3">
              <span className="text-sm text-red-800">
                Delete this project and its published versions? This cannot be
                undone.
              </span>
              <Button
                variant="danger"
                size="md"
                type="button"
                disabled={busy}
                onClick={() => void handleDeleteProject()}
              >
                Confirm delete
              </Button>
              <Button variant="subtle" size="sm"
                type="button"
                onClick={() => setConfirmingDeleteProject(false)}
              >
                Keep
              </Button>
            </div>
          ) : (
            <Button variant="secondary" size="md" className="mt-2 border-red-300 text-red-700 hover:bg-red-100"
              disabled={busy}
              onClick={() => setConfirmingDeleteProject(true)}
            >
              Delete project
            </Button>
          )
        ) : (
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Button
              variant="secondary"
              size="md"
              className="cursor-not-allowed border-red-300 text-red-300"
              disabled
            >
              Delete project
            </Button>
            <span className="text-sm text-slate-700">
              {project.delete_blocker ?? "This project cannot be deleted."}
            </span>
          </div>
        )}
      </section>
    </div>
  );
}

interface ProjectSettingsFormProps {
  project: CodeProject;
  languages: CodeLanguage[];
  busy: boolean;
  timeZone: string | null;
  onSave: (payload: {
    open_at: string | null;
    due_at: string | null;
    attempt_limit: number | null;
    cooldown: string | null;
    required_packages: string[];
    allow_student_dependencies: boolean;
    description: string;
    group_submissions: boolean;
    group_max_size: number | null;
    regrade_request_window_days: number | null;
    regrade_request_window_unlimited: boolean;
    language?: string;
    confirm_language_change?: boolean;
    allow_late_submissions: boolean;
    late_cutoff_at: string | null;
    late_penalty: Record<string, unknown>;
    points_possible?: string;
    expected_revision: number;
  }) => Promise<boolean>;
}


const PROJECT_SETTINGS_FIELD_TARGETS = {
  language: { id: "ps-language", label: "Language" },
  points_possible: { id: "ps-points-possible", label: "Max points" },
  open_at: { id: "ps-open", label: "Opens at" },
  due_at: { id: "ps-due", label: "Due at" },
  attempt_limit: { id: "ps-limit", label: "Attempt limit" },
  cooldown: { id: "ps-cooldown", label: "Cooldown between attempts" },
  description: { id: "ps-description", label: "Description" },
  required_packages: { id: "ps-packages", label: "Required packages" },
  allow_student_dependencies: {
    id: "ps-allow-student-dependencies",
    label: "Allow students to add dependencies",
  },
  group_submissions: { id: "ps-group-submissions", label: "Group submissions" },
  group_max_size: { id: "ps-group-max", label: "Max group size" },
  regrade_request_window_days: {
    id: "project-regrade-window-days",
    label: "Days after grade release",
  },
  regrade_request_window_unlimited: {
    id: "project-regrade-window-mode",
    label: "Regrade request window",
  },
  late_cutoff_at: { id: "project-late-late-cutoff", label: "Late submission cutoff" },
  late_penalty: { id: "project-late-late-penalty", label: "Late submission penalty" },
} satisfies FieldErrorTargets;

function ProjectSettingsForm({
  project,
  languages,
  busy,
  timeZone,
  onSave,
}: ProjectSettingsFormProps) {
  const [language, setLanguage] = useState(project.language);
  const [maxPoints, setMaxPoints] = useState(project.points_possible);
  const [confirmingLanguage, setConfirmingLanguage] = useState(false);
  const [openAt, setOpenAt] = useState(toDateTimeLocal(project.open_at, timeZone));
  const [dueAt, setDueAt] = useState(toDateTimeLocal(project.due_at, timeZone));
  const [attemptLimit, setAttemptLimit] = useState(
    project.attempt_limit === null ? "" : String(project.attempt_limit),
  );
  const [cooldown, setCooldown] = useState(cooldownSeconds(project.cooldown));
  const [packages, setPackages] = useState(project.required_packages.join("\n"));
  const [allowStudentDeps, setAllowStudentDeps] = useState(
    project.allow_student_dependencies,
  );
  const [description, setDescription] = useState(project.description);
  const [groupSubmissions, setGroupSubmissions] = useState(project.group_submissions);
  const [groupMaxSize, setGroupMaxSize] = useState(
    project.group_max_size === null ? "" : String(project.group_max_size),
  );
  const [windowMode, setWindowMode] = useState<RegradeWindowMode>(() =>
    windowModeFromAssessment(
      project.regrade_request_window_days,
      project.regrade_request_window_unlimited,
    ),
  );
  const [windowDays, setWindowDays] = useState(
    project.regrade_request_window_days === null
      ? ""
      : String(project.regrade_request_window_days),
  );
  const [late, setLate] = useState<LateSubmissionFormValue>(() =>
    lateFormFromDocument(project, timeZone),
  );
  const formValues = [
    language,
    maxPoints,
    openAt,
    dueAt,
    attemptLimit,
    cooldown,
    packages,
    allowStudentDeps,
    description,
    groupSubmissions,
    groupMaxSize,
    windowMode,
    windowDays,
    late,
  ];
  const savedFeedback = useSavedFeedback(formValues);
  const {
    fieldErrors,
    formError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Request failed.");

  // Fields initialize from the loaded document and stay local afterwards:
  // a stale expected_revision returns 409 with input preserved rather than
  // silently discarding edits (PLAN.md §3 conflict rule).
  async function performSubmit() {
    const limit = attemptLimit.trim() === "" ? null : Number(attemptLimit);
    const cooldownValue = cooldown.trim() === "" ? null : Number(cooldown);
    const maxSize = groupMaxSize.trim() === "" ? null : Number(groupMaxSize);
    // Surface locally instead of letting NaN serialize to null.
    if (limit !== null && (!Number.isFinite(limit) || !Number.isInteger(limit) || limit < 1)) {
      setLocalFieldError("attempt_limit", "Enter a positive whole-number attempt limit.");
      return;
    }
    if (cooldownValue !== null && (!Number.isFinite(cooldownValue) || !Number.isInteger(cooldownValue) || cooldownValue < 1)) {
      setLocalFieldError("cooldown", "Enter a positive whole-number cooldown in seconds.");
      return;
    }
    if (maxSize !== null && (!Number.isFinite(maxSize) || !Number.isInteger(maxSize) || maxSize < 2)) {
      setLocalFieldError("group_max_size", "Enter a whole-number maximum group size of at least 2.");
      return;
    }
    if (groupSubmissions && maxSize === null) {
      setLocalFieldError("group_max_size", "Enter a whole-number maximum group size of at least 2.");
      return;
    }
    if (!project.lms_linked) {
      const pointsError = pointsPossibleValidationError(maxPoints);
      if (pointsError) {
        setLocalFieldError("points_possible", pointsError);
        return;
      }
    }
    const windowPayload = assessmentWindowPayload(windowMode, windowDays);
    if (windowPayload === null) {
      setLocalFieldError(
        "regrade_request_window_days",
        "Enter a whole number of days (0 or more).",
      );
      return;
    }
    const languageChanged = language !== project.language;
    if (languageChanged && project.tests.length > 0 && !confirmingLanguage) {
      // Warn first: the save deletes every draft test (ADR 0105).
      setConfirmingLanguage(true);
      clearErrors();
      return;
    }
    setConfirmingLanguage(false);
    clearErrors();
    const langUi = getLanguageUi(language);
    savedFeedback.reset();
    try {
      const ok = await onSave({
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        attempt_limit: limit,
        cooldown: cooldownValue === null ? null : cooldown.trim(),
        required_packages: langUi.supportsDependencies
          ? packages
              .split("\n")
              .map((line) => line.trim())
              .filter((line) => line.length > 0)
          : [],
        allow_student_dependencies: allowStudentDeps,
        description,
        group_submissions: groupSubmissions,
        group_max_size: groupSubmissions ? maxSize : null,
        ...windowPayload,
        ...latePayloadFromForm(late, timeZone),
        ...(project.lms_linked ? {} : { points_possible: maxPoints.trim() }),
        language: languageChanged ? language : undefined,
        confirm_language_change: languageChanged ? true : undefined,
        expected_revision: project.revision,
      });
      if (ok) savedFeedback.markSaved(formValues);
    } catch (e) {
      applyApiError(e, PROJECT_SETTINGS_FIELD_TARGETS, "Request failed.");
    }
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    await performSubmit();
  }

  return (
    <section aria-labelledby="settings-heading" className="space-y-3">
      <h2 id="settings-heading" className="text-lg font-semibold">
        Project settings
      </h2>
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="grid gap-4 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-2"
      >
        <div className="sm:col-span-2">
          <FieldErrorSummary errors={fieldErrors} targets={PROJECT_SETTINGS_FIELD_TARGETS} />
          <FormError message={formError} className="mt-3 text-sm text-red-700" />
        </div>
        {savedFeedback.saved ? (
          <StatusText className="text-sm text-emerald-700 sm:col-span-2">
            Settings saved.
          </StatusText>
        ) : null}
        {confirmingLanguage ? (
          <div className="sm:col-span-2 flex flex-wrap items-center gap-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm">
            <span className="text-amber-900">
              Changing the language to {getLanguageUi(language).label} will delete all{" "}
              {project.tests.length} project test{project.tests.length === 1 ? "" : "s"} and
              reset required packages. Published versions keep their original language.
            </span>
            <Button variant="textDanger" size="sm"
              type="button"
              disabled={busy}
              onClick={() => void performSubmit()}
            >
              Change language and delete tests
            </Button>
            <Button variant="subtle" size="sm"
              type="button"
              onClick={() => setConfirmingLanguage(false)}
            >
              Cancel
            </Button>
          </div>
        ) : null}
        <div>
          <label htmlFor="ps-language" className={labelClass}>
            Language
          </label>
          <select
            id="ps-language"
            value={language}
            disabled={!project.can_change_language}
            onChange={(e) => {
              setLanguage(e.target.value);
              // Dependency manifests are language-specific; don't carry
              // the old language's requirements into the new one.
              setPackages("");
              setConfirmingLanguage(false);
              clearFieldError("language");
            }}
            {...fieldErrorProps("ps-language", fieldErrors.language)}
            className={inputClass}
          >
            {languageOptions(project.language, languages).map((l) => (
              <option key={l.name} value={l.name}>
                {l.label}
              </option>
            ))}
          </select>
          <FieldErrors id="ps-language" messages={fieldErrors.language} />
          <p className="mt-1 text-xs text-slate-600">
            {project.can_change_language
              ? "Changing the language deletes all project tests and resets required packages."
              : (project.language_change_blocker ??
                "The language cannot be changed.")}
          </p>
        </div>
        <div>
          <MaxPointsField
            id="ps-points-possible"
            value={maxPoints}
            onChange={(value) => {
              setMaxPoints(value);
              clearFieldError("points_possible");
            }}
            lmsLinked={project.lms_linked}
            editable
            errors={fieldErrors.points_possible}
          />
        </div>
        <div>
          <label htmlFor="ps-open" className={labelClass}>
            Opens at
          </label>
          <input
            id="ps-open"
            type="datetime-local"
            value={openAt}
            onChange={(e) => {
              setOpenAt(e.target.value);
              clearFieldError("open_at");
            }}
            {...fieldErrorProps("ps-open", fieldErrors.open_at)}
            className={inputClass}
          />
          <FieldErrors id="ps-open" messages={fieldErrors.open_at} />
        </div>
        <div>
          <label htmlFor="ps-due" className={labelClass}>
            Due at
          </label>
          <input
            id="ps-due"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => {
              setDueAt(e.target.value);
              clearFieldError("due_at");
            }}
            {...fieldErrorProps("ps-due", fieldErrors.due_at)}
            className={inputClass}
          />
          <FieldErrors id="ps-due" messages={fieldErrors.due_at} />
        </div>
        <div>
          <label htmlFor="ps-limit" className={labelClass}>
            Attempt limit (blank = unlimited)
          </label>
          <input
            id="ps-limit"
            type="number"
            min={1}
            step={1}
            value={attemptLimit}
            onChange={(e) => {
              setAttemptLimit(e.target.value);
              clearFieldError("attempt_limit");
            }}
            {...fieldErrorProps("ps-limit", fieldErrors.attempt_limit)}
            className={inputClass}
          />
          <FieldErrors id="ps-limit" messages={fieldErrors.attempt_limit} />
        </div>
        <div>
          <label htmlFor="ps-cooldown" className={labelClass}>
            Cooldown between attempts (seconds, blank = none)
          </label>
          <input
            id="ps-cooldown"
            type="number"
            min={1}
            step={1}
            value={cooldown}
            onChange={(e) => {
              setCooldown(e.target.value);
              clearFieldError("cooldown");
            }}
            {...fieldErrorProps("ps-cooldown", fieldErrors.cooldown)}
            className={inputClass}
          />
          <FieldErrors id="ps-cooldown" messages={fieldErrors.cooldown} />
        </div>
        <div className="sm:col-span-2">
          <label htmlFor="ps-description" className={labelClass}>
            Description (Markdown, shown to students)
          </label>
          <div className="mt-1">
            <MarkdownField
              id="ps-description"
              value={description}
              onChange={(v) => {
                setDescription(v);
                clearFieldError("description");
              }}
              ariaInvalid={Boolean(fieldErrors.description?.length)}
              ariaDescribedby={fieldErrors.description?.length ? "ps-description-error" : undefined}
              rows={8}
              placeholder="What should students know about this project?"
            />
            <FieldErrors id="ps-description" messages={fieldErrors.description} />
          </div>
        </div>
        {getLanguageUi(language).supportsDependencies ? (
          <div className="sm:col-span-2 space-y-3">
            <div>
              <label htmlFor="ps-packages" className={labelClass}>
                Required packages (one per line)
              </label>
              <textarea
                id="ps-packages"
                value={packages}
                onChange={(e) => {
                  setPackages(e.target.value);
                  clearFieldError("required_packages");
                }}
                {...fieldErrorProps("ps-packages", fieldErrors.required_packages)}
                rows={3}
                className={`${inputClass} font-mono`}
              />
              <FieldErrors id="ps-packages" messages={fieldErrors.required_packages} />
              <p className="mt-1 text-xs text-slate-600">
                Mandatory for every submission; students may add requirements on top unless
                disabled below. Package resolution against the approved index arrives with the
                runner phase.
              </p>
            </div>
            <label className="flex items-center gap-2 text-sm font-medium">
              <input
                id="ps-allow-student-dependencies"
                type="checkbox"
                checked={allowStudentDeps}
                onChange={(e) => {
                  setAllowStudentDeps(e.target.checked);
                  clearFieldError("allow_student_dependencies");
                }}
                {...fieldErrorProps("ps-allow-student-dependencies", fieldErrors.allow_student_dependencies)}
              />
              Allow students to add dependencies
            </label>
            <FieldErrors id="ps-allow-student-dependencies" messages={fieldErrors.allow_student_dependencies} />
            <p className="text-xs text-slate-600">
              When off, students cannot specify extra packages — neither in the submission
              form nor via a manifest file in their upload — and only the required packages
              above are installed.
            </p>
          </div>
        ) : null}
        <div className="sm:col-span-2 rounded border border-slate-200 p-3">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              id="ps-group-submissions"
              type="checkbox"
              checked={groupSubmissions}
              onChange={(e) => {
                setGroupSubmissions(e.target.checked);
                clearFieldError("group_submissions");
              }}
              {...fieldErrorProps("ps-group-submissions", fieldErrors.group_submissions)}
            />
            Group submissions
          </label>
          <FieldErrors id="ps-group-submissions" messages={fieldErrors.group_submissions} />
          <p className="mt-1 text-xs text-slate-600">
            Students can form groups of up to the max size; a group submits once and every
            member sees the shared attempts. Attempt limits and cooldowns apply per group.
          </p>
          {groupSubmissions ? (
            <div className="mt-2">
              <label htmlFor="ps-group-max" className={labelClass}>
                Max group size
              </label>
              <input
                id="ps-group-max"
                type="number"
                min={2}
                step={1}
                value={groupMaxSize}
                onChange={(e) => {
                  setGroupMaxSize(e.target.value);
                  clearFieldError("group_max_size");
                }}
                {...fieldErrorProps("ps-group-max", fieldErrors.group_max_size)}
                className={`${inputClass} mt-1 w-32`}
              />
              <FieldErrors id="ps-group-max" messages={fieldErrors.group_max_size} />
            </div>
          ) : null}
        </div>
        <RegradeWindowFields
          idPrefix="project-regrade-window"
          mode={windowMode}
          days={windowDays}
          onModeChange={(mode) => {
            setWindowMode(mode);
            clearFieldError("regrade_request_window_unlimited");
          }}
          onDaysChange={(value) => {
            setWindowDays(value);
            clearFieldError("regrade_request_window_days");
          }}
          modeErrors={fieldErrors.regrade_request_window_unlimited}
          daysErrors={fieldErrors.regrade_request_window_days}
        />
        {dueAt ? (
          <div className="sm:col-span-2">
            <LateSubmissionSettings
              idPrefix="project-late"
              value={late}
              onChange={(next) => {
                setLate(next);
                clearFieldError("late_cutoff_at");
                clearFieldError("late_penalty");
              }}
              cutoffErrors={fieldErrors.late_cutoff_at}
              penaltyErrors={fieldErrors.late_penalty}
            />
          </div>
        ) : null}
        <div className="sm:col-span-2">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={busy}
          >
            Save settings
          </Button>
        </div>
      </form>
    </section>
  );
}
