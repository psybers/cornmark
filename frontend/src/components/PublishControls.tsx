import type { ReactNode } from "react";

import { ConfirmAction } from "./ConfirmAction";
import { InlineError } from "./states";

/**
 * Canonical staff publication control. Publication lives on assessment
 * settings pages and uses the same two-step confirmation contract across
 * exams-independent assessment types.
 */
export function PublishControls({
  published,
  publishLabel,
  unpublishLabel = "Unpublish",
  publishDescription,
  unpublishDescription,
  busy = false,
  error = null,
  publishDisabled = false,
  publishDisabledReason,
  canUnpublish = true,
  onPublish,
  onUnpublish,
}: {
  published: boolean;
  publishLabel: string;
  unpublishLabel?: string;
  publishDescription: ReactNode;
  unpublishDescription: ReactNode;
  busy?: boolean;
  error?: string | null;
  publishDisabled?: boolean;
  publishDisabledReason?: string;
  canUnpublish?: boolean;
  onPublish: () => void;
  onUnpublish: () => void;
}) {
  if (published) {
    if (!canUnpublish) {
      // A failed unpublish may refetch into this unavailable state (for
      // example when submission work arrived concurrently). Preserve the
      // action error instead of hiding the only explanation.
      return error ? <InlineError>{error}</InlineError> : null;
    }
    return (
      <ConfirmAction
        actionLabel={unpublishLabel}
        confirmLabel="Confirm unpublish"
        busyLabel="Unpublishing…"
        description={unpublishDescription}
        busy={busy}
        error={error}
        tone="warning"
        onConfirm={onUnpublish}
      />
    );
  }
  return (
    <ConfirmAction
      actionLabel={publishLabel}
      confirmLabel="Confirm publish"
      busyLabel="Publishing…"
      description={publishDescription}
      disabled={publishDisabled}
      disabledReason={publishDisabledReason}
      busy={busy}
      error={error}
      onConfirm={onPublish}
    />
  );
}
