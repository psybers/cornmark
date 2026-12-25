import { useCallback, useEffect, useRef, useState } from "react";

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
import { Button } from "./Button";
import { StatusText } from "./StatusText";
import { useObserverContext } from "../lib/observer";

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
  const observer = useObserverContext();
  const [doc, setDoc] = useState<LearnerPdfGroupDocument | null>(null);
  const [candidateId, setCandidateId] = useState("");
  const [confirmAddId, setConfirmAddId] = useState<number | null>(null);
  const [confirmRemoveId, setConfirmRemoveId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // Inline confirm keyboard contract (mirroring ConfirmAction): focus moves
  // to the confirm control when the prompt opens and back to the Remove
  // trigger on cancel; Escape cancels. After a completed removal the row is
  // gone, so focus lands on the section heading instead of the body.
  const removeTriggerRefs = useRef(new Map<number, HTMLButtonElement>());
  const removeConfirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreRemoveFocusRef = useRef<number | null>(null);
  const addTriggerRef = useRef<HTMLButtonElement | null>(null);
  const addConfirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreAddFocusRef = useRef(false);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  useEffect(() => {
    if (confirmAddId !== null) {
      addConfirmRef.current?.focus();
    } else if (restoreAddFocusRef.current) {
      restoreAddFocusRef.current = false;
      addTriggerRef.current?.focus();
    }
  }, [confirmAddId]);
  useEffect(() => {
    if (confirmRemoveId !== null) {
      removeConfirmRef.current?.focus();
    } else if (restoreRemoveFocusRef.current !== null) {
      const id = restoreRemoveFocusRef.current;
      restoreRemoveFocusRef.current = null;
      removeTriggerRefs.current.get(id)?.focus();
    }
  }, [confirmRemoveId]);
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

  async function handleAdd(enrollmentId: number) {
    if (!Number.isInteger(enrollmentId)) return;
    setBusy(true);
    clearErrors();
    setNotice(null);
    try {
      const added = await addLearnerPdfGroupMember(courseId, pdfId, enrollmentId);
      setDoc(added);
      setCandidateId("");
      setConfirmAddId(null);
      const addedName = added.group?.members.find((m) => m.enrollment_id === enrollmentId)?.name;
      setNotice(addedName ? `${addedName} added to your group.` : "Member added to your group.");
      headingRef.current?.focus();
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
    setNotice(null);
    const removedName = doc?.group?.members.find(
      (m) => m.enrollment_id === enrollmentId,
    )?.name;
    try {
      setDoc(await removeLearnerPdfGroupMember(courseId, pdfId, enrollmentId));
      setConfirmRemoveId(null);
      setNotice(
        removedName
          ? `${removedName} removed from your group.`
          : "Member removed from your group.",
      );
      headingRef.current?.focus();
      onChanged?.();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to remove member.");
      // Keep the confirm open on failure: focus stays on the Confirm
      // control (which would otherwise unmount and drop focus to the
      // body) and the member can retry or cancel out with Keep.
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
      <h2 id="pdf-group-heading" ref={headingRef} tabIndex={-1} className="text-lg font-semibold focus:outline-2 focus:outline-sky-600">
        Your group
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Groups of up to {doc.group_max_size ?? "—"} submit one shared PDF:
        every member sees the shared attempts, and the group receives one grade.
      </p>
      {/* Persistently mounted live region: text updates in place so
          screen readers reliably announce group changes. */}
      <StatusText
        tone="polite"
        className={`mt-1 text-sm font-medium empty:m-0 ${
          busy ? "text-slate-700" : "text-emerald-700"
        }`}
      >
        {busy
          ? "Updating group membership…"
          : notice ?? ""}
      </StatusText>
      {doc.group ? (
        <>
          <ul className="mt-3 space-y-1">
            {doc.group.members.map((m) => (
              <li
                key={m.enrollment_id}
                className="flex items-center justify-between text-sm"
              >
                <span>
                  {m.name}
                  {m.enrollment_id === doc.enrollment_id ? (
                    <span className="ml-1 text-xs text-slate-600">(you)</span>
                  ) : null}
                </span>
                {!observer && m.enrollment_id !== doc.enrollment_id ? (
                  confirmRemoveId === m.enrollment_id ? (
                    <span
                      className="flex flex-wrap items-center gap-2 text-xs"
                      onKeyDown={(event) => {
                        if (event.key === "Escape" && !busy) {
                          restoreRemoveFocusRef.current = m.enrollment_id;
                          setConfirmRemoveId(null);
                        }
                      }}
                    >
                      <span id={`pdf-group-remove-copy-${m.enrollment_id}`} className="text-red-700">
                        Remove {m.name}? They will lose access to this group’s shared submissions,
                        and membership determines who receives the group’s grade. If you need to
                        leave, ask another member or course staff to remove you.
                      </span>
                      <Button variant="textDanger" size="sm"
                        ref={removeConfirmRef}
                        type="button"
                        disabled={busy}
                        aria-describedby={`pdf-group-remove-copy-${m.enrollment_id}`}
                        onClick={() => {
                          void handleRemove(m.enrollment_id);
                        }}
                      >
                        {busy ? "Removing…" : "Confirm"}
                      </Button>
                      <Button variant="subtle" size="sm"
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          restoreRemoveFocusRef.current = m.enrollment_id;
                          setConfirmRemoveId(null);
                        }}
                      >
                        Keep
                      </Button>
                    </span>
                  ) : (
                    <Button variant="textDanger" size="xs"
                      type="button"
                      ref={(el) => {
                        if (el) removeTriggerRefs.current.set(m.enrollment_id, el);
                        else removeTriggerRefs.current.delete(m.enrollment_id);
                      }}
                      disabled={busy}
                      onClick={() => setConfirmRemoveId(m.enrollment_id)}
                      aria-label={`Remove ${m.name}`}
                      aria-expanded={confirmRemoveId === m.enrollment_id}
                    >
                      Remove
                    </Button>
                  )
                ) : null}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-600">
            You can’t leave this group yourself. Ask another member or course staff to remove you;
            contact course staff if a submitted group needs a membership correction.
          </p>
        </>
      ) : (
        <p className="mt-3 text-sm text-slate-600">
          You are not in a group — your submission is individual.
        </p>
      )}
      {!observer && doc.candidates.length > 0 ? (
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
                // Changing the candidate invalidates an open confirmation
                // (its copy names the previous choice). Focus stays in the
                // select — no restoration needed.
                setConfirmAddId(null);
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
          {confirmAddId === null ? (
            <Button
              variant="primary"
              size="md"
              type="button"
              ref={addTriggerRef}
              disabled={busy || candidateId === "" || groupAtMax}
              onClick={() => setConfirmAddId(Number(candidateId))}
            >
              {doc.group ? "Add" : "Start group"}
            </Button>
          ) : (
            <span
              className="flex flex-wrap items-center gap-2"
              onKeyDown={(event) => {
                if (event.key === "Escape" && !busy) {
                  restoreAddFocusRef.current = true;
                  setConfirmAddId(null);
                }
              }}
            >
              <span id="pdf-group-add-copy" className="basis-full text-xs text-slate-700">
                {doc.group ? "Confirm" : "Start"} a shared PDF group with{" "}
                {doc.candidates.find((c) => c.enrollment_id === confirmAddId)?.name}. They will
                be able to see the group’s shared submissions and attempts and will share its
                grade. If you need to leave this group, ask another member or course staff to
                remove you.
              </span>
              <Button
                variant="primary"
                size="md"
                type="button"
                ref={addConfirmRef}
                disabled={busy}
                aria-describedby="pdf-group-add-copy"
                onClick={() => void handleAdd(confirmAddId)}
              >
                {busy ? "Adding…" : "Confirm add"}
              </Button>
              <Button
                variant="subtle"
                size="md"
                type="button"
                disabled={busy}
                onClick={() => {
                  restoreAddFocusRef.current = true;
                  setConfirmAddId(null);
                }}
              >
                Cancel
              </Button>
            </span>
          )}
        </div>
      ) : null}
      {groupAtMax ? (
        <p className="mt-2 text-xs text-slate-600">
          This group is full ({doc.group?.members.length ?? 0}/{doc.group_max_size}).
        </p>
      ) : null}
      {!doc.group ? (
        <p className="mt-2 text-xs text-slate-600">
          Starting a group makes the selected classmate a member. Group members can see shared PDF
          submissions and attempts and receive one group grade.
        </p>
      ) : null}
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError ?? loadError} className="mt-2 text-sm text-red-700" />
    </section>
  );
}
