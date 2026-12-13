import { useState } from "react";

import {
  ApiError,
  publishCodeProject,
  unpublishCodeProject,
  type CodeProject,
} from "../api/client";
import { PublishControls } from "./PublishControls";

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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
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

  return (
    <PublishControls
      published={project.state === "published"}
      publishLabel={`Publish version ${nextVersion}`}
      publishDescription={
        <>
          Publish version {nextVersion}? A new immutable snapshot is created and
          every retained attempt is automatically regraded; manual scores carry
          forward for unchanged criteria.
        </>
      }
      unpublishDescription="Unpublish? Retained attempts keep their last published version."
      busy={busy || externalBusy}
      error={error}
      publishDisabled={totals.publish_blockers.length > 0}
      publishDisabledReason={totals.publish_blockers.join("; ") || undefined}
      onPublish={() => void run(() => publishCodeProject(courseId, projectId, project.revision))}
      onUnpublish={() => void run(() => unpublishCodeProject(courseId, projectId, project.revision))}
    />
  );
}
