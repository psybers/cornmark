import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  approveCourseJoinRequest,
  listAllCourseJoinRequests,
  rejectCourseJoinRequest,
  revokeCourseJoinRequest,
  type CourseJoinRequest,
  type RosterEnrollment,
} from "../api/client";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { EmptyState, ErrorState, InlineError, LoadingState } from "./states";
import { Button } from "./Button";
import { ScrollRegion } from "./ScrollRegion";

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
  cancelled: "Cancelled",
};

type PendingAction = "reject" | "revoke";

interface StudentRegistrationQueueProps {
  courseId: string;
  /** Cached roster enrollments course staff may link an approval to. */
  enrollments: RosterEnrollment[];
  /** Course/LMS timezone for registration workflow timestamps. */
  timeZone?: string | null;
  /** Whether the course has an LMS connection. Disconnected courses have
   * no provider roster, so approval creates a CornMark-native enrollment
   * unless staff explicitly pick an existing active row (ADRs 0109/0130). */
  hasLms: boolean;
  /** Called after a join-request action reloads the queue, so the parent
   * page can refresh roster/member data that the action may have changed
   * (e.g. an approved learner appearing in the roster). */
  onChanged?: () => void;
}

/**
 * Course-staff student join-request queue for the course roster page
 * (P14-03, ADR 0038 + multi-course amendment + ADR 0128). Each row is a request to
 * join *this* course; approval requires an explicit roster-enrollment
 * selection on LMS-linked courses — the claimed email/name is never used
 * to infer the link. Disconnected courses may approve without a roster pick
 * (creating the learner's native enrollment) or explicitly pick an existing row.
 * Rendered for instructors and TAs; the API independently enforces that
 * course-staff boundary and rejects non-members.
 */
export function StudentRegistrationQueue({
  courseId,
  enrollments,
  timeZone = null,
  hasLms,
  onChanged,
}: StudentRegistrationQueueProps) {
  const [joinRequests, setJoinRequests] = useState<CourseJoinRequest[] | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [selections, setSelections] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState<{
    joinRequestId: string;
    action: PendingAction;
  } | null>(null);

  const load = useCallback(async () => {
    try {
      const rows = await listAllCourseJoinRequests(courseId);
      setJoinRequests(rows);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load join requests.");
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function runAction(
    joinRequest: CourseJoinRequest,
    action: () => Promise<CourseJoinRequest>,
  ) {
    setBusyId(joinRequest.id);
    setRowErrors((prev) => {
      const next = { ...prev };
      delete next[joinRequest.id];
      return next;
    });
    try {
      await action();
      setConfirming(null);
      await load();
      onChanged?.();
    } catch (e) {
      // Stale-state conflicts (409) and validation failures surface inline;
      // reload so a concurrently-decided row reflects its real status.
      setRowErrors((prev) => ({ ...prev, [joinRequest.id]: describeError(e) }));
      await load();
      onChanged?.();
    } finally {
      setBusyId(null);
    }
  }

  function approve(joinRequest: CourseJoinRequest) {
    const selected = selections[joinRequest.id];
    if (!hasLms && !selected) {
      void runAction(joinRequest, () =>
        approveCourseJoinRequest(courseId, joinRequest.id),
      );
      return;
    }
    const enrollmentId = selected ? Number(selected) : NaN;
    if (!Number.isInteger(enrollmentId)) return;
    void runAction(joinRequest, () =>
      approveCourseJoinRequest(courseId, joinRequest.id, enrollmentId),
    );
  }

  function confirmAction(joinRequest: CourseJoinRequest, action: PendingAction) {
    setConfirming({ joinRequestId: joinRequest.id, action });
  }

  function cancelConfirm() {
    setConfirming(null);
  }

  function decidedAction(joinRequest: CourseJoinRequest, action: PendingAction) {
    void runAction(joinRequest, () =>
      action === "reject"
        ? rejectCourseJoinRequest(courseId, joinRequest.id)
        : revokeCourseJoinRequest(courseId, joinRequest.id),
    );
  }

  if (error && !joinRequests) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!joinRequests) {
    return <LoadingState label="Loading join requests…" />;
  }

  const pending = joinRequests.filter((r) => r.status === "pending");
  const decided = joinRequests
    .filter((r) => r.status !== "pending")
    .sort(
      (a, b) =>
        new Date(b.decided_at ?? 0).getTime() -
        new Date(a.decided_at ?? 0).getTime(),
    );
  const linkable = enrollments.filter((e) => e.state === "active");

  return (
    <section aria-labelledby="join-requests-heading" className="space-y-4">
      <div>
        <h2 id="join-requests-heading" className="text-lg font-semibold">
          Student join requests
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          {pending.length} pending · {decided.length} decided for this course
        </p>
      </div>

      {joinRequests.length === 0 ? (
        <EmptyState
          title="No join requests"
          description="Students who join this course with its invite code appear here for review."
        />
      ) : (
        <>
          {pending.length > 0 ? (
            <ScrollRegion label="Pending join requests table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
              <table className="w-full text-left text-sm tabular-nums">
                <thead className="border-b border-slate-200 bg-slate-50">
                  <tr>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Claimed name
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Email
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Student ID
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Submitted
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      {hasLms ? "Link to roster enrollment" : "Enrollment"}
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {pending.map((r) => {
                    const busy = busyId === r.id;
                    const selected = selections[r.id] ?? "";
                    const isConfirming =
                      confirming?.joinRequestId === r.id &&
                      confirming.action === "reject";
                    return (
                      <tr key={r.id} className="border-b border-slate-100 align-top last:border-0">
                        <td className="px-3 py-2">
                          {r.name}
                          {r.auto_approved ? (
                            <span className="ml-2 rounded bg-sky-100 px-2 py-0.5 text-xs text-sky-800">
                              auto-approved
                            </span>
                          ) : null}
                        </td>
                        <td className="px-3 py-2">{r.email}</td>
                        <td className="px-3 py-2">{r.student_id || "—"}</td>
                        <td className="px-3 py-2">
                          {formatDateTimeInTimeZone(r.created_at, timeZone)}
                        </td>
                        <td className="px-3 py-2">
                          {linkable.length > 0 ? (
                            <div className="space-y-1">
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
                                <option value="">
                                  {hasLms
                                    ? "Select an enrollment…"
                                    : "Create a new native enrollment…"}
                                </option>
                                {linkable.map((e) => (
                                  <option key={e.id} value={e.id}>
                                    {e.student_name}
                                    {e.manually_added ? " (manual)" : ""}
                                  </option>
                                ))}
                              </select>
                              {!hasLms ? (
                                <p className="max-w-xs text-xs text-slate-600">
                                  Choose an existing row only after verifying identity;
                                  otherwise approval creates a new native row.
                                </p>
                              ) : null}
                            </div>
                          ) : !hasLms ? (
                            <span className="text-slate-600">
                              No LMS roster — approval adds the learner directly.
                            </span>
                          ) : (
                            <span className="text-amber-700">
                              No active roster enrollments — sync the roster first.
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              variant="primary"
                              size="md"
                              type="button"
                              disabled={
                                busy || (hasLms && (!selected || linkable.length === 0))
                              }
                              onClick={() => approve(r)}
                            >
                              {busy ? "Working…" : "Approve"}
                            </Button>
                            {isConfirming ? (
                              <>
                                <span className="text-xs text-slate-600">
                                  Reject this join request?
                                </span>
                                <Button
                                  variant="danger"
                                  size="md"
                                  type="button"
                                  disabled={busy}
                                  onClick={() => decidedAction(r, "reject")}
                                >
                                  Confirm reject
                                </Button>
                                <Button
                                  variant="subtle"
                                  size="md"
                                  type="button"
                                  onClick={cancelConfirm}
                                >
                                  Cancel
                                </Button>
                              </>
                            ) : (
                              <Button variant="subtle" size="md" className="text-red-700 hover:bg-red-100"
                                disabled={busy}
                                onClick={() => confirmAction(r, "reject")}
                              >
                                Reject
                              </Button>
                            )}
                          </div>
                          {rowErrors[r.id] ? (
                            <InlineError size="xs" className="mt-1">
                              {rowErrors[r.id]}
                            </InlineError>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </ScrollRegion>
          ) : null}

          {decided.length > 0 ? (
            <ScrollRegion label="Decided join requests table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
              <table className="w-full text-left text-sm tabular-nums">
                <thead className="border-b border-slate-200 bg-slate-50">
                  <tr>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Claimed name
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Email
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Student ID
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Status
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Linked enrollment
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Decided
                    </th>
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {decided.map((r) => {
                    const busy = busyId === r.id;
                    const isConfirming =
                      confirming?.joinRequestId === r.id &&
                      confirming.action === "revoke";
                    return (
                      <tr key={r.id} className="border-b border-slate-100 align-top last:border-0">
                        <td className="px-3 py-2">
                          {r.name}
                          {r.auto_approved ? (
                            <span className="ml-2 rounded bg-sky-100 px-2 py-0.5 text-xs text-sky-800">
                              auto-approved
                            </span>
                          ) : null}
                        </td>
                        <td className="px-3 py-2">{r.email}</td>
                        <td className="px-3 py-2">{r.student_id || "—"}</td>
                        <td className="px-3 py-2">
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
                        <td className="px-3 py-2">
                          {r.enrollment ? r.enrollment.student_name : "—"}
                        </td>
                        <td className="px-3 py-2 text-slate-600">
                          {r.decided_at
                            ? `${formatDateTimeInTimeZone(r.decided_at, timeZone)}${
                                r.decided_by_email ? ` by ${r.decided_by_email}` : ""
                              }`
                            : "—"}
                        </td>
                        <td className="px-3 py-2">
                          {r.status === "approved" ? (
                            isConfirming ? (
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="text-xs text-slate-600">
                                  Revoke access for this learner in this course?
                                </span>
                                <Button
                                  variant="danger"
                                  size="md"
                                  type="button"
                                  disabled={busy}
                                  onClick={() => decidedAction(r, "revoke")}
                                >
                                  Confirm revoke
                                </Button>
                                <Button
                                  variant="subtle"
                                  size="md"
                                  type="button"
                                  onClick={cancelConfirm}
                                >
                                  Cancel
                                </Button>
                              </div>
                            ) : (
                              <Button variant="subtle" size="md" className="text-red-700 hover:bg-red-100"
                                disabled={busy}
                                onClick={() => confirmAction(r, "revoke")}
                              >
                                Revoke
                              </Button>
                            )
                          ) : null}
                          {rowErrors[r.id] ? (
                            <InlineError size="xs" className="mt-1">
                              {rowErrors[r.id]}
                            </InlineError>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </ScrollRegion>
          ) : null}
        </>
      )}
    </section>
  );
}
