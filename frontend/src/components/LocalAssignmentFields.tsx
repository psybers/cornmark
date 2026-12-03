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
}

export function LocalAssignmentFields({
  name,
  points,
  onNameChange,
  onPointsChange,
  idPrefix,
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
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        />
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
          placeholder="100"
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        />
        <p className="mt-1 text-xs text-slate-500">
          CornMark-native assignment; it can be linked to the LMS later.
        </p>
      </div>
    </div>
  );
}

/** Validate the inline new-assignment fields; returns an error message or
 * null. Mirrors the backend rules (non-empty name, positive decimal points). */
export function localAssignmentError(
  name: string,
  points: string,
): string | null {
  if (!name.trim()) return "Assignment name is required.";
  const trimmed = points.trim();
  if (trimmed !== "") {
    if (
      !/^\d+(\.\d{1,2})?$/.test(trimmed) ||
      Number(trimmed) <= 0 ||
      Number(trimmed) > 999999.99
    ) {
      return "Points possible must be a positive number up to 999999.99 with at most two decimals.";
    }
  }
  return null;
}

export function localAssignmentPayload(name: string, points: string) {
  return {
    name: name.trim(),
    points_possible: points.trim() || "100",
  };
}
