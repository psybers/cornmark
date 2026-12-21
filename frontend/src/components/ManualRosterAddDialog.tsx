import { useState, type FormEvent } from "react";

import {
  addManualRosterEntry,
  type ManualRosterAddResponse,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { ModalDialog } from "./ModalDialog";
import { Button } from "./Button";

type ManualRole = "student" | "instructor" | "ta";

const FIELD_TARGETS = {
  name: { id: "manual-roster-name", label: "Name" },
  role: { id: "manual-roster-role", label: "Role" },
  email: { id: "manual-roster-email", label: "Email" },
  sis_user_id: { id: "manual-roster-sis", label: "SIS ID" },
} satisfies FieldErrorTargets;

interface ManualRosterAddDialogProps {
  courseId: string;
  /** Whether staff roles may be offered; learner-only roster editors cannot create course access. */
  canAddStaff: boolean;
  onCancel: () => void;
  onAdded: (result: ManualRosterAddResponse) => void;
}

/**
 * Manual roster addition (ADR 0130/0135). Students become CornMark-native
 * roster rows only; staff become course members backed by an existing or
 * newly created passwordless login account. Staff-role choices are shown
 * only to instructors because staff access remains instructor-managed.
 */
export function ManualRosterAddDialog({
  courseId,
  canAddStaff,
  onCancel,
  onAdded,
}: ManualRosterAddDialogProps) {
  const [name, setName] = useState("");
  const [role, setRole] = useState<ManualRole>("student");
  const [email, setEmail] = useState("");
  const [sisUserId, setSisUserId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Could not add this person.");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    clearErrors();
    try {
      const result = await addManualRosterEntry(courseId, {
        name: name.trim(),
        role,
        email: email.trim(),
        sis_user_id: sisUserId.trim(),
      });
      onAdded(result);
    } catch (error) {
      applyApiError(error, FIELD_TARGETS, "Could not add this person.");
      setSubmitting(false);
    }
  }

  function close() {
    if (!submitting) onCancel();
  }

  const staffRole = role !== "student";

  return (
    <ModalDialog
      ariaLabelledBy="manual-roster-add-title"
      className="w-full max-w-lg"
      onClose={close}
    >
      <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
        <div>
          <h2 id="manual-roster-add-title" className="text-lg font-semibold">
            Add person to roster
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Manual entries are marked in the roster and are not managed by LMS
            roster sync.
          </p>
        </div>

        <FieldErrorSummary errors={fieldErrors} targets={FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />

        <div>
          <label htmlFor="manual-roster-name" className="block text-sm font-medium">
            Name
          </label>
          <input
            id="manual-roster-name"
            required
            maxLength={255}
            value={name}
            autoComplete="off"
            onChange={(event) => {
              setName(event.target.value);
              clearFieldError("name");
            }}
            {...fieldErrorProps("manual-roster-name", fieldErrors.name)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <FieldErrors id="manual-roster-name" messages={fieldErrors.name} />
        </div>

        <div>
          <label htmlFor="manual-roster-role" className="block text-sm font-medium">
            Role
          </label>
          {canAddStaff ? (
            <select
              id="manual-roster-role"
              required
              value={role}
              onChange={(event) => {
                setRole(event.target.value as ManualRole);
                clearFieldError("role");
              }}
              {...fieldErrorProps("manual-roster-role", fieldErrors.role)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            >
              <option value="student">Student</option>
              <option value="ta">Teaching assistant</option>
              <option value="instructor">Instructor</option>
            </select>
          ) : (
            <select
              id="manual-roster-role"
              disabled
              value="student"
              onChange={() => undefined}
              className="mt-1 w-full rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-sm text-slate-600"
            >
              <option value="student">Student</option>
            </select>
          )}
          <FieldErrors id="manual-roster-role" messages={fieldErrors.role} />
          <p className="mt-1 text-xs text-slate-600">
            {canAddStaff && staffRole
              ? "Staff get course access. If the email has no account yet, CornMark creates one without a password and emails a reset link; existing accounts keep their current profile name. Learner-account emails cannot be added as staff."
              : "Students are added as roster records only. No login account is created; a student who later registers still needs an approved, explicit roster link. Their scores are not written to the LMS because no LMS person exists for the row."}
          </p>
        </div>

        <div>
          <label htmlFor="manual-roster-email" className="block text-sm font-medium">
            Email (login ID)
          </label>
          <input
            id="manual-roster-email"
            required
            type="email"
            maxLength={254}
            value={email}
            autoComplete="off"
            onChange={(event) => {
              setEmail(event.target.value);
              clearFieldError("email");
            }}
            {...fieldErrorProps("manual-roster-email", fieldErrors.email)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <FieldErrors id="manual-roster-email" messages={fieldErrors.email} />
        </div>

        <div>
          <label htmlFor="manual-roster-sis" className="block text-sm font-medium">
            SIS ID <span className="font-normal text-slate-600">(optional)</span>
          </label>
          <input
            id="manual-roster-sis"
            maxLength={255}
            value={sisUserId}
            autoComplete="off"
            onChange={(event) => {
              setSisUserId(event.target.value);
              clearFieldError("sis_user_id");
            }}
            {...fieldErrorProps("manual-roster-sis", fieldErrors.sis_user_id)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <FieldErrors id="manual-roster-sis" messages={fieldErrors.sis_user_id} />
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" size="md" disabled={submitting} onClick={close}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size="md"
            type="submit"
            disabled={submitting || !name.trim() || !email.trim()}
          >
            {submitting ? "Adding…" : "Add person"}
          </Button>
        </div>
      </form>
    </ModalDialog>
  );
}
