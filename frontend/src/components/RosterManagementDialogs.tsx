import { useState, type FormEvent } from "react";

import {
  deleteCourseMember,
  deleteRosterEnrollment,
  deleteRosterStaffEnrollment,
  updateCourseMember,
  updateRosterEnrollment,
  updateRosterStaffEnrollment,
  type RosterEnrollment,
} from "../api/client";
import { Button } from "./Button";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { ModalDialog } from "./ModalDialog";

export interface RosterStaffRow {
  key: string;
  name: string;
  detail: string | null;
  role: string;
  providerUserId: string | null;
  sisUserId: string | null;
  memberSisUserId: string | null;
  loginId: string | null;
  manuallyAdded: boolean;
  state: "active" | "inactive" | null;
  staffEnrollmentId: string | null;
  memberId: string | null;
}

const STUDENT_FIELD_TARGETS = {
  name: { id: "roster-edit-student-name", label: "Name" },
  email: { id: "roster-edit-student-email", label: "Email" },
  sis_user_id: { id: "roster-edit-student-sis", label: "SIS ID" },
} satisfies FieldErrorTargets;

interface EditStudentDialogProps {
  courseId: string;
  enrollment: RosterEnrollment;
  onCancel: () => void;
  onSaved: () => void;
}

/** Edit the CornMark-owned identity fields of a manual student roster row. */
export function EditStudentRosterDialog({
  courseId,
  enrollment,
  onCancel,
  onSaved,
}: EditStudentDialogProps) {
  const [name, setName] = useState(enrollment.student_name);
  const [email, setEmail] = useState(enrollment.login_id ?? "");
  const [sisUserId, setSisUserId] = useState(enrollment.sis_user_id ?? "");
  const [submitting, setSubmitting] = useState(false);
  const { fieldErrors, formError, clearFieldError, clearErrors, applyApiError } =
    useFormErrors("Could not save this roster row.");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    clearErrors();
    try {
      await updateRosterEnrollment(courseId, enrollment.id, {
        name: name.trim(),
        email: email.trim(),
        sis_user_id: sisUserId.trim(),
      });
      onSaved();
    } catch (error) {
      applyApiError(error, STUDENT_FIELD_TARGETS, "Could not save this roster row.");
      setSubmitting(false);
    }
  }

  function close() {
    if (!submitting) onCancel();
  }

  return (
    <ModalDialog
      ariaLabelledBy="roster-edit-student-title"
      className="w-full max-w-lg"
      onClose={close}
    >
      <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
        <div>
          <h2 id="roster-edit-student-title" className="text-lg font-semibold">
            Edit manual student
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            These fields are CornMark-owned because this student was added manually.
            The student role cannot be changed here.
          </p>
        </div>
        <FieldErrorSummary errors={fieldErrors} targets={STUDENT_FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />
        <div>
          <label htmlFor="roster-edit-student-name" className="block text-sm font-medium">
            Name
          </label>
          <input
            id="roster-edit-student-name"
            required
            maxLength={255}
            value={name}
            autoComplete="off"
            onChange={(event) => {
              setName(event.target.value);
              clearFieldError("name");
            }}
            {...fieldErrorProps("roster-edit-student-name", fieldErrors.name)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <FieldErrors id="roster-edit-student-name" messages={fieldErrors.name} />
        </div>
        <div>
          <label htmlFor="roster-edit-student-email" className="block text-sm font-medium">
            Email (login ID)
          </label>
          <input
            id="roster-edit-student-email"
            required
            type="email"
            maxLength={254}
            value={email}
            autoComplete="off"
            onChange={(event) => {
              setEmail(event.target.value);
              clearFieldError("email");
            }}
            {...fieldErrorProps("roster-edit-student-email", fieldErrors.email)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <FieldErrors id="roster-edit-student-email" messages={fieldErrors.email} />
        </div>
        <div>
          <label htmlFor="roster-edit-student-sis" className="block text-sm font-medium">
            SIS ID <span className="font-normal text-slate-600">(optional)</span>
          </label>
          <input
            id="roster-edit-student-sis"
            maxLength={255}
            value={sisUserId}
            autoComplete="off"
            onChange={(event) => {
              setSisUserId(event.target.value);
              clearFieldError("sis_user_id");
            }}
            {...fieldErrorProps("roster-edit-student-sis", fieldErrors.sis_user_id)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
          <FieldErrors id="roster-edit-student-sis" messages={fieldErrors.sis_user_id} />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" disabled={submitting} onClick={close}>
            Cancel
          </Button>
          <Button
            variant="primary"
            type="submit"
            disabled={submitting || !name.trim() || !email.trim()}
          >
            {submitting ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </form>
    </ModalDialog>
  );
}

const STAFF_FIELD_TARGETS = {
  role: { id: "roster-edit-staff-role", label: "Role" },
  sis_user_id: { id: "roster-edit-staff-sis", label: "SIS ID" },
} satisfies FieldErrorTargets;

interface EditStaffDialogProps {
  courseId: string;
  row: RosterStaffRow;
  onCancel: () => void;
  onSaved: () => void;
}

/** Edit the bounded staff fields allowed by ADR 0131: instructor/TA role and manual-member SIS ID. */
export function EditStaffRosterDialog({ courseId, row, onCancel, onSaved }: EditStaffDialogProps) {
  const [role, setRole] = useState<"instructor" | "ta">(
    row.role === "instructor" ? "instructor" : "ta",
  );
  const [sisUserId, setSisUserId] = useState(row.memberSisUserId ?? "");
  const [submitting, setSubmitting] = useState(false);
  const { fieldErrors, formError, clearFieldError, clearErrors, applyApiError } =
    useFormErrors("Could not save this staff row.");
  const memberTarget = row.memberId !== null;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    clearErrors();
    try {
      if (row.memberId) {
        await updateCourseMember(courseId, row.memberId, {
          role,
          ...(row.manuallyAdded ? { sis_user_id: sisUserId.trim() } : {}),
        });
      } else if (row.staffEnrollmentId) {
        await updateRosterStaffEnrollment(courseId, row.staffEnrollmentId, { role });
      }
      onSaved();
    } catch (error) {
      applyApiError(error, STAFF_FIELD_TARGETS, "Could not save this staff row.");
      setSubmitting(false);
    }
  }

  function close() {
    if (!submitting) onCancel();
  }

  return (
    <ModalDialog
      ariaLabelledBy="roster-edit-staff-title"
      className="w-full max-w-lg"
      onClose={close}
    >
      <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
        <div>
          <h2 id="roster-edit-staff-title" className="text-lg font-semibold">
            Edit staff role
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Staff role changes are limited to instructor and teaching assistant. Provider-owned
            names, emails, and IDs stay locked and may be restored by LMS sync.
          </p>
        </div>
        <FieldErrorSummary errors={fieldErrors} targets={STAFF_FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />
        <div>
          <span className="block text-sm font-medium">Name</span>
          <p className="mt-1 text-sm text-slate-700">{row.name}</p>
        </div>
        <div>
          <label htmlFor="roster-edit-staff-role" className="block text-sm font-medium">
            Role
          </label>
          <select
            id="roster-edit-staff-role"
            required
            value={role}
            onChange={(event) => {
              setRole(event.target.value as "instructor" | "ta");
              clearFieldError("role");
            }}
            {...fieldErrorProps("roster-edit-staff-role", fieldErrors.role)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="ta">Teaching assistant</option>
            <option value="instructor">Instructor</option>
          </select>
          <FieldErrors id="roster-edit-staff-role" messages={fieldErrors.role} />
        </div>
        {memberTarget && row.manuallyAdded ? (
          <div>
            <label htmlFor="roster-edit-staff-sis" className="block text-sm font-medium">
              SIS ID <span className="font-normal text-slate-600">(optional)</span>
            </label>
            <input
              id="roster-edit-staff-sis"
              maxLength={255}
              value={sisUserId}
              autoComplete="off"
              onChange={(event) => {
                setSisUserId(event.target.value);
                clearFieldError("sis_user_id");
              }}
              {...fieldErrorProps("roster-edit-staff-sis", fieldErrors.sis_user_id)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="roster-edit-staff-sis" messages={fieldErrors.sis_user_id} />
          </div>
        ) : null}
        {!memberTarget ? (
          <p className="text-xs text-slate-600">
            This provider-only row has no CornMark course member. The role override affects the
            local roster display and does not grant course access.
          </p>
        ) : null}
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" disabled={submitting} onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" disabled={submitting}>
            {submitting ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </form>
    </ModalDialog>
  );
}

export type DeleteRosterTarget =
  | { kind: "student"; enrollment: RosterEnrollment }
  | { kind: "staff"; row: RosterStaffRow };

interface DeleteRosterPersonDialogProps {
  courseId: string;
  target: DeleteRosterTarget;
  onCancel: () => void;
  onDeleted: (message: string) => void;
}

/** Explicit confirmation for local roster deletion/deactivation (ADR 0131). */
export function DeleteRosterPersonDialog({
  courseId,
  target,
  onCancel,
  onDeleted,
}: DeleteRosterPersonDialogProps) {
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const name = target.kind === "student" ? target.enrollment.student_name : target.row.name;
  const isStudent = target.kind === "student";

  async function handleDelete() {
    if (deleting) return;
    setDeleting(true);
    setError(null);
    try {
      if (target.kind === "student") {
        const result = await deleteRosterEnrollment(courseId, target.enrollment.id);
        onDeleted(
          result.deleted
            ? `${name} was removed from the roster.`
            : `${name} was marked inactive because grading or workflow history references this roster row.`,
        );
        return;
      }
      if (target.row.memberId) {
        // The member endpoint atomically removes any linked provider-staff
        // cache row too, so a merged roster person cannot be half-deleted.
        await deleteCourseMember(courseId, target.row.memberId);
      } else if (target.row.staffEnrollmentId) {
        await deleteRosterStaffEnrollment(courseId, target.row.staffEnrollmentId);
      }
      onDeleted(`${name} was removed from the course roster. LMS sync may re-import provider rows.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove this person.");
      setDeleting(false);
    }
  }

  function close() {
    if (!deleting) onCancel();
  }

  return (
    <ModalDialog
      ariaLabelledBy="roster-delete-title"
      className="w-full max-w-lg"
      onClose={close}
    >
      <div className="space-y-4">
        <div>
          <h2 id="roster-delete-title" className="text-lg font-semibold">
            Remove {name}?
          </h2>
          <p className="mt-2 text-sm text-slate-700">
            {isStudent
              ? "If no submissions, grading, groups, or other workflow history reference this student, CornMark permanently deletes the local roster row. Otherwise it marks the row inactive so that history is preserved. This never writes to the LMS."
              : "This removes the local roster/access rows shown for this staff person. Provider-backed identity rows may return on the next LMS roster sync, but removing course access still uses the existing LMS re-grant protection."}
          </p>
        </div>
        {error ? (
          <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-800">
            {error}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" disabled={deleting} onClick={close}>
            Cancel
          </Button>
          <Button variant="danger" disabled={deleting} onClick={() => void handleDelete()}>
            {deleting ? "Removing…" : "Remove person"}
          </Button>
        </div>
      </div>
    </ModalDialog>
  );
}
