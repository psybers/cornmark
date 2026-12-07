import { useEffect, useState } from "react";

import { ApiError, listAllRoster, type RosterEnrollment } from "../api/client";
import { FilePicker } from "./FilePicker";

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
  error: string | null;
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

  useEffect(() => {
    if (!open || busy) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, busy, onClose]);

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
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(e) => {
        if (!busy && e.target === e.currentTarget) onClose();
      }}
    >
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-lg space-y-4 rounded-lg bg-white p-6 shadow-xl"
      >
        <div>
          <h2 className="text-lg font-semibold text-slate-900">{title}</h2>
          <p className="mt-1 text-sm text-slate-600">{helpText}</p>
        </div>

        {rosterError ? (
          <p role="alert" className="text-sm text-red-700">
            {rosterError}
          </p>
        ) : null}

        <label className="block text-sm font-medium text-slate-700">
          Student
          <select
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            value={enrollmentId}
            onChange={(e) => setEnrollmentId(e.target.value)}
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
        </label>

        <div className="block text-sm font-medium text-slate-700">
          File
          <div className="mt-1">
            <FilePicker
              accept={accept}
              label="Choose file"
              fileName={file?.name ?? null}
              onChange={(files) => setFile(files[0] ?? null)}
            />
          </div>
        </div>

        {showRequirements ? (
          <label className="block text-sm font-medium text-slate-700">
            Additional requirements (optional)
            <textarea
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 font-mono text-xs"
              rows={3}
              value={requirements}
              onChange={(e) => setRequirements(e.target.value)}
              placeholder="One package per line"
            />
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
              <span className="block text-xs text-slate-500">
                Uncheck to submit late without deducting points.
              </span>
            </span>
          </label>
        ) : null}

        {error ? (
          <p role="alert" className="text-sm text-red-700">
            {error}
          </p>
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
