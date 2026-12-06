import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  deleteCodeProject,
  getCodeProject,
  getCourse,
  getProjectVersion,
  listCodeLanguages,
  listProjectVersions,
  publishCodeProject,
  unpublishCodeProject,
  updateCodeProject,
  type CodeLanguage,
  type CodeProject,
  type ProjectVersion,
  type ProjectVersionDetail,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { MarkdownField } from "../components/MarkdownField";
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
import { ErrorState, LoadingState } from "../components/states";
import { getLanguageUi } from "../lib/languages";
import { formatInTimeZone, parseInTimeZone } from "../lib/timezone";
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
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [publishError, setPublishError] = useState<string | null>(null);
  const [confirmingPublish, setConfirmingPublish] = useState(false);
  const [confirmingUnpublish, setConfirmingUnpublish] = useState(false);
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

  async function run(
    action: () => Promise<CodeProject>,
    setSectionError: (e: string | null) => void,
  ): Promise<boolean> {
    setBusy(true);
    setSectionError(null);
    try {
      const doc = await action();
      setProject(doc);
      setVersions(await listProjectVersions(courseId!, pid));
      return true;
    } catch (e) {
      setSectionError(errorDetail(e, "Request failed."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  const revision = project.revision;

  async function handlePublish() {
    setConfirmingPublish(false);
    await run(() => publishCodeProject(courseId, pid, revision), setPublishError);
  }

  async function handleUnpublish() {
    setConfirmingUnpublish(false);
    await run(() => unpublishCodeProject(courseId, pid, revision), setPublishError);
  }

  async function handleDeleteProject() {
    setConfirmingDeleteProject(false);
    setBusy(true);
    try {
      await deleteCodeProject(courseId, pid, revision);
      window.location.assign(`/courses/${courseId}/code-projects`);
    } catch (e) {
      setPublishError(errorDetail(e, "Failed to delete project."));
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

  const totals = project.totals;
  const nextVersion = (versions[0]?.version ?? 0) + 1;

  return (
    <div className="space-y-8">
      <div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-2xl font-bold">Settings</h1>
              <HelpLink slug="code-projects-staff" />
            </div>
            <p className="text-sm text-slate-600">
              {project.state === "published" ? (
                <span className="text-emerald-700">
                  Published
                  {project.active_version ? ` — version ${project.active_version.version}` : ""}
                </span>
              ) : (
                <span className="text-slate-500">Draft — not accepting submissions</span>
              )}
              {" · "}
              LMS max {project.points_possible} pts
              {" · "}
              {getLanguageUi(project.language).label} project
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Link
              to={`/courses/${courseId}/code-projects/${pid}/submissions`}
              className="rounded bg-slate-700 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
            >
              Submissions &amp; review
            </Link>
            {project.state === "published" ? (
              confirmingUnpublish ? (
                <span className="flex items-center gap-2 text-sm">
                  <span className="text-amber-700">
                    Unpublish? Retained attempts keep their last published version.
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleUnpublish()}
                    className="font-medium text-amber-700 hover:underline"
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmingUnpublish(false)}
                    className="text-slate-600 hover:underline"
                  >
                    Cancel
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setConfirmingUnpublish(true)}
                  className="rounded border border-amber-600 px-3 py-1.5 text-sm font-medium text-amber-700 hover:bg-amber-50 disabled:opacity-50"
                >
                  Unpublish
                </button>
              )
            ) : confirmingPublish ? (
              <span className="flex items-center gap-2 text-sm">
                <span className="text-slate-700">
                  Publish version {nextVersion}? A new immutable snapshot is created and
                  every retained attempt is automatically regraded; manual scores carry
                  forward for unchanged criteria.
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handlePublish()}
                  className="font-medium text-sky-700 hover:underline"
                >
                  Confirm publish
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingPublish(false)}
                  className="text-slate-600 hover:underline"
                >
                  Cancel
                </button>
              </span>
            ) : (
              <button
                type="button"
                disabled={busy || totals.publish_blockers.length > 0}
                onClick={() => setConfirmingPublish(true)}
                title={
                  totals.publish_blockers.length > 0
                    ? totals.publish_blockers.join("; ")
                    : undefined
                }
                className="rounded bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
              >
                Publish version {nextVersion}
              </button>
            )}
          </div>
        </div>
        {publishError ? (
          <p role="alert" className="mt-2 text-sm text-red-700">
            {publishError}
          </p>
        ) : null}
      </div>

      <ProjectSettingsForm
        key={project.language}
        project={project}
        languages={languages}
        busy={busy}
        error={settingsError}
        timeZone={lmsTimeZone}
        onSave={(payload) =>
          run(() => updateCodeProject(courseId, pid, payload), setSettingsError)
        }
      />

      <section aria-labelledby="versions-heading" className="space-y-2">
        <h2 id="versions-heading" className="text-lg font-semibold">
          Published versions
        </h2>
        {versions.length === 0 ? (
          <p className="text-sm text-slate-500">No versions published yet.</p>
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
                    {new Date(version.published_at).toLocaleString()}
                  </span>
                  <span className="text-slate-500">
                    by {version.published_by_email ?? "unknown"}
                  </span>
                  <span className="font-mono text-xs text-slate-400">
                    {version.checksum.slice(0, 12)}…
                  </span>
                  {project.active_version?.id === version.id ? (
                    <span className="text-xs font-medium text-emerald-700">active</span>
                  ) : null}
                </button>
                {expandedVersion === version.id ? (
                  <div className="mt-2">
                    {versionDetail?.id === version.id ? (
                      <pre className="max-h-96 overflow-auto rounded bg-slate-50 p-3 text-xs">
                        {JSON.stringify(versionDetail.snapshot, null, 2)}
                      </pre>
                    ) : (
                      <p className="text-sm text-slate-500">Loading snapshot…</p>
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
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleDeleteProject()}
                className="rounded bg-red-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-800 disabled:opacity-50"
              >
                Confirm delete
              </button>
              <button
                type="button"
                onClick={() => setConfirmingDeleteProject(false)}
                className="text-sm text-slate-600 hover:underline"
              >
                Keep
              </button>
            </div>
          ) : (
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmingDeleteProject(true)}
              className="mt-2 rounded border border-red-300 px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
            >
              Delete project
            </button>
          )
        ) : (
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled
              title={project.delete_blocker ?? undefined}
              className="cursor-not-allowed rounded border border-red-300 px-3 py-1.5 text-sm font-medium text-red-300"
            >
              Delete project
            </button>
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
  error: string | null;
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
    expected_revision: number;
  }) => Promise<boolean>;
}

function ProjectSettingsForm({
  project,
  languages,
  busy,
  error,
  timeZone,
  onSave,
}: ProjectSettingsFormProps) {
  const [language, setLanguage] = useState(project.language);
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
  const [savedTick, setSavedTick] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  // Fields initialize from the loaded document and stay local afterwards:
  // a stale expected_revision returns 409 with input preserved rather than
  // silently discarding edits (PLAN.md §3 conflict rule).
  async function performSubmit() {
    setSavedTick(false);
    const limit = attemptLimit.trim() === "" ? null : Number(attemptLimit);
    const cooldownValue = cooldown.trim() === "" ? null : Number(cooldown);
    const maxSize = groupMaxSize.trim() === "" ? null : Number(groupMaxSize);
    if (
      (limit !== null && !Number.isFinite(limit)) ||
      (cooldownValue !== null && !Number.isFinite(cooldownValue)) ||
      (maxSize !== null && !Number.isFinite(maxSize))
    ) {
      // Surface locally instead of letting NaN serialize to null.
      setLocalError("Attempt limit, cooldown, and group size must be numbers.");
      return;
    }
    if (groupSubmissions && maxSize === null) {
      setLocalError("Group max size is required when group submissions are enabled.");
      return;
    }
    const windowPayload = assessmentWindowPayload(windowMode, windowDays);
    if (windowPayload === null) {
      setLocalError("Regrade window must be a whole number of days (0 or more).");
      return;
    }
    const languageChanged = language !== project.language;
    if (languageChanged && project.tests.length > 0 && !confirmingLanguage) {
      // Warn first: the save deletes every draft test (ADR 0105).
      setConfirmingLanguage(true);
      setLocalError(null);
      return;
    }
    setConfirmingLanguage(false);
    setLocalError(null);
    const langUi = getLanguageUi(language);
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
      language: languageChanged ? language : undefined,
      confirm_language_change: languageChanged ? true : undefined,
      expected_revision: project.revision,
    });
    if (ok) setSavedTick(true);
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
        {error || localError ? (
          <p role="alert" className="text-sm text-red-700 sm:col-span-2">
            {error ?? localError}
          </p>
        ) : null}
        {savedTick ? (
          <p role="status" className="text-sm text-emerald-700 sm:col-span-2">
            Settings saved.
          </p>
        ) : null}
        {confirmingLanguage ? (
          <div className="sm:col-span-2 flex flex-wrap items-center gap-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm">
            <span className="text-amber-900">
              Changing the language to {getLanguageUi(language).label} will delete all{" "}
              {project.tests.length} project test{project.tests.length === 1 ? "" : "s"} and
              reset required packages. Published versions keep their original language.
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={() => void performSubmit()}
              className="font-medium text-amber-800 hover:underline"
            >
              Change language and delete tests
            </button>
            <button
              type="button"
              onClick={() => setConfirmingLanguage(false)}
              className="text-slate-600 hover:underline"
            >
              Cancel
            </button>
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
              setSavedTick(false);
            }}
            className={inputClass}
          >
            {languageOptions(project.language, languages).map((l) => (
              <option key={l.name} value={l.name}>
                {l.label}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-slate-500">
            {project.can_change_language
              ? "Changing the language deletes all project tests and resets required packages."
              : (project.language_change_blocker ??
                "The language cannot be changed.")}
          </p>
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
              setSavedTick(false);
            }}
            className={inputClass}
          />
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
              setSavedTick(false);
            }}
            className={inputClass}
          />
        </div>
        <div>
          <label htmlFor="ps-limit" className={labelClass}>
            Attempt limit (blank = unlimited)
          </label>
          <input
            id="ps-limit"
            type="number"
            min={1}
            value={attemptLimit}
            onChange={(e) => {
              setAttemptLimit(e.target.value);
              setSavedTick(false);
            }}
            className={inputClass}
          />
        </div>
        <div>
          <label htmlFor="ps-cooldown" className={labelClass}>
            Cooldown between attempts (seconds, blank = none)
          </label>
          <input
            id="ps-cooldown"
            type="number"
            min={1}
            value={cooldown}
            onChange={(e) => {
              setCooldown(e.target.value);
              setSavedTick(false);
            }}
            className={inputClass}
          />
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
                setSavedTick(false);
              }}
              rows={8}
              placeholder="What should students know about this project?"
            />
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
                  setSavedTick(false);
                }}
                rows={3}
                className={`${inputClass} font-mono`}
              />
              <p className="mt-1 text-xs text-slate-500">
                Mandatory for every submission; students may add requirements on top unless
                disabled below. Package resolution against the approved index arrives with the
                runner phase.
              </p>
            </div>
            <label className="flex items-center gap-2 text-sm font-medium">
              <input
                type="checkbox"
                checked={allowStudentDeps}
                onChange={(e) => {
                  setAllowStudentDeps(e.target.checked);
                  setSavedTick(false);
                }}
              />
              Allow students to add dependencies
            </label>
            <p className="text-xs text-slate-500">
              When off, students cannot specify extra packages — neither in the submission
              form nor via a manifest file in their upload — and only the required packages
              above are installed.
            </p>
          </div>
        ) : null}
        <div className="sm:col-span-2 rounded border border-slate-200 p-3">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              checked={groupSubmissions}
              onChange={(e) => {
                setGroupSubmissions(e.target.checked);
                setSavedTick(false);
              }}
            />
            Group submissions
          </label>
          <p className="mt-1 text-xs text-slate-500">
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
                value={groupMaxSize}
                onChange={(e) => {
                  setGroupMaxSize(e.target.value);
                  setSavedTick(false);
                }}
                className={`${inputClass} mt-1 w-32`}
              />
            </div>
          ) : null}
        </div>
        <RegradeWindowFields
          idPrefix="project-regrade-window"
          mode={windowMode}
          days={windowDays}
          onModeChange={(mode) => {
            setWindowMode(mode);
            setSavedTick(false);
          }}
          onDaysChange={(value) => {
            setWindowDays(value);
            setSavedTick(false);
          }}
        />
        {dueAt ? (
          <div className="sm:col-span-2">
            <LateSubmissionSettings
              idPrefix="project-late"
              value={late}
              onChange={(next) => {
                setLate(next);
                setSavedTick(false);
              }}
                          />
          </div>
        ) : null}
        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            Save settings
          </button>
        </div>
      </form>
    </section>
  );
}
