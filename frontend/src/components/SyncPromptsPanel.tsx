import { useState } from "react";
import { Link } from "react-router";

import {
  ApiError,
  resolveCodeProjectSyncPrompt,
  type SyncPrompt,
} from "../api/client";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { InlineError } from "./states";

const DATE_FIELDS = new Set(["open_at", "due_at"]);

const FIELD_LABELS: Record<string, string> = {
  open_at: "Open date",
  due_at: "Due date",
  points_possible: "Points",
};

function asIsoString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function formatValue(
  field: string,
  value: unknown,
  timeZone: string | null,
): string {
  if (DATE_FIELDS.has(field)) {
    const iso = asIsoString(value);
    return iso ? formatDateTimeInTimeZone(iso, timeZone) : "Not set";
  }
  const raw = asIsoString(value);
  return raw === null ? "Not set" : raw;
}

function changeSummary(prompt: SyncPrompt, timeZone: string | null): string {
  const label = FIELD_LABELS[prompt.field] ?? prompt.field;
  const next = formatValue(prompt.field, prompt.provider_value, timeZone);
  const previous = formatValue(
    prompt.field,
    prompt.previous_provider_value,
    timeZone,
  );
  return previous && previous !== next
    ? `${label} changed in the LMS: ${previous} → ${next}`
    : `${label} changed in the LMS to ${next}`;
}

export function SyncPromptsPanel({
  courseId,
  timeZone,
  prompts,
  onResolved,
}: {
  courseId: string;
  timeZone: string | null;
  prompts: SyncPrompt[];
  onResolved: (promptId: number) => void;
}) {
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function resolve(prompt: SyncPrompt, action: "accept" | "dismiss") {
    setBusyId(prompt.id);
    setError(null);
    try {
      await resolveCodeProjectSyncPrompt(courseId, prompt.id, action);
      onResolved(prompt.id);
    } catch (e) {
      setError(
        e instanceof ApiError ? e.message : "Failed to save your choice.",
      );
    } finally {
      setBusyId(null);
    }
  }

  if (prompts.length === 0) return null;

  return (
    <section
      aria-label="LMS changes"
      className="rounded-lg border border-amber-300 bg-amber-50 p-4"
    >
      <h2 className="text-base font-semibold text-amber-900">
        LMS changes to review
      </h2>
      <p className="mt-1 text-sm text-amber-800">
        The latest course sync found updated assignment details in the LMS.
        Choose per change whether the code project should match.
      </p>
      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}
      <ul className="mt-3 space-y-3">
        {prompts.map((prompt) => {
          const isPoints = prompt.field === "points_possible";
          const projectValue = formatValue(
            prompt.field,
            prompt.project_value,
            timeZone,
          );
          return (
            <li
              key={prompt.id}
              className="rounded border border-amber-200 bg-white p-3"
            >
              <p className="text-sm font-medium text-slate-800">
                {prompt.assignment_name}
              </p>
              <p className="mt-0.5 text-sm text-slate-600">
                {changeSummary(prompt, timeZone)}
                {isPoints
                  ? " — review the project's test and criterion totals."
                  : ` — project currently ${projectValue}.`}
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {isPoints ? (
                  <>
                    <Link
                      to={`/courses/${courseId}/code-projects/${prompt.project_id}`}
                      className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800"
                    >
                      Open project
                    </Link>
                    <button
                      type="button"
                      disabled={busyId === prompt.id}
                      onClick={() => void resolve(prompt, "dismiss")}
                      className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      Dismiss
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      disabled={busyId === prompt.id}
                      onClick={() => void resolve(prompt, "accept")}
                      className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                    >
                      Use LMS {FIELD_LABELS[prompt.field]?.toLowerCase()}
                    </button>
                    <button
                      type="button"
                      disabled={busyId === prompt.id}
                      onClick={() => void resolve(prompt, "dismiss")}
                      className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      Keep current
                    </button>
                  </>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
