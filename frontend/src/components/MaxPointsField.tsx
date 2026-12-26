import { FieldErrors, fieldErrorProps } from "./formErrors";

interface MaxPointsFieldProps {
  id: string;
  value: string;
  onChange: (value: string) => void;
  /** Whether the backing assignment is provider-linked. */
  lmsLinked: boolean;
  /** Whether the current staff member may edit local maximum points. */
  editable: boolean;
  errors?: string[];
  /** Explanation shown when the field is read-only for a reason other than LMS ownership. */
  readOnlyReason?: string;
}

/** Maximum-point input shared by assessment settings forms.

Provider-linked assignments keep the LMS as the owner of the value, so the
control remains visible but read-only there. Unlinked assignments use the
same decimal string rules as local-assignment creation.
*/
export function MaxPointsField({
  id,
  value,
  onChange,
  lmsLinked,
  editable,
  errors,
  readOnlyReason,
}: MaxPointsFieldProps) {
  const helpId = `${id}-help`;
  const writable = !lmsLinked && editable;
  const label = lmsLinked ? "LMS max points" : "Max points";
  const help = lmsLinked
    ? "Managed by the linked LMS."
    : writable
      ? "Positive number with at most two decimal places."
      : readOnlyReason || "You do not have permission to change max points.";

  return (
    <div>
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <input
        id={id}
        type="text"
        inputMode="decimal"
        value={value}
        readOnly={!writable}
        onChange={(event) => onChange(event.target.value)}
        {...fieldErrorProps(id, errors, helpId)}
        className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm read-only:bg-slate-50 read-only:text-slate-600"
      />
      <p id={helpId} className="mt-1 text-xs text-slate-600">
        {help}
      </p>
      <FieldErrors id={id} messages={errors} />
    </div>
  );
}
