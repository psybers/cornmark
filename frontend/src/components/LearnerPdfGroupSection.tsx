import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  addLearnerPdfGroupMember,
  getLearnerPdfGroup,
  removeLearnerPdfGroupMember,
  type LearnerPdfGroupDocument,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

/**
 * Learner group management for a group-enabled PDF assignment (ADR 0064
 * parity with code projects): shows the caller's group, lets them add
 * roster classmates (auto-creating the group), and remove other members.
 * Self-removal is not offered — the API rejects it.
 */
export function LearnerPdfGroupSection({
  courseId,
  pdfId,
  enabled,
  onChanged,
}: {
  courseId: string;
  pdfId: number;
  enabled: boolean;
  /** Called after a successful membership mutation — the submission
   * subject resolves group-first, so attempt history/availability
   * must be refetched (same contract as the code-project section). */
  onChanged?: () => void;
}) {
  const [doc, setDoc] = useState<LearnerPdfGroupDocument | null>(null);
  const [candidateId, setCandidateId] = useState("");
  const [confirmRemoveId, setConfirmRemoveId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const fieldTargets: FieldErrorTargets = {
    enrollment_id: { id: "pdf-group-candidate", label: "Add a classmate" },
  };
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Group update failed.");

  const load = useCallback(async () => {
    try {
      setDoc(await getLearnerPdfGroup(courseId, pdfId));
      setLoadError(null);
    } catch (e) {
      // A 404 means the caller lost eligibility — hide the section.
      if (e instanceof ApiError && e.status === 404) {
        setDoc(null);
      } else {
        setLoadError(errorDetail(e, "Failed to load group."));
      }
    }
  }, [courseId, pdfId]);

  useEffect(() => {
    if (enabled) {
      void Promise.resolve().then(load);
    }
  }, [enabled, load]);

  async function handleAdd() {
    const enrollmentId = Number(candidateId);
    if (!Number.isInteger(enrollmentId)) return;
    setBusy(true);
    clearErrors();
    try {
      setDoc(await addLearnerPdfGroupMember(courseId, pdfId, enrollmentId));
      setCandidateId("");
      onChanged?.();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to add member.");
      void load();
    } finally {
      setBusy(false);
    }
  }

  async function handleRemove(enrollmentId: number) {
    setBusy(true);
    clearErrors();
    try {
      setDoc(await removeLearnerPdfGroupMember(courseId, pdfId, enrollmentId));
      setConfirmRemoveId(null);
      onChanged?.();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to remove member.");
      setConfirmRemoveId(null);
      void load();
    } finally {
      setBusy(false);
    }
  }

  if (!enabled || !doc?.enabled) return null;

  const groupAtMax =
    doc.group !== null &&
    doc.group_max_size !== null &&
    doc.group.members.length >= doc.group_max_size;

  return (
    <section
      aria-labelledby="pdf-group-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <h2 id="pdf-group-heading" className="text-lg font-semibold">
        Your group
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Groups of up to {doc.group_max_size ?? "—"} submit one shared PDF:
        every member sees the shared attempts, and the group receives one grade.
      </p>
      {doc.group ? (
        <ul className="mt-3 space-y-1">
          {doc.group.members.map((m) => (
            <li
              key={m.enrollment_id}
              className="flex items-center justify-between text-sm"
            >
              <span>
                {m.name}
                {m.enrollment_id === doc.enrollment_id ? (
                  <span className="ml-1 text-xs text-slate-500">(you)</span>
                ) : null}
              </span>
              {m.enrollment_id !== doc.enrollment_id ? (
                confirmRemoveId === m.enrollment_id ? (
                  <span className="flex items-center gap-2 text-xs">
                    <span className="text-red-700">Remove {m.name}?</span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setConfirmRemoveId(null);
                        void handleRemove(m.enrollment_id);
                      }}
                      className="font-medium text-red-700 hover:underline disabled:opacity-50"
                    >
                      Confirm
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmRemoveId(null)}
                      className="text-slate-600 hover:underline"
                    >
                      Keep
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setConfirmRemoveId(m.enrollment_id)}
                    aria-label={`Remove ${m.name}`}
                    className="text-xs text-red-600 hover:underline disabled:opacity-50"
                  >
                    Remove
                  </button>
                )
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-3 text-sm text-slate-500">
          You are not in a group — your submission is individual.
        </p>
      )}
      {doc.candidates.length > 0 ? (
        <div className="mt-3 flex items-end gap-2">
          <div className="flex-1">
            <label htmlFor="pdf-group-candidate" className="block text-sm font-medium">
              Add a classmate
            </label>
            <select
              id="pdf-group-candidate"
              value={candidateId}
              onChange={(e) => {
                setCandidateId(e.target.value);
                clearFieldError("enrollment_id");
              }}
              {...fieldErrorProps("pdf-group-candidate", fieldErrors.enrollment_id)}
              disabled={busy || groupAtMax}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
            >
              <option value="">Select a student…</option>
              {doc.candidates.map((c) => (
                <option key={c.enrollment_id} value={c.enrollment_id}>
                  {c.name}
                </option>
              ))}
            </select>
            <FieldErrors id="pdf-group-candidate" messages={fieldErrors.enrollment_id} />
          </div>
          <button
            type="button"
            disabled={busy || candidateId === "" || groupAtMax}
            onClick={() => void handleAdd()}
            className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            {doc.group ? "Add" : "Start group"}
          </button>
        </div>
      ) : null}
      {groupAtMax ? (
        <p className="mt-2 text-xs text-slate-500">
          This group is full ({doc.group?.members.length ?? 0}/{doc.group_max_size}).
        </p>
      ) : null}
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError ?? loadError} className="mt-2 text-sm text-red-700" />
    </section>
  );
}
