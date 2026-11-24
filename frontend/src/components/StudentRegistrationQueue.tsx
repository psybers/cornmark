import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  approveCourseRegistration,
  listAllCourseRegistrations,
  rejectCourseRegistration,
  revokeCourseRegistration,
  type RosterEnrollment,
  type StudentRegistration,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "./states";

function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    const fieldErrors = err.fieldErrors
      ? Object.entries(err.fieldErrors)
          .map(([field, messages]) => `${field}: ${messages.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${err.message} (${fieldErrors})` : err.message;
  }
  return "The action failed. Please try again.";
}

const DECIDED_LABEL: Record<string, string> = {
  approved: "Approved",
  rejected: "Rejected",
  revoked: "Revoked",
};

type PendingAction = "reject" | "revoke";

interface StudentRegistrationQueueProps {
  courseId: string;
  /** Cached roster enrollments the instructor may link an approval to. */
  enrollments: RosterEnrollment[];
}

/**
 * Instructor-only student-registration queue for the course roster page
 * (P14-03, ADR 0038). Approval requires an explicit roster-enrollment
 * selection — the claimed email/name is never used to infer the link.
 * Rendered only for instructors; the API independently returns 403 to TAs.
 */
export function StudentRegistrationQueue({
  courseId,
  enrollments,
}: StudentRegistrationQueueProps) {
  const [registrations, setRegistrations] = useState<StudentRegistration[] | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [selections, setSelections] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState<{
    registrationId: string;
    action: PendingAction;
  } | null>(null);

  const load = useCallback(async () => {
    try {
      const rows = await listAllCourseRegistrations(courseId);
      setRegistrations(rows);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load registrations.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function runAction(
    registration: StudentRegistration,
    action: () => Promise<StudentRegistration>,
  ) {
    setBusyId(registration.id);
    setRowErrors((prev) => {
      const next = { ...prev };
      delete next[registration.id];
      return next;
    });
    try {
      await action();
      setConfirming(null);
      await load();
    } catch (e) {
      // Stale-state conflicts (409) and validation failures surface inline;
      // reload so a concurrently-decided row reflects its real status.
      setRowErrors((prev) => ({ ...prev, [registration.id]: describeError(e) }));
      await load();
    } finally {
      setBusyId(null);
    }
  }

  function approve(registration: StudentRegistration) {
    const selected = selections[registration.id];
    const enrollmentId = selected ? Number(selected) : NaN;
    if (!Number.isInteger(enrollmentId)) return;
    void runAction(registration, () =>
      approveCourseRegistration(courseId, registration.id, enrollmentId),
    );
  }

  function confirmAction(registration: StudentRegistration, action: PendingAction) {
    setConfirming({ registrationId: registration.id, action });
  }

  function cancelConfirm() {
    setConfirming(null);
  }

  function decidedAction(registration: StudentRegistration, action: PendingAction) {
    void runAction(registration, () =>
      action === "reject"
        ? rejectCourseRegistration(courseId, registration.id)
        : revokeCourseRegistration(courseId, registration.id),
    );
  }

  if (error && !registrations) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!registrations) {
    return <LoadingState label="Loading student registrations…" />;
  }

  const pending = registrations.filter((r) => r.status === "pending");
  const decided = registrations.filter((r) => r.status !== "pending");
  const linkable = enrollments.filter((e) => e.state === "active");

  return (
    <section aria-labelledby="registrations-heading" className="space-y-4">
      <div>
        <h2 id="registrations-heading" className="text-lg font-semibold">
          Student registrations
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          {pending.length} pending · {decided.length} decided for this course
        </p>
      </div>

      {registrations.length === 0 ? (
        <EmptyState
          title="No student registrations"
          description="Student self-registrations for code projects appear here for review."
        />
      ) : (
        <>
          {pending.length > 0 ? (
            <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50">
                  <tr>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Claimed name
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Email
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Submitted
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Link to roster enrollment
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {pending.map((r) => {
                    const busy = busyId === r.id;
                    const selected = selections[r.id] ?? "";
                    const isConfirming = confirming?.registrationId === r.id;
                    return (
                      <tr key={r.id} className="border-b border-slate-100 align-top last:border-0">
                        <td className="px-4 py-3">{r.name}</td>
                        <td className="px-4 py-3">{r.email}</td>
                        <td className="px-4 py-3">
                          {new Date(r.created_at).toLocaleString()}
                        </td>
                        <td className="px-4 py-3">
                          {linkable.length > 0 ? (
                            <select
                              aria-label={`Roster enrollment for ${r.name}`}
                              value={selected}
                              disabled={busy}
                              onChange={(e) =>
                                setSelections((prev) => ({
                                  ...prev,
                                  [r.id]: e.target.value,
                                }))
                              }
                              className="rounded border border-slate-300 px-2 py-1 text-sm"
                            >
                              <option value="">Select an enrollment…</option>
                              {linkable.map((e) => (
                                <option key={e.id} value={e.id}>
                                  {e.student_name}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <span className="text-amber-700">
                              No active roster enrollments — sync the roster first.
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              disabled={busy || !selected || linkable.length === 0}
                              onClick={() => approve(r)}
                              className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                            >
                              {busy ? "Working…" : "Approve"}
                            </button>
                            {isConfirming && confirming.action === "reject" ? (
                              <>
                                <span className="text-xs text-slate-600">
                                  Reject this registration?
                                </span>
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => decidedAction(r, "reject")}
                                  className="rounded bg-red-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-800 disabled:opacity-50"
                                >
                                  Confirm reject
                                </button>
                                <button
                                  type="button"
                                  onClick={cancelConfirm}
                                  className="rounded px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
                                >
                                  Cancel
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => confirmAction(r, "reject")}
                                className="rounded px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                              >
                                Reject
                              </button>
                            )}
                          </div>
                          {rowErrors[r.id] ? (
                            <p role="alert" className="mt-1 text-xs text-red-700">
                              {rowErrors[r.id]}
                            </p>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}

          {decided.length > 0 ? (
            <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50">
                  <tr>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Claimed name
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Email
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Status
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Linked enrollment
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Decided
                    </th>
                    <th scope="col" className="px-4 py-3 font-semibold">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {decided.map((r) => {
                    const busy = busyId === r.id;
                    const isConfirming =
                      confirming?.registrationId === r.id &&
                      confirming.action === "revoke";
                    return (
                      <tr key={r.id} className="border-b border-slate-100 align-top last:border-0">
                        <td className="px-4 py-3">{r.name}</td>
                        <td className="px-4 py-3">{r.email}</td>
                        <td className="px-4 py-3">
                          <span
                            className={
                              r.status === "approved"
                                ? "font-medium text-emerald-800"
                                : "font-medium text-slate-600"
                            }
                          >
                            {DECIDED_LABEL[r.status] ?? r.status}
                          </span>
                        </td>
                        <td className="px-4 py-3">
                          {r.enrollment ? r.enrollment.student_name : "—"}
                        </td>
                        <td className="px-4 py-3 text-slate-600">
                          {r.decided_at
                            ? `${new Date(r.decided_at).toLocaleString()}${
                                r.decided_by_email ? ` by ${r.decided_by_email}` : ""
                              }`
                            : "—"}
                        </td>
                        <td className="px-4 py-3">
                          {r.status === "approved" ? (
                            isConfirming ? (
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="text-xs text-slate-600">
                                  Revoke access for this learner?
                                </span>
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => decidedAction(r, "revoke")}
                                  className="rounded bg-red-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-800 disabled:opacity-50"
                                >
                                  Confirm revoke
                                </button>
                                <button
                                  type="button"
                                  onClick={cancelConfirm}
                                  className="rounded px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
                                >
                                  Cancel
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => confirmAction(r, "revoke")}
                                className="rounded px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                              >
                                Revoke
                              </button>
                            )
                          ) : null}
                          {rowErrors[r.id] ? (
                            <p role="alert" className="mt-1 text-xs text-red-700">
                              {rowErrors[r.id]}
                            </p>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
