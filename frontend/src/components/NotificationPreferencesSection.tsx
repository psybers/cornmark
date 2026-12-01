import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  ApiError,
  getNotificationPreferences,
  updateNotificationPreferences,
  type NotificationPreferences,
} from "../api/client";
import { LoadingState } from "./states";

function errorDetail(err: unknown): string {
  if (err instanceof ApiError) {
    const fieldMessages = Object.values(err.fieldErrors ?? {})
      .flat()
      .join(" ");
    return fieldMessages || err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

/** The six writable toggles, without the read-only audience flags. */
type PreferenceValues = Pick<
  NotificationPreferences,
  | "staff_join_request"
  | "staff_regrade_request"
  | "staff_grade_release"
  | "learner_assignment_open"
  | "learner_grade_release"
  | "learner_regrade_request"
>;
type PreferenceKey = keyof PreferenceValues;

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
];

function preferenceValues(prefs: NotificationPreferences): PreferenceValues {
  return {
    staff_join_request: prefs.staff_join_request,
    staff_regrade_request: prefs.staff_regrade_request,
    staff_grade_release: prefs.staff_grade_release,
    learner_assignment_open: prefs.learner_assignment_open,
    learner_grade_release: prefs.learner_grade_release,
    learner_regrade_request: prefs.learner_regrade_request,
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
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
    setSaved(false);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (prefs === null) return;
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const updated = await updateNotificationPreferences(preferenceValues(prefs));
      setPrefs(updated);
      setSaved(true);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setSaving(false);
    }
  }

  if (!checked) {
    return <LoadingState label="Loading notification settings" />;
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
          <label key={field.key} className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={prefs[field.key] === true}
              onChange={(e) => toggle(field.key, e.target.checked)}
            />
            <span>
              <span className="font-medium">{field.label}</span>
              <span className="block text-slate-500">{field.hint}</span>
            </span>
          </label>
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
        Choose which events email you. All notifications are on by default.
      </p>
      <form className="max-w-2xl space-y-6" onSubmit={(event) => void handleSubmit(event)}>
        {isStaff ? renderGroup("As course staff", STAFF_FIELDS) : null}
        {isLearner ? renderGroup("As a learner", LEARNER_FIELDS) : null}
        <div className="flex items-center gap-3">
          <button
            type="submit"
            disabled={saving}
            className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {saving ? "Saving…" : "Save preferences"}
          </button>
          {saved ? (
            <p role="status" className="text-sm font-medium text-emerald-700">
              Preferences saved.
            </p>
          ) : null}
        </div>
        {error ? (
          <p role="alert" className="text-sm font-medium text-red-700">
            {error}
          </p>
        ) : null}
      </form>
    </section>
  );
}
