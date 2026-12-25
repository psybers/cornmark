import { Button } from "./Button";

type DuplicateActionProps = {
  onClick: () => void;
};

/** Opens the copy/import chooser. Import remains available even when the
 * requester has no instructor course that can supply a duplication source. */
export function DuplicateAction({ onClick }: DuplicateActionProps) {
  return (
    <Button
      variant="secondary"
      size="lg"
      className="border-sky-700 text-sky-700 hover:bg-sky-50"
      onClick={onClick}
    >
      Duplicate / import
    </Button>
  );
}
