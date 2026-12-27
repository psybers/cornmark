import { useCallback, useEffect, useState } from "react";

import {
  getAssignmentGradingSetupPolicy,
  updateAssignmentGradingSetupPolicy,
  type AssignmentGradingSetupPolicy,
} from "../api/client";
import { Button } from "./Button";

/**
 * Per-assignment outline/rubric editing policy: the assignment override
 * inherits the course-wide default live until an instructor sets it. Any
 * staff member can read the effective policy; only instructors can change
 * it (the server enforces both rules).
 */
export function GradingSetupPolicySection({
  courseId,
  assignmentId,
  isInstructor,
  noun = "assignment",
}: {
  courseId: string;
  assignmentId: number;
  isInstructor: boolean;
  /** Workflow object shown in explanatory copy. */
  noun?: "coursework" | "exam" | "assignment";
}) {
  const [doc, setDoc] = useState<AssignmentGradingSetupPolicy | null>(null);
  const [choice, setChoice] = useState<string>("inherit");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const policy = await getAssignmentGradingSetupPolicy(courseId, assignmentId);
      setDoc(policy);
      setChoice(policy.grading_setup_edit_policy ?? "inherit");
      setError(null);
      setSaved(false);
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "Failed to load the editing policy.");
    }
  }, [courseId, assignmentId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function save() {
    if (saving) return;
    setError(null);
    setSaved(false);
    setSaving(true);
    try {
      const updated = await updateAssignmentGradingSetupPolicy(courseId, assignmentId, {
        grading_setup_edit_policy:
          choice === "inherit" ? null : (choice as "instructors_only" | "all_staff"),
      });
      setDoc(updated);
      setChoice(updated.grading_setup_edit_policy ?? "inherit");
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save the editing policy.");
    } finally {
      setSaving(false);
    }
  }

  if (loadError) {
    return (
      <section
        aria-labelledby="grading-setup-policy-heading"
        className="rounded-lg border border-slate-200 bg-white p-4"
      >
        <h2 id="grading-setup-policy-heading" className="text-lg font-semibold">
          Outline and rubric editing
        </h2>
        <p role="alert" className="mt-2 text-sm text-red-700">
          {loadError}
        </p>
      </section>
    );
  }
  if (!doc) return null;

  const courseLabel =
    doc.course_grading_setup_edit_policy === "all_staff" ? "all staff" : "instructors only";

  return (
    <section
      aria-labelledby="grading-setup-policy-heading"
      className="rounded-lg border border-slate-200 bg-white p-4"
    >
      <h2 id="grading-setup-policy-heading" className="text-lg font-semibold">
        Outline and rubric editing
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Effective now:{" "}
        {doc.effective_grading_setup_edit_policy === "all_staff"
          ? "all staff (instructors and TAs) can create and edit outlines and rubrics"
          : "only instructors can create and edit outlines and rubrics"}
        {doc.grading_setup_edit_policy === null
          ? ` (inherited from the course default: ${courseLabel})`
          : ` (overridden for this ${noun})`}
        .
      </p>
      {isInstructor ? (
        <form
          className="mt-3 space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <label className="block max-w-md text-sm">
            <span className="mb-1 block text-slate-600">
              Who can create and edit outlines and rubrics for this {noun}
            </span>
            <select
              id="assignment-grading-setup-edit-policy"
              value={choice}
              onChange={(e) => {
                setChoice(e.target.value);
                setSaved(false);
              }}
              className="w-full rounded border border-slate-300 px-3 py-2"
            >
              <option value="inherit">Inherit course default ({courseLabel})</option>
              <option value="instructors_only">Instructors only</option>
              <option value="all_staff">All staff (instructors and TAs)</option>
            </select>
          </label>
          {error ? (
            <p role="alert" className="text-sm font-medium text-red-700">
              {error}
            </p>
          ) : null}
          <div className="flex items-center gap-3">
            <Button variant="primary" size="lg" type="submit" disabled={saving}>
              {saving ? "Saving…" : "Save editing policy"}
            </Button>
            {saved ? (
              <p role="status" className="text-sm text-emerald-700">
                Editing policy saved.
              </p>
            ) : null}
          </div>
        </form>
      ) : (
        <p className="mt-2 text-xs text-slate-600">
          Only course instructors can change this setting.
        </p>
      )}
    </section>
  );
}
