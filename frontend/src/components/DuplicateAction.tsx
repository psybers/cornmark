import { useId } from "react";

import { Button } from "./Button";

type DuplicateActionProps = {
  enabled: boolean;
  onClick: () => void;
};

/** Duplicate opener with a visible reason when the requester has no
 * instructor course that can supply a source. */
export function DuplicateAction({ enabled, onClick }: DuplicateActionProps) {
  const reasonId = useId();
  if (enabled) {
    return (
      <Button
        variant="secondary"
        size="lg"
        className="border-sky-700 text-sky-700 hover:bg-sky-50"
        onClick={onClick}
      >
        Duplicate
      </Button>
    );
  }
  return (
    <span className="inline-flex max-w-52 flex-col">
      <Button
        variant="secondary"
        size="lg"
        className="border-sky-700 text-sky-700"
        disabled
        aria-describedby={reasonId}
      >
        Duplicate
      </Button>
      <span id={reasonId} className="mt-1 text-xs text-slate-600">
        Requires an instructor role in at least one course.
      </span>
    </span>
  );
}
