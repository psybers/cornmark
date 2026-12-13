import { useState } from "react";

import {
  ApiError,
  publishCodeProject,
  unpublishCodeProject,
  type CodeProject,
} from "../api/client";
import { InlineError } from "./states";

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

interface ProjectPublishControlsProps {
  courseId: string;
  projectId: number;
  project: CodeProject;
  nextVersion: number;
  busy?: boolean;
  onBusyChange?: (busy: boolean) => void;
  onProjectChange: (project: CodeProject) => void | Promise<void>;
}

export function ProjectPublishControls({
  courseId,
  projectId,
  project,
  nextVersion,
  busy: externalBusy = false,
  onBusyChange,
  onProjectChange,
}: ProjectPublishControlsProps) {
  const [confirmingPublish, setConfirmingPublish] = useState(false);
  const [confirmingUnpublish, setConfirmingUnpublish] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const disabled = busy || externalBusy;
  const totals = project.totals;

  function setActionBusy(value: boolean) {
    setBusy(value);
    onBusyChange?.(value);
  }

  async function run(action: () => Promise<CodeProject>) {
    setActionBusy(true);
    setError(null);
    try {
      await onProjectChange(await action());
    } catch (e) {
      setError(errorDetail(e, "Request failed."));
    } finally {
      setActionBusy(false);
    }
  }

  async function handlePublish() {
    setConfirmingPublish(false);
    await run(() => publishCodeProject(courseId, projectId, project.revision));
  }

  async function handleUnpublish() {
    setConfirmingUnpublish(false);
    await run(() => unpublishCodeProject(courseId, projectId, project.revision));
  }

  return (
    <div className="max-w-xl">
      <div className="flex flex-wrap items-center justify-end gap-2">
        {project.state === "published" ? (
          confirmingUnpublish ? (
            <span className="flex items-center gap-2 text-sm">
              <span className="text-amber-700">
                Unpublish? Retained attempts keep their last published version.
              </span>
              <button
                type="button"
                disabled={disabled}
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
              disabled={disabled}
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
              disabled={disabled}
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
            disabled={disabled || totals.publish_blockers.length > 0}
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
      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}
    </div>
  );
}
