import { useId, useRef, useEffect, useState } from "react";

import { ApiError, listAllRoster, type RosterEnrollment } from "../api/client";
import { FilePicker } from "./FilePicker";
import { useDialogFocus } from "../lib/useDialogFocus";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { InlineError } from "./states";

const ON_BEHALF_FIELD_TARGETS: FieldErrorTargets = {
  enrollment_id: { id: "on-behalf-student", label: "Student" },
  file: { id: "on-behalf-file", label: "File" },
  requirements: { id: "on-behalf-requirements", label: "Additional requirements" },
};

export interface OnBehalfSubmitValues {
  file: File;
  enrollmentId: number;
  applyLatePenalty: boolean;
  requirements?: string;
}

interface OnBehalfSubmitDialogProps {
  courseId: string;
  open: boolean;
  title: string;
  helpText: string;
  accept: string;
  showPenaltyOption: boolean;
  showRequirements?: boolean;
  busy: boolean;
  error: unknown;
  onSubmit: (values: OnBehalfSubmitValues) => void;
  onClose: () => void;
}

/** Staff "submit on behalf" dialog (ADR 0118): pick a roster learner,
 * attach the file, and optionally waive the late-submission penalty. */
export function OnBehalfSubmitDialog({
  courseId,
  open,
  title,
  helpText,
  accept,
  showPenaltyOption,
  showRequirements = false,
  busy,
  error,
  onSubmit,
  onClose,
}: OnBehalfSubmitDialogProps) {
  const [roster, setRoster] = useState<RosterEnrollment[] | null>(null);
  const [rosterError, setRosterError] = useState<string | null>(null);
  const [enrollmentId, setEnrollmentId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [applyLatePenalty, setApplyLatePenalty] = useState(true);
  const [requirements, setRequirements] = useState("");
  const {
    fieldErrors,
    formError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Submission failed.");

  useEffect(() => {
    if (error) applyApiError(error, ON_BEHALF_FIELD_TARGETS, "Submission failed.");
    else clearErrors();
  }, [error, applyApiError, clearErrors]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    listAllRoster(courseId)
      .then((rows) => {
        if (!cancelled) setRoster(rows);
      })
      .catch((e) => {
        if (!cancelled) {
          setRosterError(e instanceof ApiError ? e.message : "Failed to load roster.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, courseId]);

  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus(open, dialogRef, {
    onEscape: () => {
      if (!busy) onClose();
    },
  });

  if (!open) return null;

  const students = (roster ?? []).filter((r) => r.state === "active");

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!file || !enrollmentId) return;
    onSubmit({
      file,
      enrollmentId: Number(enrollmentId),
      applyLatePenalty,
      requirements: requirements.trim() || undefined,
    });
  }

  return (
    <div
      ref={dialogRef}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onMouseDown={(e) => {
        if (!busy && e.target === e.currentTarget) onClose();
      }}
    >
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-lg space-y-4 rounded-lg bg-white p-6 shadow-xl"
      >
        <div>
          <h2 id={titleId} className="text-lg font-semibold text-slate-900">{title}</h2>
          <p className="mt-1 text-sm text-slate-600">{helpText}</p>
        </div>

        <FieldErrorSummary errors={fieldErrors} targets={ON_BEHALF_FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />

        {rosterError ? (
          <InlineError>{rosterError}</InlineError>
        ) : null}

        <label className="block text-sm font-medium text-slate-700">
          Student
          <select
            id="on-behalf-student"
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            value={enrollmentId}
            onChange={(e) => setEnrollmentId(e.target.value)}
            {...fieldErrorProps("on-behalf-student", fieldErrors.enrollment_id)}
            required
            disabled={roster === null}
          >
            <option value="">
              {roster === null ? "Loading roster…" : "Select a student…"}
            </option>
            {students.map((s) => (
              <option key={s.id} value={s.id}>
                {s.student_name}
              </option>
            ))}
          </select>
          <FieldErrors id="on-behalf-student" messages={fieldErrors.enrollment_id} />
        </label>

        <div className="block text-sm font-medium text-slate-700">
          File
          <div className="mt-1">
            <FilePicker
              accept={accept}
              label="Choose file"
              fileName={file?.name ?? null}
              onChange={(files) => setFile(files[0] ?? null)}
              ariaDescribedby={fieldErrors.file ? "on-behalf-file-error" : undefined}
              ariaInvalid={Boolean(fieldErrors.file)}
            />
            <FieldErrors id="on-behalf-file" messages={fieldErrors.file} />
          </div>
        </div>

        {showRequirements ? (
          <label className="block text-sm font-medium text-slate-700">
            Additional requirements (optional)
            <textarea
              id="on-behalf-requirements"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 font-mono text-xs"
              rows={3}
              value={requirements}
              onChange={(e) => setRequirements(e.target.value)}
              {...fieldErrorProps("on-behalf-requirements", fieldErrors.requirements)}
              placeholder="One package per line"
            />
            <FieldErrors id="on-behalf-requirements" messages={fieldErrors.requirements} />
          </label>
        ) : null}

        {showPenaltyOption ? (
          <label className="flex items-start gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              className="mt-1"
              checked={applyLatePenalty}
              onChange={(e) => setApplyLatePenalty(e.target.checked)}
            />
            <span>
              Apply the late-submission penalty
              <span className="block text-xs text-slate-600">
                Uncheck to submit late without deducting points.
              </span>
            </span>
          </label>
        ) : null}

        <div className="flex justify-end gap-2">
          <button
            type="button"
            className="rounded px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-100"
            onClick={onClose}
            disabled={busy}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
            disabled={busy || !file || !enrollmentId || roster === null}
          >
            {busy ? "Submitting…" : "Submit"}
          </button>
        </div>
      </form>
    </div>
  );
}
