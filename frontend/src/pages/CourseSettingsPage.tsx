import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getCourseSettings,
  updateCourseSettings,
  type CourseDetail,
  type CourseSettings,
  type CourseSettingsUpdate,
} from "../api/client";
import { notifyCourseRenamed } from "../lib/courseUpdates";
import {
  courseWindowPayload,
  RegradeWindowFields,
  windowModeFromCourse,
  type RegradeWindowMode,
} from "../components/RegradeWindowFields";
import { ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

const TERMS = [
  { value: "spring", label: "Spring" },
  { value: "summer", label: "Summer" },
  { value: "fall", label: "Fall" },
  { value: "winter", label: "Winter" },
] as const;

type TermValue = (typeof TERMS)[number]["value"];
type RubricScoringMode = CourseSettings["rubric_default_scoring_mode"];

const RUBRIC_SCORING_MODES: { value: RubricScoringMode; label: string }[] = [
  { value: "additive", label: "Additive" },
  { value: "deductive", label: "Deductive" },
  { value: "manual", label: "Manual" },
];

function rubricModeLabel(mode: RubricScoringMode): string {
  return RUBRIC_SCORING_MODES.find((m) => m.value === mode)?.label ?? mode;
}

function errorDetail(err: unknown): string {
  if (err instanceof ApiError) {
    const fieldMessages = Object.values(err.fieldErrors ?? {})
      .flat()
      .join(" ");
    return fieldMessages || err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

function lmsDefaultLabel(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "not provided";
  const text = String(value);
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
}

export function CourseSettingsPage() {
  usePageTitle("Course settings");
  const { courseId } = useParams<{ courseId: string }>();
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [settings, setSettings] = useState<CourseSettings | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [term, setTerm] = useState<TermValue | "">("");
  const [year, setYear] = useState("");
  const [anonymousGrading, setAnonymousGrading] = useState(false);
  const [regradeWindowMode, setRegradeWindowMode] =
    useState<RegradeWindowMode>("days");
  const [regradeWindowDays, setRegradeWindowDays] = useState("14");
  const [rubricScoringMode, setRubricScoringMode] =
    useState<RubricScoringMode>("additive");
  const [rubricAllowNegative, setRubricAllowNegative] = useState(false);
  const [rubricAllowOverMax, setRubricAllowOverMax] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savingGrading, setSavingGrading] = useState(false);
  const [savingRubricDefaults, setSavingRubricDefaults] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [gradingFormError, setGradingFormError] = useState<string | null>(null);
  const [rubricFormError, setRubricFormError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [gradingSaved, setGradingSaved] = useState(false);
  const [rubricSaved, setRubricSaved] = useState(false);
  const [confirmingReset, setConfirmingReset] = useState(false);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [courseDetail, courseSettings] = await Promise.all([
        getCourse(courseId),
        getCourseSettings(courseId),
      ]);
      setCourse(courseDetail);
      setSettings(courseSettings);
      setName(courseSettings.name);
      setDescription(courseSettings.description);
      setTerm((courseSettings.term as TermValue | null) ?? "");
      setYear(courseSettings.year === null ? "" : String(courseSettings.year));
      setAnonymousGrading(courseSettings.anonymous_grading);
      setRegradeWindowMode(windowModeFromCourse(courseSettings.regrade_request_window_unlimited));
      setRegradeWindowDays(String(courseSettings.regrade_request_window_days));
      setRubricScoringMode(courseSettings.rubric_default_scoring_mode);
      setRubricAllowNegative(courseSettings.rubric_default_allow_negative);
      setRubricAllowOverMax(courseSettings.rubric_default_allow_over_max);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load course settings.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Navigating between courses must not leak the previous course's
  // form state; a failed refresh keeps prior data but surfaces the error.
  const [prevCourseId, setPrevCourseId] = useState(courseId);
  if (prevCourseId !== courseId) {
    setPrevCourseId(courseId);
    setCourse(null);
    setSettings(null);
    setError(null);
    setName("");
    setDescription("");
    setTerm("");
    setYear("");
    setAnonymousGrading(false);
    setRegradeWindowMode("days");
    setRegradeWindowDays("14");
    setRubricScoringMode("additive");
    setRubricAllowNegative(false);
    setRubricAllowOverMax(false);
    setFormError(null);
    setGradingFormError(null);
    setRubricFormError(null);
    setSaved(false);
    setGradingSaved(false);
    setRubricSaved(false);
    setSaving(false);
    setSavingGrading(false);
    setSavingRubricDefaults(false);
    setConfirmingReset(false);
  }

  if (error && !settings) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!course || !settings) {
    return <LoadingState label="Loading course settings…" />;
  }

  const isInstructor = course.role === "instructor";

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || saving) return;
    setFormError(null);
    setSaved(false);
    const trimmedName = name.trim();
    if (!trimmedName) {
      setFormError("Course name is required.");
      return;
    }
    const trimmedYear = year.trim();
    let parsedYear: number | null = null;
    if (trimmedYear) {
      parsedYear = Number.parseInt(trimmedYear, 10);
      if (!Number.isInteger(parsedYear) || String(parsedYear) !== trimmedYear) {
        setFormError("Year must be a whole number.");
        return;
      }
    }
    const payload: CourseSettingsUpdate = {
      name: trimmedName,
      description,
      term: term === "" ? null : term,
      year: parsedYear,
    };
    setSaving(true);
    try {
      const updated = await updateCourseSettings(courseId, payload);
      setSettings(updated);
      setCourse((current) =>
        current ? { ...current, name: updated.name } : current,
      );
      setName(updated.name);
      setDescription(updated.description);
      setTerm((updated.term as TermValue | null) ?? "");
      setYear(updated.year === null ? "" : String(updated.year));
      setAnonymousGrading(updated.anonymous_grading);
      setRegradeWindowMode(windowModeFromCourse(updated.regrade_request_window_unlimited));
      setRegradeWindowDays(String(updated.regrade_request_window_days));
      notifyCourseRenamed(courseId, updated.name);
      setSaved(true);
    } catch (e) {
      setFormError(errorDetail(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveGrading(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || savingGrading) return;
    setGradingFormError(null);
    setGradingSaved(false);
    const regradeWindow = courseWindowPayload(
      regradeWindowMode === "unlimited" ? "unlimited" : "days",
      regradeWindowDays,
    );
    if (regradeWindow === null) {
      setGradingFormError(
        "Regrade request window must be a whole number of days (0 or more).",
      );
      return;
    }
    const payload: CourseSettingsUpdate = {
      anonymous_grading: anonymousGrading,
      ...regradeWindow,
    };
    setSavingGrading(true);
    try {
      const updated = await updateCourseSettings(courseId, payload);
      setSettings(updated);
      setAnonymousGrading(updated.anonymous_grading);
      setRegradeWindowMode(windowModeFromCourse(updated.regrade_request_window_unlimited));
      setRegradeWindowDays(String(updated.regrade_request_window_days));
      setGradingSaved(true);
    } catch (e) {
      setGradingFormError(errorDetail(e));
    } finally {
      setSavingGrading(false);
    }
  }

  async function handleSaveRubricDefaults(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || savingRubricDefaults) return;
    setRubricFormError(null);
    setRubricSaved(false);
    const payload: CourseSettingsUpdate = {
      rubric_default_scoring_mode: rubricScoringMode,
      rubric_default_allow_negative: rubricAllowNegative,
      rubric_default_allow_over_max: rubricAllowOverMax,
    };
    setSavingRubricDefaults(true);
    try {
      const updated = await updateCourseSettings(courseId, payload);
      setSettings(updated);
      setRubricScoringMode(updated.rubric_default_scoring_mode);
      setRubricAllowNegative(updated.rubric_default_allow_negative);
      setRubricAllowOverMax(updated.rubric_default_allow_over_max);
      setRubricSaved(true);
    } catch (e) {
      setRubricFormError(errorDetail(e));
    } finally {
      setSavingRubricDefaults(false);
    }
  }

  async function handleResetToLmsDefaults() {
    if (!courseId || !isInstructor || saving) return;
    setFormError(null);
    setSaved(false);
    setSaving(true);
    try {
      const updated = await updateCourseSettings(courseId, {
        name: null,
        description: null,
        term: null,
        year: null,
      });
      setSettings(updated);
      setCourse((current) =>
        current ? { ...current, name: updated.name } : current,
      );
      setName(updated.name);
      setDescription(updated.description);
      setTerm((updated.term as TermValue | null) ?? "");
      setYear(updated.year === null ? "" : String(updated.year));
      setAnonymousGrading(updated.anonymous_grading);
      setRegradeWindowMode(windowModeFromCourse(updated.regrade_request_window_unlimited));
      setRegradeWindowDays(String(updated.regrade_request_window_days));
      notifyCourseRenamed(courseId, updated.name);
      setSaved(true);
      setConfirmingReset(false);
    } catch (e) {
      setFormError(errorDetail(e));
    } finally {
      setSaving(false);
    }
  }

  function lmsHint(
    field: "name" | "description" | "term" | "year",
    value: string | number | null,
  ): string {
    const label =
      field === "term"
        ? (TERMS.find((t) => t.value === value)?.label ?? value)
        : value;
    return `LMS default: ${lmsDefaultLabel(label)}`;
  }

  return (
    <div className="space-y-6">

      {error ? (
        <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}

      <section aria-labelledby="course-settings-heading" className="space-y-4">
        <div>
          <h2 id="course-settings-heading" className="text-lg font-semibold">
            Course details
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            These values are shown across CornMark. Fields default to what
            the LMS provides; instructors can override any of them. Use
            “Reset to LMS defaults” to return every field to the provider
            value.
          </p>
        </div>

        {isInstructor ? (
          <form
            className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-4"
            onSubmit={(event) => void handleSave(event)}
          >
            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">Course name</span>
                <input
                  type="text"
                  maxLength={255}
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                    setSaved(false);
                  }}
                  className="w-full rounded border border-slate-300 px-3 py-2"
                />
              </label>
              <span className="mt-1 block text-xs text-slate-500">
                {lmsHint("name", settings.lms_name)}
              </span>
            </div>

            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">Description</span>
                <textarea
                  value={description}
                  onChange={(e) => {
                    setDescription(e.target.value);
                    setSaved(false);
                  }}
                  rows={4}
                  className="w-full rounded border border-slate-300 px-3 py-2"
                />
              </label>
              <span className="mt-1 block text-xs text-slate-500">
                {lmsHint("description", settings.lms_description)}
              </span>
            </div>

            <div className="flex flex-wrap gap-4">
              <div>
                <label className="text-sm">
                  <span className="mb-1 block text-slate-600">Term</span>
                  <select
                    value={term}
                    onChange={(e) => {
                      setTerm(e.target.value as TermValue | "");
                      setSaved(false);
                    }}
                    className="rounded border border-slate-300 px-3 py-2"
                  >
                    <option value="">
                      {settings.lms_term ? "LMS default" : "Not set"}
                    </option>
                    {TERMS.map((t) => (
                      <option key={t.value} value={t.value}>
                        {t.label}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="mt-1 block text-xs text-slate-500">
                  {lmsHint("term", settings.lms_term)}
                </span>
              </div>

              <div>
                <label className="text-sm">
                  <span className="mb-1 block text-slate-600">Year</span>
                  <input
                    type="number"
                    min={1900}
                    max={2100}
                    step={1}
                    value={year}
                    onChange={(e) => {
                      setYear(e.target.value);
                      setSaved(false);
                    }}
                    className="w-28 rounded border border-slate-300 px-3 py-2"
                  />
                </label>
                <span className="mt-1 block text-xs text-slate-500">
                  {lmsHint("year", settings.lms_year)}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-3">
              <button
                type="submit"
                disabled={saving}
                className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
              >
                {saving ? "Saving…" : "Save settings"}
              </button>
              {confirmingReset ? (
                <span className="flex items-center gap-2 text-sm">
                  <span className="text-amber-700">Reset all overrides?</span>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void handleResetToLmsDefaults()}
                    className="font-medium text-red-700 hover:underline disabled:opacity-50"
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmingReset(false)}
                    className="text-slate-600 hover:underline"
                  >
                    Keep
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => setConfirmingReset(true)}
                  className="rounded px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  Reset to LMS defaults
                </button>
              )}
              {saved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Settings saved.
                </p>
              ) : null}
            </div>
            {formError ? (
              <p role="alert" className="text-sm font-medium text-red-700">
                {formError}
              </p>
            ) : null}
          </form>
        ) : (
          <dl className="max-w-2xl space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
            <div>
              <dt className="text-slate-600">Name</dt>
              <dd className="font-medium">{settings.name}</dd>
            </div>
            <div>
              <dt className="text-slate-600">Description</dt>
              <dd className="whitespace-pre-wrap">
                {settings.description || "—"}
              </dd>
            </div>
            <div className="flex gap-8">
              <div>
                <dt className="text-slate-600">Term</dt>
                <dd className="font-medium">
                  {settings.term
                    ? (TERMS.find((t) => t.value === settings.term)?.label ??
                      settings.term)
                    : "—"}
                </dd>
              </div>
              <div>
                <dt className="text-slate-600">Year</dt>
                <dd className="font-medium">{settings.year ?? "—"}</dd>
              </div>
            </div>
            <p className="text-xs text-slate-500">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>

      <section aria-labelledby="grading-settings-heading" className="space-y-4">
        <div>
          <h2 id="grading-settings-heading" className="text-lg font-semibold">
            Grading settings
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            These CornMark settings control how grading appears to staff and
            how long learners can request regrades. They are not affected by
            LMS defaults.
          </p>
        </div>

        {isInstructor ? (
          <form
            className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-4"
            onSubmit={(event) => void handleSaveGrading(event)}
          >
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                checked={anonymousGrading}
                onChange={(e) => {
                  setAnonymousGrading(e.target.checked);
                  setGradingSaved(false);
                }}
                className="mt-0.5"
              />
              <span>
                <span className="font-medium">Anonymous grading</span>
                <span className="mt-0.5 block text-xs text-slate-500">
                  Staff see each student's random identifier instead of
                  their name. Students always see real names.
                </span>
              </span>
            </label>

            <RegradeWindowFields
              idPrefix="course-regrade-window"
              mode={regradeWindowMode}
              days={regradeWindowDays}
              allowInherit={false}
              inheritDescription="Counts whole days after grades are published."
              onModeChange={(mode) => {
                setRegradeWindowMode(mode === "inherit" ? "days" : mode);
                setGradingSaved(false);
              }}
              onDaysChange={(value) => {
                setRegradeWindowDays(value);
                setGradingSaved(false);
              }}
            />

            <div className="flex items-center gap-3">
              <button
                type="submit"
                disabled={savingGrading}
                className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
              >
                {savingGrading ? "Saving…" : "Save grading settings"}
              </button>
              {gradingSaved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Grading settings saved.
                </p>
              ) : null}
            </div>
            {gradingFormError ? (
              <p role="alert" className="text-sm font-medium text-red-700">
                {gradingFormError}
              </p>
            ) : null}
          </form>
        ) : (
          <dl className="max-w-2xl space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
            <div>
              <dt className="text-slate-600">Anonymous grading</dt>
              <dd className="font-medium">
                {settings.anonymous_grading ? "On" : "Off"}
              </dd>
            </div>
            <div>
              <dt className="text-slate-600">Regrade request window</dt>
              <dd className="font-medium">
                {settings.regrade_request_window_unlimited
                  ? "Unlimited"
                  : settings.regrade_request_window_days === 0
                    ? "Disabled"
                    : `${settings.regrade_request_window_days} day${settings.regrade_request_window_days === 1 ? "" : "s"}`}{" "}
                after grade release
              </dd>
            </div>
            <p className="text-xs text-slate-500">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>

      <section aria-labelledby="rubric-defaults-heading" className="space-y-4">
        <div>
          <h2 id="rubric-defaults-heading" className="text-lg font-semibold">
            Rubric defaults
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            New leaf questions in this course's outlines start with these
            rubric settings. Existing questions keep their own configuration.
          </p>
        </div>

        {isInstructor ? (
          <form
            className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-4"
            onSubmit={(event) => void handleSaveRubricDefaults(event)}
          >
            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">Scoring method</span>
                <select
                  value={rubricScoringMode}
                  onChange={(e) => {
                    setRubricScoringMode(e.target.value as RubricScoringMode);
                    setRubricSaved(false);
                  }}
                  className="rounded border border-slate-300 px-3 py-2"
                >
                  {RUBRIC_SCORING_MODES.map((mode) => (
                    <option key={mode.value} value={mode.value}>
                      {mode.label}
                    </option>
                  ))}
                </select>
              </label>
              <span className="mt-1 block text-xs text-slate-500">
                Manual leaves still need a base score on the question before
                the outline can be published.
              </span>
            </div>

            <div className="flex flex-wrap gap-4">
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={rubricAllowNegative}
                  onChange={(e) => {
                    setRubricAllowNegative(e.target.checked);
                    setRubricSaved(false);
                  }}
                  className="mt-0.5"
                />
                <span>
                  <span className="font-medium">Allow negative</span>
                  <span className="mt-0.5 block text-xs text-slate-500">
                    New leaves may score below zero.
                  </span>
                </span>
              </label>
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={rubricAllowOverMax}
                  onChange={(e) => {
                    setRubricAllowOverMax(e.target.checked);
                    setRubricSaved(false);
                  }}
                  className="mt-0.5"
                />
                <span>
                  <span className="font-medium">Allow over max</span>
                  <span className="mt-0.5 block text-xs text-slate-500">
                    New leaves may score above their point maximum.
                  </span>
                </span>
              </label>
            </div>

            <div className="flex items-center gap-3">
              <button
                type="submit"
                disabled={savingRubricDefaults}
                className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
              >
                {savingRubricDefaults ? "Saving…" : "Save rubric defaults"}
              </button>
              {rubricSaved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Rubric defaults saved.
                </p>
              ) : null}
            </div>
            {rubricFormError ? (
              <p role="alert" className="text-sm font-medium text-red-700">
                {rubricFormError}
              </p>
            ) : null}
          </form>
        ) : (
          <dl className="max-w-2xl space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
            <div className="flex flex-wrap gap-8">
              <div>
                <dt className="text-slate-600">Scoring method</dt>
                <dd className="font-medium">
                  {rubricModeLabel(settings.rubric_default_scoring_mode)}
                </dd>
              </div>
              <div>
                <dt className="text-slate-600">Allow negative</dt>
                <dd className="font-medium">
                  {settings.rubric_default_allow_negative ? "On" : "Off"}
                </dd>
              </div>
              <div>
                <dt className="text-slate-600">Allow over max</dt>
                <dd className="font-medium">
                  {settings.rubric_default_allow_over_max ? "On" : "Off"}
                </dd>
              </div>
            </div>
            <p className="text-xs text-slate-500">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>
    </div>
  );
}
