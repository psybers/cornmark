import { FieldErrors, fieldErrorProps } from "./formErrors";

/** Sentinel value for the "new CornMark assignment" option in assignment
 * pickers. Selecting it reveals name/points fields; on submit the form
 * creates the assignment via POST .../assignments/local/ and uses its id. */
export const NEW_LOCAL_ASSIGNMENT = "__new_local__";

export function isNewLocalAssignment(value: string): boolean {
  return value === NEW_LOCAL_ASSIGNMENT;
}

interface LocalAssignmentFieldsProps {
  name: string;
  points: string;
  onNameChange: (value: string) => void;
  onPointsChange: (value: string) => void;
  /** Unique id prefix so multiple forms on a page stay distinct. */
  idPrefix: string;
  nameErrors?: string[];
  pointsErrors?: string[];
}

export function LocalAssignmentFields({
  name,
  points,
  onNameChange,
  onPointsChange,
  idPrefix,
  nameErrors,
  pointsErrors,
}: LocalAssignmentFieldsProps) {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <div>
        <label htmlFor={`${idPrefix}-name`} className="block text-sm font-medium">
          Assignment name
        </label>
        <input
          id={`${idPrefix}-name`}
          type="text"
          required
          value={name}
          onChange={(e) => onNameChange(e.target.value)}
          {...fieldErrorProps(`${idPrefix}-name`, nameErrors)}
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        />
        <FieldErrors id={`${idPrefix}-name`} messages={nameErrors} />
      </div>
      <div>
        <label htmlFor={`${idPrefix}-points`} className="block text-sm font-medium">
          Points possible
        </label>
        <input
          id={`${idPrefix}-points`}
          type="text"
          inputMode="decimal"
          value={points}
          onChange={(e) => onPointsChange(e.target.value)}
          {...fieldErrorProps(`${idPrefix}-points`, pointsErrors)}
          placeholder="100"
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        />
        <p className="mt-1 text-xs text-slate-600">
          CornMark-native assignment; it can be linked to the LMS later.
        </p>
        <FieldErrors id={`${idPrefix}-points`} messages={pointsErrors} />
      </div>
    </div>
  );
}

/** Validate the inline new-assignment fields. Mirrors the backend rules
 * (non-empty name, positive decimal points) and keys messages by API field. */
export function pointsPossibleValidationError(points: string): string | null {
  const trimmed = points.trim();
  if (
    trimmed === "" ||
    !/^\d+(\.\d{1,2})?$/.test(trimmed) ||
    Number(trimmed) <= 0 ||
    Number(trimmed) > 999999.99
  ) {
    return "Enter a positive number up to 999999.99 with at most two decimals.";
  }
  return null;
}

export function localAssignmentFieldErrors(
  name: string,
  points: string,
): Record<string, string[]> {
  if (!name.trim()) return { name: ["Enter an assignment name."] };
  const trimmed = points.trim();
  if (trimmed !== "") {
    const error = pointsPossibleValidationError(trimmed);
    if (error) return { points_possible: [error] };
  }
  return {};
}

export function localAssignmentPayload(name: string, points: string) {
  return {
    name: name.trim(),
    points_possible: points.trim() || "100",
  };
}
