import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  getNotificationPreferences,
  updateNotificationPreferences,
  type NotificationPreferences,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { LoadingState } from "./states";
import { useSavedFeedback } from "../lib/useSavedFeedback";
import { Button } from "./Button";

/** Writable toggles, without the read-only audience flags. */
type PreferenceValues = Pick<
  NotificationPreferences,
  | "staff_join_request"
  | "staff_regrade_request"
  | "staff_grade_release"
  | "learner_assignment_open"
  | "learner_grade_release"
  | "learner_regrade_request"
  | "learner_submission_receipt"
  | "learner_deadline_reminder"
  | "learner_digest_frequency"
>;
type DigestFrequency = NotificationPreferences["learner_digest_frequency"];
type PreferenceKey = keyof PreferenceValues;

const NOTIFICATION_FIELD_TARGETS: FieldErrorTargets = {
  staff_join_request: { id: "pref-staff-join-request", label: "Student access requests" },
  staff_regrade_request: { id: "pref-staff-regrade-request", label: "New regrade requests" },
  staff_grade_release: { id: "pref-staff-grade-release", label: "Grade releases" },
  learner_assignment_open: { id: "pref-learner-assignment-open", label: "New work opens" },
  learner_grade_release: { id: "pref-learner-grade-release", label: "Grades released" },
  learner_regrade_request: { id: "pref-learner-regrade-request", label: "Regrade requests resolved" },
  learner_submission_receipt: { id: "pref-learner-submission-receipt", label: "Submission receipts" },
  learner_deadline_reminder: { id: "pref-learner-deadline-reminder", label: "Deadline reminders" },
  learner_digest_frequency: { id: "pref-learner-digest-frequency", label: "Deadline digest" },
};

const STAFF_FIELDS: { key: PreferenceKey; label: string; hint: string }[] = [
  {
    key: "staff_join_request",
    label: "Student access requests",
    hint: "A student asks to join one of your courses.",
  },
  {
    key: "staff_regrade_request",
    label: "New regrade requests",
    hint: "A learner disputes a grade on an exam, quiz, or project.",
  },
  {
    key: "staff_grade_release",
    label: "Grade releases",
    hint: "Grades are released for an exam, quiz, or project.",
  },
];

const LEARNER_FIELDS: { key: PreferenceKey; label: string; hint: string }[] = [
  {
    key: "learner_assignment_open",
    label: "New work opens",
    hint: "A quiz, assignment, or project reaches its open time.",
  },
  {
    key: "learner_grade_release",
    label: "Grades released",
    hint: "Grades are released on work you submitted.",
  },
  {
    key: "learner_regrade_request",
    label: "Regrade requests resolved",
    hint: "Staff resolve a regrade request you filed.",
  },
  {
    key: "learner_submission_receipt",
    label: "Submission receipts",
    hint: "CornMark receives a PDF, quiz, or code-project submission.",
  },
  {
    key: "learner_deadline_reminder",
    label: "Deadline reminders",
    hint: "An open quiz, assignment, or project you have not submitted is due within 24 hours.",
  },
];

const DIGEST_OPTIONS: { value: DigestFrequency; label: string; hint: string }[] = [
  { value: "off", label: "Off", hint: "No digest emails." },
  {
    value: "daily",
    label: "Daily",
    hint: "One email each day listing unsubmitted work due in the next 7 days.",
  },
  {
    value: "weekly",
    label: "Weekly",
    hint: "One email each Monday listing unsubmitted work due in the next 7 days.",
  },
];

function preferenceValues(prefs: NotificationPreferences): PreferenceValues {
  return {
    staff_join_request: prefs.staff_join_request,
    staff_regrade_request: prefs.staff_regrade_request,
    staff_grade_release: prefs.staff_grade_release,
    learner_assignment_open: prefs.learner_assignment_open,
    learner_grade_release: prefs.learner_grade_release,
    learner_regrade_request: prefs.learner_regrade_request,
    learner_submission_receipt: prefs.learner_submission_receipt,
    learner_deadline_reminder: prefs.learner_deadline_reminder,
    learner_digest_frequency: prefs.learner_digest_frequency,
  };
}

/**
 * Email notification toggles shared by the staff settings page and the
 * learner-only settings page. The server reports which audiences the
 * caller can actually receive mail for (staff = instructor/TA in at
 * least one course; learner = approved enrollment in at least one
 * course) and only those groups render — a dual-role user sees both.
 * All kinds default on; each checkbox maps to one server-side
 * preference.
 */
export function NotificationPreferencesSection() {
  const [prefs, setPrefs] = useState<NotificationPreferences | null>(null);
  const [checked, setChecked] = useState(false);
  const [saving, setSaving] = useState(false);
  const formValues = prefs === null ? null : preferenceValues(prefs);
  const savedFeedback = useSavedFeedback(formValues);
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Could not save notification preferences.");

  const load = useCallback(() => {
    getNotificationPreferences()
      .then(setPrefs)
      .catch(() => {
        // Fail open to an empty form only if the probe itself failed;
        // the save path still reports API errors. Leave prefs null so
        // nothing renders checkboxes against unknown state.
      })
      .finally(() => setChecked(true));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function toggle(key: PreferenceKey, value: boolean) {
    setPrefs((current) => (current === null ? current : { ...current, [key]: value }));
    clearFieldError(key);
  }

  function chooseDigestFrequency(value: DigestFrequency) {
    setPrefs((current) =>
      current === null ? current : { ...current, learner_digest_frequency: value },
    );
    clearFieldError("learner_digest_frequency");
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (prefs === null) return;
    setSaving(true);
    clearErrors();
    savedFeedback.reset();
    try {
      const updated = await updateNotificationPreferences(preferenceValues(prefs));
      setPrefs(updated);
      savedFeedback.markSaved(preferenceValues(updated));
    } catch (err) {
      applyApiError(err, NOTIFICATION_FIELD_TARGETS, "Could not save notification preferences.");
    } finally {
      setSaving(false);
    }
  }

  if (!checked) {
    return <LoadingState label="Loading notification settings…" />;
  }
  if (prefs === null) {
    return null;
  }
  const { staff: isStaff, learner: isLearner } = prefs.audiences;
  if (!isStaff && !isLearner) {
    return null;
  }

  const renderGroup = (
    legend: string,
    fields: typeof STAFF_FIELDS,
  ) => (
    <fieldset className="space-y-2">
      <legend className="text-sm font-semibold text-slate-700">{legend}</legend>
      <div className="space-y-2">
        {fields.map((field) => (
          <div key={field.key}>
          <label className="flex items-start gap-2 text-sm">
            <input
              id={NOTIFICATION_FIELD_TARGETS[field.key].id}
              type="checkbox"
              className="mt-1"
              checked={prefs[field.key] === true}
              onChange={(e) => toggle(field.key, e.target.checked)}
              {...fieldErrorProps(
                NOTIFICATION_FIELD_TARGETS[field.key].id,
                fieldErrors[field.key],
              )}
            />
            <span>
              <span className="font-medium">{field.label}</span>
              <span className="block text-slate-600">{field.hint}</span>
            </span>
          </label>
          <FieldErrors
            id={NOTIFICATION_FIELD_TARGETS[field.key].id}
            messages={fieldErrors[field.key]}
          />
          </div>
        ))}
      </div>
    </fieldset>
  );

  return (
    <section aria-labelledby="notifications-heading" className="space-y-4">
      <h2 id="notifications-heading" className="text-2xl font-bold">
        Email notifications
      </h2>
      <p className="text-slate-600">
        Choose which events email you. Event notifications are on by default;
        deadline reminders and digests are off until you opt in.
      </p>
      <form
        className="max-w-2xl space-y-6"
        onSubmit={(event) => void handleSubmit(event)}
      >
        <FieldErrorSummary errors={fieldErrors} targets={NOTIFICATION_FIELD_TARGETS} />
        {isStaff ? renderGroup("As course staff", STAFF_FIELDS) : null}
        {isLearner ? renderGroup("As a learner", LEARNER_FIELDS) : null}
        {isLearner ? (
          <fieldset className="space-y-2">
            <legend className="text-sm font-semibold text-slate-700">Deadline digest</legend>
            <p className="text-sm text-slate-600">
              A summary of upcoming deadlines for work you have not submitted, across
              all your active courses.
            </p>
            <div className="space-y-2" id={NOTIFICATION_FIELD_TARGETS.learner_digest_frequency.id}>
              {DIGEST_OPTIONS.map((option) => (
                <label key={option.value} className="flex items-start gap-2 text-sm">
                  <input
                    type="radio"
                    name="learner_digest_frequency"
                    className="mt-1"
                    checked={prefs.learner_digest_frequency === option.value}
                    onChange={() => chooseDigestFrequency(option.value)}
                    {...fieldErrorProps(
                      NOTIFICATION_FIELD_TARGETS.learner_digest_frequency.id,
                      fieldErrors.learner_digest_frequency,
                    )}
                  />
                  <span>
                    <span className="font-medium">{option.label}</span>
                    <span className="block text-slate-600">{option.hint}</span>
                  </span>
                </label>
              ))}
            </div>
            <FieldErrors
              id={NOTIFICATION_FIELD_TARGETS.learner_digest_frequency.id}
              messages={fieldErrors.learner_digest_frequency}
            />
          </fieldset>
        ) : null}
        <div className="flex items-center gap-3">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={saving}
          >
            {saving ? "Saving…" : "Save preferences"}
          </Button>
          {savedFeedback.saved ? (
            <p role="status" className="text-sm font-medium text-emerald-700">
              Preferences saved.
            </p>
          ) : null}
        </div>
        <FormError message={formError} className="text-sm font-medium text-red-700" />
      </form>
    </section>
  );
}
