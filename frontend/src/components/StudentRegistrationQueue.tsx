import { useCallback, useEffect, useRef, useState } from "react";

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

function normalizeComparison(value: string | null | undefined): string {
  return (value ?? "").trim().toLowerCase();
}

type MatchKind = "exact" | "partial" | "different" | "missing";

function comparisonKind(
  claimed: string | null | undefined,
  rosterValue: string | null | undefined,
): MatchKind {
  const claim = normalizeComparison(claimed);
  const roster = normalizeComparison(rosterValue);
  if (!claim || !roster) return "missing";
  if (claim === roster) return "exact";
  // Partial matching is only a search/comparison cue. It never selects or
  // approves a roster row by itself; the staff choice remains explicit.
  if (
    claim.length >= 3 &&
    roster.length >= 3 &&
    (claim.includes(roster) || roster.includes(claim))
  ) {
    return "partial";
  }
  return "different";
}

function comparisonOutcome(
  claimed: string | null | undefined,
  rosterValue: string | null | undefined,
): string {
  const kind = comparisonKind(claimed, rosterValue);
  if (kind === "exact") return "exact match";
  if (kind === "partial") return "partial match";
  if (kind === "different") return "different values";
  return "missing value — cannot compare";
}

interface IdentifierComparison {
  kind: MatchKind;
  locations: string[];
}

/** Compare one claimed identifier with both roster identifier fields. ADR
 * 0110 treats login ID and SIS ID as valid evidence for either the claimed
 * email or the claimed student ID; limiting evidence to same-field pairs
 * would misleadingly report valid cross-field matches as different. */
function identifierComparison(
  claimed: string | null | undefined,
  enrollment: RosterEnrollment,
): IdentifierComparison {
  const results = [
    { label: "login ID", value: enrollment.login_id },
    { label: "SIS ID", value: enrollment.sis_user_id },
  ].map((candidate) => ({
    ...candidate,
    kind: comparisonKind(claimed, candidate.value),
  }));
  if (!normalizeComparison(claimed) || results.every((r) => r.kind === "missing")) {
    return { kind: "missing", locations: [] };
  }
  const exact = results.filter((r) => r.kind === "exact").map((r) => r.label);
  if (exact.length > 0) return { kind: "exact", locations: exact };
  const partial = results.filter((r) => r.kind === "partial").map((r) => r.label);
  if (partial.length > 0) return { kind: "partial", locations: partial };
  return { kind: "different", locations: [] };
}

function identifierOutcome(comparison: IdentifierComparison): string {
  if (comparison.kind === "exact" || comparison.kind === "partial") {
    return `${comparison.kind} match in ${comparison.locations.join(" and ")}`;
  }
  if (comparison.kind === "different") return "different values";
  return "missing value — cannot compare";
}

function evidenceSummary(joinRequest: CourseJoinRequest, enrollment: RosterEnrollment): string {
  const pieces: string[] = [];
  const email = identifierComparison(joinRequest.email, enrollment);
  if (email.kind === "exact" || email.kind === "partial") {
    pieces.push(`email ${email.kind} in ${email.locations.join(" and ")}`);
  }
  const studentId = identifierComparison(joinRequest.student_id, enrollment);
  if (studentId.kind === "exact" || studentId.kind === "partial") {
    pieces.push(`student ID ${studentId.kind} in ${studentId.locations.join(" and ")}`);
  }
  const name = comparisonKind(joinRequest.name, enrollment.student_name);
  if (name === "exact" || name === "partial") pieces.push(`name ${name}`);
  return pieces.length > 0 ? `evidence: ${pieces.join(", ")}` : "no exact/partial claim evidence";
}

function present(value: string | null | undefined): string {
  return value?.trim() || "not recorded";
}

function rosterCandidateText(enrollment: RosterEnrollment): string {
  return [
    enrollment.student_name,
    `login ID ${present(enrollment.login_id)}`,
    `SIS ID ${present(enrollment.sis_user_id)}`,
    `provider ID ${present(enrollment.provider_user_id)}`,
    `section ${present(enrollment.section)}`,
    enrollment.manually_added ? "manual" : "provider",
    enrollment.state,
  ].join(" · ");
}

function rosterSearchText(enrollment: RosterEnrollment): string {
  return [
    enrollment.student_name,
    enrollment.login_id,
    enrollment.sis_user_id,
    enrollment.provider_user_id,
    enrollment.section,
    enrollment.manually_added ? "manual" : "provider",
    enrollment.state,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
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
  /** Optional router location values used to target overview hash links. */
  locationHash?: string;
  locationKey?: string;
}

interface RosterEnrollmentPickerProps {
  joinRequest: CourseJoinRequest;
  linkable: RosterEnrollment[];
  selected: string;
  query: string;
  busy: boolean;
  hasLms: boolean;
  onQueryChange: (value: string) => void;
  onSelectionChange: (value: string) => void;
}

function RosterEnrollmentPicker({
  joinRequest,
  linkable,
  selected,
  query,
  busy,
  hasLms,
  onQueryChange,
  onSelectionChange,
}: RosterEnrollmentPickerProps) {
  const normalizedQuery = query.trim().toLowerCase();
  const selectedEnrollment = linkable.find((e) => e.id === selected);
  const matching = normalizedQuery
    ? linkable.filter((e) => rosterSearchText(e).includes(normalizedQuery))
    : linkable;
  const selectionOutsideResults =
    selectedEnrollment && !matching.some((e) => e.id === selectedEnrollment.id);
  const visibleCandidates = selectionOutsideResults
    ? [selectedEnrollment, ...matching]
    : matching;
  const searchId = `join-candidate-search-${joinRequest.id}`;
  const selectId = `join-enrollment-select-${joinRequest.id}`;

  return (
    <div className="max-w-xl space-y-2">
      <div>
        <label htmlFor={searchId} className="block text-xs font-medium text-slate-700">
          Search roster candidates
        </label>
        <input
          id={searchId}
          type="search"
          aria-label={`Search roster candidates for ${joinRequest.name} (${joinRequest.email})`}
          value={query}
          disabled={busy}
          onChange={(e) => onQueryChange(e.target.value)}
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1 text-sm"
        />
        <p className="mt-1 text-xs text-slate-600" role="status" aria-live="polite">
          {normalizedQuery
            ? `${matching.length} of ${linkable.length} active candidates match the search${
                selectionOutsideResults ? "; the current selection remains available" : ""
              }.`
            : `${linkable.length} active candidates. Search compares name, login ID, SIS ID, provider ID, section, origin, and state.`}
        </p>
      </div>
      <div>
        <label htmlFor={selectId} className="block text-xs font-medium text-slate-700">
          Roster enrollment
        </label>
        <select
          id={selectId}
          aria-label={`Roster enrollment for ${joinRequest.name} (${joinRequest.email})`}
          value={selected}
          disabled={busy}
          onChange={(e) => onSelectionChange(e.target.value)}
          className="mt-1 w-full rounded border border-slate-300 px-2 py-1 text-sm"
        >
          <option value="">
            {hasLms ? "Select an enrollment…" : "Create a new native enrollment…"}
          </option>
          {visibleCandidates.map((e) => (
            <option key={e.id} value={e.id}>
              {rosterCandidateText(e)} · {evidenceSummary(joinRequest, e)}
            </option>
          ))}
        </select>
      </div>
      {selectedEnrollment ? (
        <div
          className="rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700"
          role="group"
          aria-label={`Selected roster comparison for ${joinRequest.name} (${joinRequest.email})`}
          aria-live="polite"
        >
          <p className="font-medium text-slate-900">
            Compare the claim with the selected roster row before approving.
          </p>
          <p className="mt-1">
            Match evidence is informational only; it does not infer or confirm identity.
          </p>
          <dl className="mt-2 space-y-1">
            <div>
              <dt className="inline font-medium">Email identifier evidence: </dt>
              <dd className="inline">
                claim {present(joinRequest.email)}; roster login ID {present(selectedEnrollment.login_id)}; roster SIS ID {present(selectedEnrollment.sis_user_id)} —{" "}
                {identifierOutcome(identifierComparison(joinRequest.email, selectedEnrollment))}
              </dd>
            </div>
            <div>
              <dt className="inline font-medium">Student ID evidence: </dt>
              <dd className="inline">
                claim {present(joinRequest.student_id)}; roster login ID {present(selectedEnrollment.login_id)}; roster SIS ID {present(selectedEnrollment.sis_user_id)} —{" "}
                {identifierOutcome(identifierComparison(joinRequest.student_id, selectedEnrollment))}
              </dd>
            </div>
            <div>
              <dt className="inline font-medium">Name similarity: </dt>
              <dd className="inline">
                claim {present(joinRequest.name)}; roster {present(selectedEnrollment.student_name)} —{" "}
                {comparisonOutcome(joinRequest.name, selectedEnrollment.student_name)}
              </dd>
            </div>
            <div>
              <dt className="inline font-medium">Selected roster row: </dt>
              <dd className="inline">{rosterCandidateText(selectedEnrollment)}</dd>
            </div>
          </dl>
        </div>
      ) : (
        <p className="text-xs text-slate-600">
          {hasLms
            ? "Choose a roster row only after comparing the claimed email and student ID with its identifiers."
            : "Choose an existing row only after verifying identity; otherwise approval creates a new native row."}
        </p>
      )}
    </div>
  );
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
  locationHash = "",
  locationKey = "",
}: StudentRegistrationQueueProps) {
  const [joinRequests, setJoinRequests] = useState<CourseJoinRequest[] | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [selections, setSelections] = useState<Record<string, string>>({});
  const [candidateQueries, setCandidateQueries] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState<{
    joinRequestId: string;
    action: PendingAction;
  } | null>(null);
  const sectionRef = useRef<HTMLElement | null>(null);
  const targetedNavigationRef = useRef<string | null>(null);
  const navigationKey = `${locationKey}:${locationHash}`;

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

  // Overview hash links target this asynchronously loaded panel. Wait for
  // the first successful render, then move focus/scroll exactly once for
  // that navigation; later queue refreshes must not steal focus again.
  useEffect(() => {
    if (locationHash !== "#student-join-requests" || joinRequests === null) return;
    if (targetedNavigationRef.current === navigationKey) return;
    const target = sectionRef.current;
    if (!target) return;
    targetedNavigationRef.current = navigationKey;
    if (typeof target.scrollIntoView === "function") target.scrollIntoView();
    target.focus({ preventScroll: true });
  }, [joinRequests, locationHash, navigationKey]);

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
    <section
      ref={sectionRef}
      id="student-join-requests"
      tabIndex={-1}
      aria-labelledby="join-requests-heading"
      className="space-y-4 focus-visible:outline-2 focus-visible:outline-sky-600"
    >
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
                            <RosterEnrollmentPicker
                              joinRequest={r}
                              linkable={linkable}
                              selected={selected}
                              query={candidateQueries[r.id] ?? ""}
                              busy={busy}
                              hasLms={hasLms}
                              onQueryChange={(value) =>
                                setCandidateQueries((prev) => ({
                                  ...prev,
                                  [r.id]: value,
                                }))
                              }
                              onSelectionChange={(value) =>
                                setSelections((prev) => ({
                                  ...prev,
                                  [r.id]: value,
                                }))
                              }
                            />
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
