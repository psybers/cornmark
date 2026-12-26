import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { useParams } from "react-router";

import {
  getCourse,
  getCourseSettings,
  updateCourseSettings,
  type CourseDetail,
  type CourseSettings,
  type CourseSettingsUpdate,
} from "../api/client";
import { notifyCourseRenamed } from "../lib/courseUpdates";
import { HelpLink } from "../components/HelpLink";
import { STAFF_HELP } from "../lib/helpTargets";
import {
  courseWindowPayload,
  RegradeWindowFields,
  windowModeFromCourse,
  type RegradeWindowMode,
} from "../components/RegradeWindowFields";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { PageState } from "../components/PageHeader";
import { ErrorState, InlineError, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";
import { useSavedFeedback } from "../lib/useSavedFeedback";
import { Button } from "../components/Button";

const TERMS = [
  { value: "spring", label: "Spring" },
  { value: "summer", label: "Summer" },
  { value: "fall", label: "Fall" },
  { value: "winter", label: "Winter" },
] as const;

type TermValue = (typeof TERMS)[number]["value"];
type RubricScoringMode = CourseSettings["rubric_default_scoring_mode"];
type GradingSetupPolicy = CourseSettings["grading_setup_edit_policy"];
type StaffActionPolicy = CourseSettings["grade_release_policy"];

const SETTINGS_SECTIONS = [
  { id: "course", label: "Course" },
  { id: "permissions", label: "Permissions" },
  { id: "grading", label: "Grading" },
  { id: "rubric-defaults", label: "Rubric defaults" },
] as const;

type SettingsSection = (typeof SETTINGS_SECTIONS)[number]["id"];

const GRADING_SETUP_POLICIES: { value: GradingSetupPolicy; label: string }[] = [
  { value: "instructors_only", label: "Instructors only" },
  { value: "all_staff", label: "All staff (instructors and TAs)" },
];

function gradingSetupPolicyLabel(policy: GradingSetupPolicy): string {
  return GRADING_SETUP_POLICIES.find((p) => p.value === policy)?.label ?? policy;
}

const STAFF_ACTION_POLICIES: { value: StaffActionPolicy; label: string }[] = [
  { value: "instructors_only", label: "Instructors only" },
  { value: "all_staff", label: "All staff (instructors and TAs)" },
];

function staffActionPolicyLabel(policy: StaffActionPolicy): string {
  return STAFF_ACTION_POLICIES.find((p) => p.value === policy)?.label ?? policy;
}

const RUBRIC_SCORING_MODES: { value: RubricScoringMode; label: string }[] = [
  { value: "additive", label: "Additive" },
  { value: "deductive", label: "Deductive" },
  { value: "manual", label: "Manual" },
];

function rubricModeLabel(mode: RubricScoringMode): string {
  return RUBRIC_SCORING_MODES.find((m) => m.value === mode)?.label ?? mode;
}

function lmsDefaultLabel(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "not provided";
  const text = String(value);
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
}


const COURSE_DETAIL_FIELD_TARGETS = {
  name: { id: "course-settings-name", label: "Course name" },
  description: { id: "course-settings-description", label: "Description" },
  term: { id: "course-settings-term", label: "Term" },
  year: { id: "course-settings-year", label: "Year" },
} satisfies FieldErrorTargets;

const GRADING_FIELD_TARGETS = {
  anonymous_grading: { id: "course-anonymous-grading", label: "Anonymous grading" },
  regrade_request_window_days: {
    id: "course-regrade-window-days",
    label: "Days after grade release",
  },
  regrade_request_window_unlimited: {
    id: "course-regrade-window-mode",
    label: "Regrade request window",
  },
} satisfies FieldErrorTargets;

const PERMISSION_FIELD_TARGETS = {
  grading_setup_edit_policy: {
    id: "course-grading-setup-edit-policy",
    label: "Outline and rubric editing",
  },
  grade_release_policy: {
    id: "course-grade-release-policy",
    label: "Grade release",
  },
  grade_export_policy: {
    id: "course-grade-export-policy",
    label: "LMS grade export",
  },
  extension_management_policy: {
    id: "course-extension-management-policy",
    label: "Extension management",
  },
  roster_update_policy: {
    id: "course-roster-update-policy",
    label: "Learner roster updates",
  },
} satisfies FieldErrorTargets;

interface StaffActionPolicyFieldProps {
  id: string;
  label: string;
  description: string;
  value: StaffActionPolicy;
  error?: string[];
  onChange: (value: StaffActionPolicy) => void;
}

function StaffActionPolicyField({
  id,
  label,
  description,
  value,
  error,
  onChange,
}: StaffActionPolicyFieldProps) {
  return (
    <div>
      <label className="block text-sm" htmlFor={id}>
        <span className="mb-1 block text-slate-600">{label}</span>
        <select
          id={id}
          value={value}
          onChange={(event) => onChange(event.target.value as StaffActionPolicy)}
          {...fieldErrorProps(id, error, `${id}-description`)}
          className="rounded border border-slate-300 px-3 py-2"
        >
          {STAFF_ACTION_POLICIES.map((policy) => (
            <option key={policy.value} value={policy.value}>
              {policy.label}
            </option>
          ))}
        </select>
      </label>
      <FieldErrors id={id} messages={error} />
      <span id={`${id}-description`} className="mt-1 block text-xs text-slate-600">
        {description}
      </span>
    </div>
  );
}

const RUBRIC_DEFAULT_FIELD_TARGETS = {
  rubric_default_scoring_mode: {
    id: "rubric-default-scoring-mode",
    label: "Scoring method",
  },
  rubric_default_allow_negative: {
    id: "rubric-default-allow-negative",
    label: "Allow negative",
  },
  rubric_default_allow_over_max: {
    id: "rubric-default-allow-over-max",
    label: "Allow over max",
  },
} satisfies FieldErrorTargets;

export function CourseSettingsPage() {
  usePageTitle("Course settings");
  const { courseId } = useParams<{ courseId: string }>();
  const [activeSection, setActiveSection] = useState<SettingsSection>("course");
  const settingsTabIdBase = useId();
  const settingsTabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [settings, setSettings] = useState<CourseSettings | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [term, setTerm] = useState<TermValue | "">("");
  const [year, setYear] = useState("");
  const [anonymousGrading, setAnonymousGrading] = useState(false);
  const [gradingSetupPolicy, setGradingSetupPolicy] =
    useState<GradingSetupPolicy>("instructors_only");
  const [gradeReleasePolicy, setGradeReleasePolicy] =
    useState<StaffActionPolicy>("all_staff");
  const [gradeExportPolicy, setGradeExportPolicy] =
    useState<StaffActionPolicy>("all_staff");
  const [extensionManagementPolicy, setExtensionManagementPolicy] =
    useState<StaffActionPolicy>("instructors_only");
  const [rosterUpdatePolicy, setRosterUpdatePolicy] =
    useState<StaffActionPolicy>("all_staff");
  const [regradeWindowMode, setRegradeWindowMode] =
    useState<RegradeWindowMode>("days");
  const [regradeWindowDays, setRegradeWindowDays] = useState("14");
  const [rubricScoringMode, setRubricScoringMode] =
    useState<RubricScoringMode>("additive");
  const [rubricAllowNegative, setRubricAllowNegative] = useState(false);
  const [rubricAllowOverMax, setRubricAllowOverMax] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savingPermissions, setSavingPermissions] = useState(false);
  const [savingGrading, setSavingGrading] = useState(false);
  const [savingRubricDefaults, setSavingRubricDefaults] = useState(false);
  const {
    fieldErrors: detailFieldErrors,
    formError,
    setLocalFieldError: setDetailFieldError,
    clearFieldError: clearDetailFieldError,
    clearErrors: clearDetailErrors,
    applyApiError: applyDetailApiError,
  } = useFormErrors("Failed to save course settings.");
  const {
    fieldErrors: permissionFieldErrors,
    formError: permissionFormError,
    clearFieldError: clearPermissionFieldError,
    clearErrors: clearPermissionErrors,
    applyApiError: applyPermissionApiError,
  } = useFormErrors("Failed to save course permissions.");
  const {
    fieldErrors: gradingFieldErrors,
    formError: gradingFormError,
    setLocalFieldError: setGradingFieldError,
    clearFieldError: clearGradingFieldError,
    clearErrors: clearGradingErrors,
    applyApiError: applyGradingApiError,
  } = useFormErrors("Failed to save grading settings.");
  const {
    fieldErrors: rubricFieldErrors,
    formError: rubricFormError,
    clearFieldError: clearRubricFieldError,
    clearErrors: clearRubricErrors,
    applyApiError: applyRubricApiError,
  } = useFormErrors("Failed to save rubric defaults.");
  const detailValues = [name, description, term, year];
  const detailSavedFeedback = useSavedFeedback(detailValues);
  const permissionValues = [
    gradingSetupPolicy,
    gradeReleasePolicy,
    gradeExportPolicy,
    extensionManagementPolicy,
    rosterUpdatePolicy,
  ];
  const permissionSavedFeedback = useSavedFeedback(permissionValues);
  const gradingValues = [
    anonymousGrading,
    regradeWindowMode,
    regradeWindowDays,
  ];
  const gradingSavedFeedback = useSavedFeedback(gradingValues);
  const rubricValues = [
    rubricScoringMode,
    rubricAllowNegative,
    rubricAllowOverMax,
  ];
  const rubricSavedFeedback = useSavedFeedback(rubricValues);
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
      setGradingSetupPolicy(courseSettings.grading_setup_edit_policy);
      setGradeReleasePolicy(courseSettings.grade_release_policy);
      setGradeExportPolicy(courseSettings.grade_export_policy);
      setExtensionManagementPolicy(courseSettings.extension_management_policy);
      setRosterUpdatePolicy(courseSettings.roster_update_policy);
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
    setGradingSetupPolicy("instructors_only");
    setGradeReleasePolicy("all_staff");
    setGradeExportPolicy("all_staff");
    setExtensionManagementPolicy("instructors_only");
    setRosterUpdatePolicy("all_staff");
    setRegradeWindowMode("days");
    setRegradeWindowDays("14");
    setRubricScoringMode("additive");
    setRubricAllowNegative(false);
    setRubricAllowOverMax(false);
    clearDetailErrors();
    clearPermissionErrors();
    clearGradingErrors();
    clearRubricErrors();
    detailSavedFeedback.reset();
    permissionSavedFeedback.reset();
    gradingSavedFeedback.reset();
    rubricSavedFeedback.reset();
    setSaving(false);
    setSavingPermissions(false);
    setSavingGrading(false);
    setSavingRubricDefaults(false);
    setConfirmingReset(false);
    setActiveSection("course");
  }

  if (error && !settings) {
    return (
      <PageState title="Course settings">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!course || !settings) {
    return (
      <PageState title="Course settings">
        <LoadingState label="Loading course settings…" />
      </PageState>
    );
  }

  const isInstructor = course.role === "instructor";
  const hasLms = course.has_lms;

  function handleSettingsTabKeyDown(
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % SETTINGS_SECTIONS.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + SETTINGS_SECTIONS.length) % SETTINGS_SECTIONS.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = SETTINGS_SECTIONS.length - 1;
    }
    if (nextIndex === null) return;
    event.preventDefault();
    setActiveSection(SETTINGS_SECTIONS[nextIndex].id);
    settingsTabRefs.current[nextIndex]?.focus();
  }

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || saving) return;
    clearDetailErrors();
    detailSavedFeedback.reset();
    const trimmedName = name.trim();
    if (!trimmedName) {
      setDetailFieldError("name", "Enter a course name.");
      return;
    }
    const trimmedYear = year.trim();
    let parsedYear: number | null = null;
    if (trimmedYear) {
      parsedYear = Number.parseInt(trimmedYear, 10);
      if (!Number.isInteger(parsedYear) || String(parsedYear) !== trimmedYear) {
        setDetailFieldError("year", "Enter a whole-number year.");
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
      notifyCourseRenamed(courseId, updated.name);
      detailSavedFeedback.markSaved([
        updated.name,
        updated.description,
        (updated.term as TermValue | null) ?? "",
        updated.year === null ? "" : String(updated.year),
      ]);
    } catch (e) {
      applyDetailApiError(e, COURSE_DETAIL_FIELD_TARGETS, "Failed to save course settings.");
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveGrading(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || savingGrading) return;
    clearGradingErrors();
    gradingSavedFeedback.reset();
    const regradeWindow = courseWindowPayload(
      regradeWindowMode === "unlimited" ? "unlimited" : "days",
      regradeWindowDays,
    );
    if (regradeWindow === null) {
      setGradingFieldError(
        "regrade_request_window_days",
        "Enter a whole number of days (0 or more).",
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
      gradingSavedFeedback.markSaved([
        updated.anonymous_grading,
        windowModeFromCourse(updated.regrade_request_window_unlimited),
        String(updated.regrade_request_window_days),
      ]);
    } catch (e) {
      applyGradingApiError(e, GRADING_FIELD_TARGETS, "Failed to save grading settings.");
    } finally {
      setSavingGrading(false);
    }
  }

  async function handleSavePermissions(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || savingPermissions) return;
    clearPermissionErrors();
    permissionSavedFeedback.reset();
    const payload: CourseSettingsUpdate = {
      grading_setup_edit_policy: gradingSetupPolicy,
      grade_release_policy: gradeReleasePolicy,
      ...(hasLms ? { grade_export_policy: gradeExportPolicy } : {}),
      extension_management_policy: extensionManagementPolicy,
      roster_update_policy: rosterUpdatePolicy,
    };
    setSavingPermissions(true);
    try {
      const updated = await updateCourseSettings(courseId, payload);
      setSettings(updated);
      setGradingSetupPolicy(updated.grading_setup_edit_policy);
      setGradeReleasePolicy(updated.grade_release_policy);
      setGradeExportPolicy(updated.grade_export_policy);
      setExtensionManagementPolicy(updated.extension_management_policy);
      setRosterUpdatePolicy(updated.roster_update_policy);
      permissionSavedFeedback.markSaved([
        updated.grading_setup_edit_policy,
        updated.grade_release_policy,
        updated.grade_export_policy,
        updated.extension_management_policy,
        updated.roster_update_policy,
      ]);
    } catch (e) {
      applyPermissionApiError(e, PERMISSION_FIELD_TARGETS, "Failed to save course permissions.");
    } finally {
      setSavingPermissions(false);
    }
  }

  async function handleSaveRubricDefaults(event: FormEvent) {
    event.preventDefault();
    if (!courseId || !isInstructor || savingRubricDefaults) return;
    clearRubricErrors();
    rubricSavedFeedback.reset();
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
      rubricSavedFeedback.markSaved([
        updated.rubric_default_scoring_mode,
        updated.rubric_default_allow_negative,
        updated.rubric_default_allow_over_max,
      ]);
    } catch (e) {
      applyRubricApiError(e, RUBRIC_DEFAULT_FIELD_TARGETS, "Failed to save rubric defaults.");
    } finally {
      setSavingRubricDefaults(false);
    }
  }

  async function handleResetToLmsDefaults() {
    if (!courseId || !isInstructor || saving) return;
    clearDetailErrors();
    detailSavedFeedback.reset();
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
      notifyCourseRenamed(courseId, updated.name);
      detailSavedFeedback.markSaved([
        updated.name,
        updated.description,
        (updated.term as TermValue | null) ?? "",
        updated.year === null ? "" : String(updated.year),
      ]);
      setConfirmingReset(false);
    } catch (e) {
      applyDetailApiError(e, COURSE_DETAIL_FIELD_TARGETS, "Failed to reset course settings.");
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
        <InlineError panel>{error}</InlineError>
      ) : null}

      <div
        role="tablist"
        aria-label="Course settings sections"
        className="flex flex-wrap gap-1 border-b border-slate-200 pb-2"
      >
        {SETTINGS_SECTIONS.map((section, index) => {
          const selected = section.id === activeSection;
          return (
            <button
              key={section.id}
              ref={(element) => {
                settingsTabRefs.current[index] = element;
              }}
              id={`${settingsTabIdBase}-tab-${section.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`${settingsTabIdBase}-panel-${section.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setActiveSection(section.id)}
              onKeyDown={(event) => handleSettingsTabKeyDown(event, index)}
              className={`rounded px-2.5 py-1 text-sm ${
                selected
                  ? "bg-sky-50 font-medium text-sky-700"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              {section.label}
            </button>
          );
        })}
      </div>

      <section
        id={`${settingsTabIdBase}-panel-course`}
        role="tabpanel"
        aria-labelledby={`${settingsTabIdBase}-tab-course`}
        hidden={activeSection !== "course"}
        tabIndex={0}
        className="space-y-4"
      >
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 id="course-settings-heading" className="text-2xl font-semibold text-slate-900">
              Course settings
            </h1>
            <HelpLink {...STAFF_HELP.courseDetails} />
          </div>
          <p className="mt-1 text-sm text-slate-600">
            {hasLms
              ? "These values are shown across CornMark. Fields default to what the LMS provides; instructors can override any of them. Use “Reset to LMS defaults” to return every field to the provider value."
              : "These values are shown across CornMark. Instructors can change any of them."}
          </p>
        </div>

        {isInstructor ? (
          <form
            className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-4"
            onSubmit={(event) => void handleSave(event)}
          >
            <FieldErrorSummary errors={detailFieldErrors} targets={COURSE_DETAIL_FIELD_TARGETS} />
            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">Course name</span>
                <input
                  id="course-settings-name"
                  type="text"
                  maxLength={255}
                  required
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                    clearDetailFieldError("name");
                  }}
                  {...fieldErrorProps("course-settings-name", detailFieldErrors.name)}
                  className="w-full rounded border border-slate-300 px-3 py-2"
                />
                <FieldErrors id="course-settings-name" messages={detailFieldErrors.name} />
              </label>
              {hasLms ? (
                <span className="mt-1 block text-xs text-slate-600">
                  {lmsHint("name", settings.lms_name)}
                </span>
              ) : null}
            </div>

            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">Description</span>
                <textarea
                  id="course-settings-description"
                  value={description}
                  onChange={(e) => {
                    setDescription(e.target.value);
                    clearDetailFieldError("description");
                  }}
                  {...fieldErrorProps("course-settings-description", detailFieldErrors.description)}
                  rows={4}
                  className="w-full rounded border border-slate-300 px-3 py-2"
                />
                <FieldErrors id="course-settings-description" messages={detailFieldErrors.description} />
              </label>
              {hasLms ? (
                <span className="mt-1 block text-xs text-slate-600">
                  {lmsHint("description", settings.lms_description)}
                </span>
              ) : null}
            </div>

            <div className="flex flex-wrap gap-4">
              <div>
                <label className="text-sm">
                  <span className="mb-1 block text-slate-600">Term</span>
                  <select
                    id="course-settings-term"
                    value={term}
                    onChange={(e) => {
                      setTerm(e.target.value as TermValue | "");
                      clearDetailFieldError("term");
                    }}
                    {...fieldErrorProps("course-settings-term", detailFieldErrors.term)}
                    className="rounded border border-slate-300 px-3 py-2"
                  >
                    <option value="">
                      {hasLms && settings.lms_term ? "LMS default" : "Not set"}
                    </option>
                    {TERMS.map((t) => (
                      <option key={t.value} value={t.value}>
                        {t.label}
                      </option>
                    ))}
                  </select>
                  <FieldErrors id="course-settings-term" messages={detailFieldErrors.term} />
                </label>
                {hasLms ? (
                  <span className="mt-1 block text-xs text-slate-600">
                    {lmsHint("term", settings.lms_term)}
                  </span>
                ) : null}
              </div>

              <div>
                <label className="text-sm">
                  <span className="mb-1 block text-slate-600">Year</span>
                  <input
                    id="course-settings-year"
                    type="number"
                    min={1900}
                    max={2100}
                    step={1}
                    value={year}
                    onChange={(e) => {
                      setYear(e.target.value);
                      clearDetailFieldError("year");
                    }}
                    {...fieldErrorProps("course-settings-year", detailFieldErrors.year)}
                    className="w-28 rounded border border-slate-300 px-3 py-2"
                  />
                  <FieldErrors id="course-settings-year" messages={detailFieldErrors.year} />
                </label>
                {hasLms ? (
                  <span className="mt-1 block text-xs text-slate-600">
                    {lmsHint("year", settings.lms_year)}
                  </span>
                ) : null}
              </div>
            </div>

            <div className="flex items-center gap-3">
              <Button
                variant="primary"
                size="lg"
                type="submit"
                disabled={saving}
              >
                {saving ? "Saving…" : "Save settings"}
              </Button>
              {hasLms ? (
                confirmingReset ? (
                  <span className="flex items-center gap-2 text-sm">
                    <span className="text-amber-700">Reset all overrides?</span>
                    <Button variant="textDanger" size="sm"
                      type="button"
                      disabled={saving}
                      onClick={() => void handleResetToLmsDefaults()}
                    >
                      Confirm
                    </Button>
                    <Button variant="subtle" size="sm"
                      type="button"
                      onClick={() => setConfirmingReset(false)}
                    >
                      Keep
                    </Button>
                  </span>
                ) : (
                  <Button
                    variant="subtle"
                    size="md"
                    type="button"
                    disabled={saving}
                    onClick={() => setConfirmingReset(true)}
                  >
                    Reset to LMS defaults
                  </Button>
                )
              ) : null}
              {detailSavedFeedback.saved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Settings saved.
                </p>
              ) : null}
            </div>
            <FormError message={formError} className="text-sm font-medium text-red-700" />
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
            <p className="text-xs text-slate-600">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>

      <section
        id={`${settingsTabIdBase}-panel-permissions`}
        role="tabpanel"
        aria-labelledby={`${settingsTabIdBase}-tab-permissions`}
        hidden={activeSection !== "permissions"}
        tabIndex={0}
        className="space-y-4"
      >
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 id="course-permissions-heading" className="text-2xl font-semibold text-slate-900">
              Course permissions
            </h1>
            <HelpLink {...STAFF_HELP.coursePermissions} />
          </div>
          <p className="mt-1 text-sm text-slate-600">
            These policies control which course staff can perform authoring
            and staff actions. Instructors always retain every permission.
          </p>
        </div>

        {isInstructor ? (
          <form
            className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-4"
            onSubmit={(event) => void handleSavePermissions(event)}
          >
            <FieldErrorSummary errors={permissionFieldErrors} targets={PERMISSION_FIELD_TARGETS} />
            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">
                  Who can create and edit outlines and rubrics
                </span>
                <select
                  id="course-grading-setup-edit-policy"
                  value={gradingSetupPolicy}
                  onChange={(e) => {
                    setGradingSetupPolicy(e.target.value as GradingSetupPolicy);
                    clearPermissionFieldError("grading_setup_edit_policy");
                  }}
                  {...fieldErrorProps("course-grading-setup-edit-policy", permissionFieldErrors.grading_setup_edit_policy)}
                  className="rounded border border-slate-300 px-3 py-2"
                >
                  {GRADING_SETUP_POLICIES.map((policy) => (
                    <option key={policy.value} value={policy.value}>
                      {policy.label}
                    </option>
                  ))}
                </select>
                <FieldErrors id="course-grading-setup-edit-policy" messages={permissionFieldErrors.grading_setup_edit_policy} />
              </label>
              <span className="mt-1 block text-xs text-slate-600">
                This is the course-wide default. Each assignment can override
                it from its own settings; only instructors can change either
                setting.
              </span>
            </div>

            <fieldset className="space-y-4 rounded border border-slate-200 p-3">
              <legend className="px-1 text-sm font-medium text-slate-700">
                Staff action permissions
              </legend>
              <p className="text-xs text-slate-600">
                Instructors can always perform these actions. “All staff” also
                allows course TAs. These policies apply to exams, direct-upload assignments,
                code projects, and quizzes; changing them does not change review
                approval or staff-membership management, which remain instructor-only.
              </p>
              <StaffActionPolicyField
                id="course-grade-release-policy"
                label="Who can release grades to learners"
                description="Controls the permanent learner-visible grade release action for every graded assessment kind."
                value={gradeReleasePolicy}
                error={permissionFieldErrors.grade_release_policy}
                onChange={(value) => {
                  setGradeReleasePolicy(value);
                  clearPermissionFieldError("grade_release_policy");
                }}
              />
              {hasLms ? (
                <StaffActionPolicyField
                  id="course-grade-export-policy"
                  label="Who can export grades to the LMS"
                  description="Controls starting, re-exporting, reconciling, and retrying LMS grade export batches. Review approval itself remains instructor-only."
                  value={gradeExportPolicy}
                  error={permissionFieldErrors.grade_export_policy}
                  onChange={(value) => {
                    setGradeExportPolicy(value);
                    clearPermissionFieldError("grade_export_policy");
                  }}
                />
              ) : null}
              <StaffActionPolicyField
                id="course-extension-management-policy"
                label="Who can manage student extensions"
                description="Controls creating, editing, and deleting due-date, extra-attempt, or quiz extra-time extensions. All staff can view existing extensions."
                value={extensionManagementPolicy}
                error={permissionFieldErrors.extension_management_policy}
                onChange={(value) => {
                  setExtensionManagementPolicy(value);
                  clearPermissionFieldError("extension_management_policy");
                }}
              />
              <StaffActionPolicyField
                id="course-roster-update-policy"
                label="Who can update the learner roster"
                description="Controls manual student rows, learner enrollment edit/delete, and roster-review acknowledgment. Staff membership and invites remain instructor-only."
                value={rosterUpdatePolicy}
                error={permissionFieldErrors.roster_update_policy}
                onChange={(value) => {
                  setRosterUpdatePolicy(value);
                  clearPermissionFieldError("roster_update_policy");
                }}
              />
            </fieldset>

            <div className="flex items-center gap-3">
              <Button
                variant="primary"
                size="lg"
                type="submit"
                disabled={savingPermissions}
              >
                {savingPermissions ? "Saving…" : "Save course permissions"}
              </Button>
              {permissionSavedFeedback.saved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Course permissions saved.
                </p>
              ) : null}
            </div>
            <FormError message={permissionFormError} className="text-sm font-medium text-red-700" />
          </form>
        ) : (
          <dl className="max-w-2xl space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
            <div>
              <dt className="text-slate-600">Outline and rubric editing</dt>
              <dd className="font-medium">
                {gradingSetupPolicyLabel(settings.grading_setup_edit_policy)}
              </dd>
            </div>
            <div>
              <dt className="text-slate-600">Grade release</dt>
              <dd className="font-medium">
                {staffActionPolicyLabel(settings.grade_release_policy)}
              </dd>
            </div>
            {hasLms ? (
              <div>
                <dt className="text-slate-600">LMS grade export</dt>
                <dd className="font-medium">
                  {staffActionPolicyLabel(settings.grade_export_policy)}
                </dd>
              </div>
            ) : null}
            <div>
              <dt className="text-slate-600">Extension management</dt>
              <dd className="font-medium">
                {staffActionPolicyLabel(settings.extension_management_policy)}
              </dd>
            </div>
            <div>
              <dt className="text-slate-600">Learner roster updates</dt>
              <dd className="font-medium">
                {staffActionPolicyLabel(settings.roster_update_policy)}
              </dd>
            </div>
            <p className="text-xs text-slate-600">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>

      <section
        id={`${settingsTabIdBase}-panel-grading`}
        role="tabpanel"
        aria-labelledby={`${settingsTabIdBase}-tab-grading`}
        hidden={activeSection !== "grading"}
        tabIndex={0}
        className="space-y-4"
      >
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 id="grading-settings-heading" className="text-2xl font-semibold text-slate-900">
              Grading settings
            </h1>
            <HelpLink {...STAFF_HELP.courseGradingSettings} />
          </div>
          <p className="mt-1 text-sm text-slate-600">
            {hasLms
              ? "These CornMark settings control how grading appears to staff and how long learners can request regrades. They are not affected by LMS defaults."
              : "These CornMark settings control how grading appears to staff and how long learners can request regrades."}
          </p>
        </div>

        {isInstructor ? (
          <form
            className="max-w-2xl space-y-4 rounded-lg border border-slate-200 bg-white p-4"
            onSubmit={(event) => void handleSaveGrading(event)}
          >
            <FieldErrorSummary errors={gradingFieldErrors} targets={GRADING_FIELD_TARGETS} />
            <label className="flex items-start gap-2 text-sm">
              <input
                id="course-anonymous-grading"
                type="checkbox"
                checked={anonymousGrading}
                onChange={(e) => {
                  setAnonymousGrading(e.target.checked);
                  clearGradingFieldError("anonymous_grading");
                }}
                {...fieldErrorProps("course-anonymous-grading", gradingFieldErrors.anonymous_grading)}
                className="mt-0.5"
              />
              <span>
                <span className="font-medium">Anonymous grading</span>
                <span className="mt-0.5 block text-xs text-slate-600">
                  Staff see each student's random identifier instead of
                  their name. Students always see real names.
                </span>
              </span>
            </label>
            <FieldErrors id="course-anonymous-grading" messages={gradingFieldErrors.anonymous_grading} />

            <RegradeWindowFields
              idPrefix="course-regrade-window"
              mode={regradeWindowMode}
              days={regradeWindowDays}
              allowInherit={false}
              inheritDescription="Counts whole days after grades are published."
              onModeChange={(mode) => {
                setRegradeWindowMode(mode === "inherit" ? "days" : mode);
                clearGradingFieldError("regrade_request_window_unlimited");
              }}
              onDaysChange={(value) => {
                setRegradeWindowDays(value);
                clearGradingFieldError("regrade_request_window_days");
              }}
              modeErrors={gradingFieldErrors.regrade_request_window_unlimited}
              daysErrors={gradingFieldErrors.regrade_request_window_days}
            />

            <div className="flex items-center gap-3">
              <Button
                variant="primary"
                size="lg"
                type="submit"
                disabled={savingGrading}
              >
                {savingGrading ? "Saving…" : "Save grading settings"}
              </Button>
              {gradingSavedFeedback.saved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Grading settings saved.
                </p>
              ) : null}
            </div>
            <FormError message={gradingFormError} className="text-sm font-medium text-red-700" />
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
            <p className="text-xs text-slate-600">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>

      <section
        id={`${settingsTabIdBase}-panel-rubric-defaults`}
        role="tabpanel"
        aria-labelledby={`${settingsTabIdBase}-tab-rubric-defaults`}
        hidden={activeSection !== "rubric-defaults"}
        tabIndex={0}
        className="space-y-4"
      >
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 id="rubric-defaults-heading" className="text-2xl font-semibold text-slate-900">
              Rubric defaults
            </h1>
            <HelpLink {...STAFF_HELP.courseRubricDefaults} />
          </div>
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
            <FieldErrorSummary errors={rubricFieldErrors} targets={RUBRIC_DEFAULT_FIELD_TARGETS} />
            <div>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-600">Scoring method</span>
                <select
                  id="rubric-default-scoring-mode"
                  value={rubricScoringMode}
                  onChange={(e) => {
                    setRubricScoringMode(e.target.value as RubricScoringMode);
                    clearRubricFieldError("rubric_default_scoring_mode");
                  }}
                  {...fieldErrorProps("rubric-default-scoring-mode", rubricFieldErrors.rubric_default_scoring_mode)}
                  className="rounded border border-slate-300 px-3 py-2"
                >
                  {RUBRIC_SCORING_MODES.map((mode) => (
                    <option key={mode.value} value={mode.value}>
                      {mode.label}
                    </option>
                  ))}
                </select>
                <FieldErrors id="rubric-default-scoring-mode" messages={rubricFieldErrors.rubric_default_scoring_mode} />
              </label>
              <span className="mt-1 block text-xs text-slate-600">
                Manual leaves still need a base score on the question before
                the outline can be published.
              </span>
            </div>

            <div className="flex flex-wrap gap-4">
              <label className="flex items-start gap-2 text-sm">
                <input
                  id="rubric-default-allow-negative"
                  type="checkbox"
                  checked={rubricAllowNegative}
                  onChange={(e) => {
                    setRubricAllowNegative(e.target.checked);
                    clearRubricFieldError("rubric_default_allow_negative");
                  }}
                  {...fieldErrorProps("rubric-default-allow-negative", rubricFieldErrors.rubric_default_allow_negative)}
                  className="mt-0.5"
                />
                <span>
                  <span className="font-medium">Allow negative</span>
                  <span className="mt-0.5 block text-xs text-slate-600">
                    New leaves may score below zero.
                  </span>
                </span>
              </label>
              <label className="flex items-start gap-2 text-sm">
                <input
                  id="rubric-default-allow-over-max"
                  type="checkbox"
                  checked={rubricAllowOverMax}
                  onChange={(e) => {
                    setRubricAllowOverMax(e.target.checked);
                    clearRubricFieldError("rubric_default_allow_over_max");
                  }}
                  {...fieldErrorProps("rubric-default-allow-over-max", rubricFieldErrors.rubric_default_allow_over_max)}
                  className="mt-0.5"
                />
                <span>
                  <span className="font-medium">Allow over max</span>
                  <span className="mt-0.5 block text-xs text-slate-600">
                    New leaves may score above their point maximum.
                  </span>
                </span>
              </label>
            </div>
            <FieldErrors id="rubric-default-allow-negative" messages={rubricFieldErrors.rubric_default_allow_negative} />
            <FieldErrors id="rubric-default-allow-over-max" messages={rubricFieldErrors.rubric_default_allow_over_max} />

            <div className="flex items-center gap-3">
              <Button
                variant="primary"
                size="lg"
                type="submit"
                disabled={savingRubricDefaults}
              >
                {savingRubricDefaults ? "Saving…" : "Save rubric defaults"}
              </Button>
              {rubricSavedFeedback.saved ? (
                <p role="status" className="text-sm font-medium text-emerald-700">
                  Rubric defaults saved.
                </p>
              ) : null}
            </div>
            <FormError message={rubricFormError} className="text-sm font-medium text-red-700" />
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
            <p className="text-xs text-slate-600">
              Only course instructors can change these settings.
            </p>
          </dl>
        )}
      </section>
    </div>
  );
}
