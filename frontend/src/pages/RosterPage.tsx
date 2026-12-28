import { useCallback, useEffect, useState } from "react";
import { useLocation, useParams, useSearchParams } from "react-router";

import {
  getCourse,
  listAllCourseMembers,
  listAllRoster,
  listAllRosterStaff,
  listCourseObservers,
  reviewRosterChanges,
  type CourseMember,
  type CourseObserverGrant,
  type ManualRosterAddResponse,
  type RosterEnrollment,
  type RosterReviewChange,
  type RosterReviewRequest,
  type StaffEnrollment,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { PageHeader, PageState } from "../components/PageHeader";
import { CourseInvitePanel } from "../components/CourseInvitePanel";
import { ManualRosterAddDialog } from "../components/ManualRosterAddDialog";
import {
  DeleteRosterPersonDialog,
  EditStaffRosterDialog,
  EditStudentRosterDialog,
  type DeleteRosterTarget,
  type RosterStaffRow,
} from "../components/RosterManagementDialogs";
import { StudentRegistrationQueue } from "../components/StudentRegistrationQueue";
import { ObserverRosterPanel } from "../components/ObserverRosterPanel";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { InlineRouterLink } from "../components/InlineLink";
import { ScrollRegion } from "../components/ScrollRegion";
import { MATRIX_PAGE_SIZE, MatrixPagination, totalMatrixPages } from "../components/MatrixPagination";
import { visibleLearnerEnrollments } from "../lib/rosterVisibility";

function missingIds(e: RosterEnrollment): string[] {
  const missing: string[] = [];
  if (!e.sis_user_id) missing.push("SIS ID");
  if (!e.login_id) missing.push("login ID");
  return missing;
}

const REVIEW_FIELD_LABELS: Record<RosterReviewChange["field"], string> = {
  name: "Name",
  sis_user_id: "SIS ID",
  login_id: "Login ID",
  state: "State",
  section: "Section",
};

function reviewChangeValue(change: RosterReviewChange, value: string | null): string {
  if (value === null) return "missing";
  if (change.field === "state") {
    if (value === "active") return "Active";
    if (value === "inactive") return "Inactive";
  }
  return value;
}

function formatReviewChange(change: RosterReviewChange): string {
  return `${REVIEW_FIELD_LABELS[change.field]}: ${reviewChangeValue(change, change.previous)} → ${reviewChangeValue(change, change.current)}`;
}

const ROLE_LABELS: Record<string, string> = {
  instructor: "Instructor",
  ta: "Teaching assistant",
  student: "Student",
};

function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role;
}

function memberDisplayName(member: CourseMember): string {
  const full = `${member.user.first_name} ${member.user.last_name}`.trim();
  return full || member.user.email;
}

function memberHasName(member: CourseMember): boolean {
  return `${member.user.first_name} ${member.user.last_name}`.trim() !== "";
}

type StaffRow = RosterStaffRow;

const ROSTER_FILTERS = ["all", "active", "inactive", "needs-review", "missing-ids"] as const;
type RosterFilter = (typeof ROSTER_FILTERS)[number];

function parseRosterFilter(value: string | null): RosterFilter {
  return ROSTER_FILTERS.includes(value as RosterFilter) ? (value as RosterFilter) : "all";
}

function rosterFilterPath(courseId: string, filter: RosterFilter): string {
  return `/courses/${courseId}/roster?filter=${filter}`;
}

function stateFilterForRosterFilter(filter: RosterFilter): string {
  if (filter === "needs-review") return "needs_review";
  if (filter === "missing-ids") return "missing_ids";
  return filter;
}

/**
 * Merge provider-reported staff (instructor/TA roster rows cached by
 * roster sync — works for every LMS adapter and LTI NRPS) with CornMark
 * course members. A provider staff row whose ``login_id`` matches a
 * member's email is the same person: one row, member role (CornMark is
 * authoritative for access), provider IDs/state.
 *
 * Provider role transitions (staff↔student) reconcile to one active and
 * one inactive row for the same ``provider_user_id``; the inactive side
 * is suppressed so the person appears once under their current role.
 */
function buildStaffRows(
  staff: StaffEnrollment[],
  members: CourseMember[],
  enrollments: RosterEnrollment[],
): { staffRows: StaffRow[]; visibleEnrollments: RosterEnrollment[] } {
  const enrollmentIds = new Set(enrollments.map((e) => e.provider_user_id));
  const visibleEnrollments = visibleLearnerEnrollments(enrollments, staff);
  const memberByEmail = new Map(members.map((m) => [m.user.email.toLowerCase(), m]));
  const matched = new Set<string>();
  const rows: StaffRow[] = staff
    .filter((s) => s.state === "active" || !enrollmentIds.has(s.provider_user_id))
    .map((s) => {
      const member = s.login_id ? memberByEmail.get(s.login_id.toLowerCase()) : undefined;
      if (member) matched.add(member.user.email.toLowerCase());
      // A matched member's profile name wins over the provider-reported
      // name (providers often report the login/email as the name); the
      // email moves to the small detail line like member-only rows.
      const named = member !== undefined && memberHasName(member);
      return {
        key: `staff-${s.id}`,
        name: named ? memberDisplayName(member) : s.name,
        detail: named ? member.user.email : null,
        role: member?.role ?? s.role,
        providerUserId: s.provider_user_id,
        sisUserId: s.sis_user_id ?? member?.sis_user_id ?? null,
        memberSisUserId: member?.sis_user_id ?? null,
        loginId: s.login_id,
        manuallyAdded: member?.manually_added ?? false,
        state: s.state,
        staffEnrollmentId: s.id,
        memberId: member?.id ?? null,
      };
    });
  for (const member of members) {
    if (matched.has(member.user.email.toLowerCase())) continue;
    rows.push({
      key: `member-${member.id}`,
      name: memberDisplayName(member),
      detail: memberHasName(member) ? member.user.email : null,
      role: member.role,
      providerUserId: null,
      sisUserId: member.sis_user_id,
      memberSisUserId: member.sis_user_id,
      loginId: member.user.email,
      manuallyAdded: member.manually_added,
      state: null,
      staffEnrollmentId: null,
      memberId: member.id,
    });
  }
  return {
    staffRows: rows.sort((a, b) => a.name.localeCompare(b.name)),
    visibleEnrollments,
  };
}

export function RosterPage() {
  usePageTitle("Course roster");
  const { courseId } = useParams<{ courseId: string }>();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const rosterFilterParam = searchParams.get("filter");
  const activeFilter = parseRosterFilter(rosterFilterParam);
  const hasValidRosterFilter =
    rosterFilterParam !== null &&
    ROSTER_FILTERS.includes(rosterFilterParam as RosterFilter);
  const [rows, setRows] = useState<RosterEnrollment[] | null>(null);
  const [learnerRows, setLearnerRows] = useState<RosterEnrollment[] | null>(null);
  const [staffRows, setStaffRows] = useState<StaffRow[] | null>(null);
  const [observerGrants, setObserverGrants] = useState<CourseObserverGrant[]>([]);
  const [isInstructor, setIsInstructor] = useState(false);
  const [canUpdateRoster, setCanUpdateRoster] = useState(false);
  const [canManageStudentJoins, setCanManageStudentJoins] = useState(false);
  const [hasLms, setHasLms] = useState(true);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [reviewPending, setReviewPending] = useState(false);
  const [addDialogOpen, setAddDialogOpen] = useState(false);
  const [addSuccess, setAddSuccess] = useState<string | null>(null);
  const [editingEnrollment, setEditingEnrollment] = useState<RosterEnrollment | null>(null);
  const [editingStaffRow, setEditingStaffRow] = useState<StaffRow | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DeleteRosterTarget | null>(null);
  const [rosterQuery, setRosterQuery] = useState("");
  const presetStateFilter = hasValidRosterFilter
    ? stateFilterForRosterFilter(activeFilter)
    : null;
  const roleParam = searchParams.get("role");
  const stateParam = searchParams.get("state");
  const roleFilter =
    presetStateFilter === null
      ? ["all", "student", "instructor", "ta"].includes(roleParam ?? "")
        ? (roleParam as string)
        : "all"
      : "student";
  const stateFilter =
    presetStateFilter ??
    (["all", "active", "inactive", "needs_review", "missing_ids"].includes(stateParam ?? "")
      ? (stateParam as string)
      : "all");
  const [rosterSort, setRosterSort] = useState("name_asc");
  const [learnerPage, setLearnerPage] = useState(1);

  function updateRosterFilters(action: () => void) {
    action();
    setLearnerPage(1);
  }

  function updateRosterAccessFilter(key: "role" | "state", value: string) {
    const next = new URLSearchParams(searchParams);
    // The simple ?filter=… attention links are entry-point presets. As soon
    // as staff choose a role/state control, the explicit control values become
    // the shareable URL state instead of silently diverging from that preset.
    const currentValues = { role: roleFilter, state: stateFilter };
    currentValues[key] = value;
    next.delete("filter");
    for (const [name, currentValue] of Object.entries(currentValues)) {
      if (currentValue === "all") next.delete(name);
      else next.set(name, currentValue);
    }
    setLearnerPage(1);
    setSearchParams(next);
  }

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, allRows, providerStaff, members] = await Promise.all([
        getCourse(courseId),
        listAllRoster(courseId),
        listAllRosterStaff(courseId),
        listAllCourseMembers(courseId),
      ]);
      const display = buildStaffRows(providerStaff, members, allRows);
      const observers =
        course.role === "instructor" ? await listCourseObservers(courseId) : [];
      setRows(allRows);
      setObserverGrants(observers);
      setLearnerRows(display.visibleEnrollments);
      setStaffRows(display.staffRows);
      setIsInstructor(course.role === "instructor");
      setCanUpdateRoster(course.can_update_roster);
      setCanManageStudentJoins(course.role === "instructor" || course.role === "ta");
      setHasLms(course.has_lms);
      setTimeZone(course.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load roster.");
    }
  }, [
    courseId,
    setRows,
    setObserverGrants,
    setLearnerRows,
    setStaffRows,
    setIsInstructor,
    setCanUpdateRoster,
    setCanManageStudentJoins,
    setHasLms,
    setTimeZone,
    setError,
  ]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const acknowledge = useCallback(
    async (body: RosterReviewRequest) => {
      if (!courseId || reviewPending) return;
      setReviewPending(true);
      setActionError(null);
      try {
        await reviewRosterChanges(courseId, body);
        await load();
      } catch (e) {
        setActionError(
          e instanceof Error ? e.message : "Could not clear the review flags.",
        );
      } finally {
        setReviewPending(false);
      }
    },
    [courseId, reviewPending, load, setReviewPending, setActionError],
  );


  const normalizedRosterQuery = rosterQuery.trim().toLowerCase();
  const matchesRosterQuery = (values: Array<string | null | undefined>) =>
    !normalizedRosterQuery ||
    values.some((value) => value?.toLowerCase().includes(normalizedRosterQuery));
  const filteredStaffRows = (staffRows ?? [])
    .filter((row) => {
      if (roleFilter === "student") return false;
      if (roleFilter !== "all" && row.role !== roleFilter) return false;
      if (stateFilter === "needs_review" || stateFilter === "missing_ids") return false;
      if (stateFilter === "active" && row.state === "inactive") return false;
      if (stateFilter === "inactive" && row.state !== "inactive") return false;
      return matchesRosterQuery([
        row.name,
        row.detail,
        row.providerUserId,
        row.sisUserId,
        row.loginId,
      ]);
    })
    .sort((a, b) =>
      rosterSort === "name_desc" ? b.name.localeCompare(a.name) : a.name.localeCompare(b.name),
    );
  const filteredLearnerRows = (learnerRows ?? [])
    .filter((row) => {
      if (roleFilter !== "all" && roleFilter !== "student") return false;
      if (stateFilter === "needs_review" && !row.needs_review) return false;
      if (stateFilter === "missing_ids" && missingIds(row).length === 0) return false;
      if ((stateFilter === "active" || stateFilter === "inactive") && row.state !== stateFilter) {
        return false;
      }
      return matchesRosterQuery([
        row.student_name,
        row.provider_user_id,
        row.sis_user_id,
        row.login_id,
        row.section,
      ]);
    })
    .sort((a, b) =>
      rosterSort === "name_desc"
        ? b.student_name.localeCompare(a.student_name)
        : a.student_name.localeCompare(b.student_name),
    );
  const currentLearnerPage = Math.min(learnerPage, totalMatrixPages(filteredLearnerRows.length));
  const pageLearnerRows = filteredLearnerRows.slice(
    (currentLearnerPage - 1) * MATRIX_PAGE_SIZE,
    currentLearnerPage * MATRIX_PAGE_SIZE,
  );

  if (error && (!rows || !learnerRows || !staffRows)) {
    return (
      <PageState title="Course roster">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!rows || !learnerRows || !staffRows) {
    return (
      <PageState title="Course roster">
        <LoadingState label="Loading roster…" />
      </PageState>
    );
  }

  const active = learnerRows.filter((r) => r.state === "active");
  const inactive = learnerRows.filter((r) => r.state === "inactive");
  const needsReview = learnerRows.filter((r) => r.needs_review);
  const missingCount = learnerRows.filter((r) => missingIds(r).length > 0).length;
  const filterLinks: { filter: RosterFilter; label: string; count: number }[] = [
    { filter: "all", label: "All learners", count: learnerRows.length },
    { filter: "active", label: "Active", count: active.length },
    { filter: "inactive", label: "Inactive", count: inactive.length },
    { filter: "needs-review", label: "Needs review", count: needsReview.length },
    { filter: "missing-ids", label: "Missing IDs", count: missingCount },
  ];
  const tableColumnCount = isInstructor || canUpdateRoster ? 8 : 7;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Course roster"
        description={
          <>
            {active.length} active learners · {inactive.length} inactive · {needsReview.length}{" "}
            need review · {staffRows.length} staff
          </>
        }
        actions={
          (isInstructor || canUpdateRoster) && courseId ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="primary" size="sm" onClick={() => setAddDialogOpen(true)}>
                Add person
              </Button>
              {canUpdateRoster && needsReview.length > 0 ? (
                <Button variant="secondary" size="sm"
                  disabled={reviewPending}
                  onClick={() => void acknowledge({ all_flagged: true })}
                >
                  Mark all reviewed
                </Button>
              ) : null}
            </div>
          ) : null
        }
      />

      {addSuccess ? (
        <p
          role="status"
          className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800"
        >
          {addSuccess}
        </p>
      ) : null}

      {actionError ? (
        <p
          role="alert"
          className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {actionError}
        </p>
      ) : null}

      {missingCount > 0 ? (
        <p role="status" className="text-sm text-amber-700">
          {missingCount} learner{missingCount === 1 ? "" : "s"} missing institutional
          identifiers — manual matching may be needed.{" "}
          {courseId ? (
            <InlineRouterLink to={rosterFilterPath(courseId, "missing-ids")}>
              Show rows missing IDs
            </InlineRouterLink>
          ) : null}
        </p>
      ) : null}

      {learnerRows.length > 0 && courseId ? (
        <nav aria-label="Learner roster filters" className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
          {filterLinks.map(({ filter, label, count }) => {
            const current =
              hasValidRosterFilter &&
              filter === activeFilter &&
              roleFilter === "student" &&
              stateFilter === stateFilterForRosterFilter(filter);
            return (
              <InlineRouterLink
                key={filter}
                to={rosterFilterPath(courseId, filter)}
                aria-current={current ? "true" : undefined}
                className={current ? "font-semibold" : undefined}
              >
                {label} ({count})
                {current ? <span aria-hidden="true"> — current filter</span> : null}
              </InlineRouterLink>
            );
          })}
        </nav>
      ) : null}

      {learnerRows.length === 0 && staffRows.length === 0 ? (
        <EmptyState
          title="No roster yet"
          description={
            hasLms
              ? "Students and staff appear here after a roster sync imports them from the LMS, or you can add people manually."
              : "Students appear here after you approve their join requests, or you can add people manually."
          }
        />
      ) : (
        <>
          <div className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4">
            <label className="text-sm">
              <span className="font-medium text-slate-700">Search roster</span>
              <input
                type="search"
                className="mt-1 block w-64 max-w-full rounded border border-slate-300 px-2 py-1"
                value={rosterQuery}
                onChange={(e) => updateRosterFilters(() => setRosterQuery(e.target.value))}
              />
            </label>
            <label className="text-sm">
              <span className="font-medium text-slate-700">Role</span>
              <select
                className="mt-1 block rounded border border-slate-300 px-2 py-1"
                value={roleFilter}
                onChange={(e) => updateRosterAccessFilter("role", e.target.value)}
              >
                <option value="all">All roles</option>
                <option value="student">Students</option>
                <option value="instructor">Instructors</option>
                <option value="ta">Teaching assistants</option>
              </select>
            </label>
            <label className="text-sm">
              <span className="font-medium text-slate-700">State</span>
              <select
                className="mt-1 block rounded border border-slate-300 px-2 py-1"
                value={stateFilter}
                onChange={(e) => updateRosterAccessFilter("state", e.target.value)}
              >
                <option value="all">Any state</option>
                <option value="active">Active</option>
                <option value="inactive">Inactive</option>
                <option value="needs_review">Needs review</option>
                <option value="missing_ids">Missing IDs</option>
              </select>
            </label>
            <p role="status" className="pb-1 text-sm text-slate-600">
              Showing {filteredLearnerRows.length} of {learnerRows.length} learners
              and {filteredStaffRows.length} of {staffRows.length} staff.
            </p>
          </div>
          {filteredLearnerRows.length === 0 && filteredStaffRows.length === 0 ? (
            <EmptyState
              title="No roster rows match"
              description="Adjust the search or filters to see roster rows."
            />
          ) : (
            <>
        <ScrollRegion label="Course roster table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th
                  scope="col"
                  aria-sort={rosterSort === "name_desc" ? "descending" : "ascending"}
                  className="px-3 py-2 text-left font-semibold"
                >
                  <Button
                    variant="text"
                    size="xs"
                    type="button"
                    aria-label={
                      rosterSort === "name_desc"
                        ? "Name, sorted Z–A. Activate to sort A–Z"
                        : "Name, sorted A–Z. Activate to sort Z–A"
                    }
                    className="-mx-2 -my-1 gap-1 whitespace-nowrap px-2 py-1 text-sm font-semibold"
                    onClick={() =>
                      updateRosterFilters(() =>
                        setRosterSort(rosterSort === "name_desc" ? "name_asc" : "name_desc"),
                      )
                    }
                  >
                    <span>Name</span>
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 10 6"
                      className="h-1.5 w-2.5 shrink-0 fill-current"
                    >
                      {rosterSort === "name_desc" ? (
                        <path d="M0 0h10L5 6Z" />
                      ) : (
                        <path d="M5 0l5 6H0Z" />
                      )}
                    </svg>
                  </Button>
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Role
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Provider ID
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  SIS ID
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Login ID
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Section
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  State
                </th>
                {isInstructor || canUpdateRoster ? (
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Actions
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {filteredStaffRows.map((s) => (
                <tr key={s.key} className="border-b border-slate-100">
                  <td className="px-3 py-2">
                    {s.name}
                    {s.detail ? (
                      <span className="ml-2 text-xs text-slate-600">{s.detail}</span>
                    ) : null}
                    {s.manuallyAdded ? (
                      <span className="ml-2 rounded bg-sky-100 px-2 py-0.5 text-xs text-sky-800">
                        Manual
                      </span>
                    ) : null}
                  </td>
                  <td className="px-3 py-2">
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                      {roleLabel(s.role)}
                    </span>
                  </td>
                  <td className="px-3 py-2 font-mono text-xs">
                    {s.providerUserId ?? "—"}
                  </td>
                  <td className="px-3 py-2 font-mono text-xs">{s.sisUserId ?? "—"}</td>
                  <td className="px-3 py-2 font-mono text-xs">{s.loginId ?? "—"}</td>
                  <td className="px-3 py-2 text-slate-600">—</td>
                  <td className="px-3 py-2">
                    {s.state === "active" ? (
                      <span className="text-slate-700">Active</span>
                    ) : s.state === "inactive" ? (
                      <span className="text-slate-600">Inactive</span>
                    ) : (
                      <span className="text-slate-600">—</span>
                    )}
                  </td>
                  {isInstructor || canUpdateRoster ? (
                    <td className="px-3 py-2">
                      {isInstructor ? (
                        <div className="flex justify-end gap-1">
                          <Button variant="secondary" size="xs" onClick={() => setEditingStaffRow(s)}>
                            Edit
                          </Button>
                          <Button
                            variant="danger"
                            size="xs"
                            onClick={() => setDeleteTarget({ kind: "staff", row: s })}
                          >
                            Delete
                          </Button>
                        </div>
                      ) : null}
                    </td>
                  ) : null}
                </tr>
              ))}
              {filteredLearnerRows.length === 0 && learnerRows.length > 0 ? (
                <tr className="border-b border-slate-100 last:border-0">
                  <td colSpan={tableColumnCount} className="px-3 py-2 text-sm text-slate-600">
                    No learners match this filter.{" "}
                    {courseId ? (
                      <InlineRouterLink to={rosterFilterPath(courseId, "all")}>
                        Show all learners
                      </InlineRouterLink>
                    ) : null}
                  </td>
                </tr>
              ) : null}
              {pageLearnerRows.map((r) => {
                const missing = missingIds(r);
                const latestReviewChange = r.review_changes.at(-1);
                return (
                  <tr key={r.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-3 py-2">
                      {r.student_name}
                      {r.needs_review ? (
                        <span className="ml-2 rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-800">
                          Changed — review
                        </span>
                      ) : null}
                      {r.manually_added ? (
                        <span className="ml-2 rounded bg-sky-100 px-2 py-0.5 text-xs text-sky-800">
                          Manual
                        </span>
                      ) : null}
                      {canUpdateRoster && r.needs_review ? (
                        <Button variant="secondary" size="xs" className="ml-2"
                          disabled={reviewPending}
                          onClick={() =>
                            void acknowledge({
                              enrollment_ids: [Number(r.id)],
                              all_flagged: false,
                            })
                          }
                        >
                          Mark reviewed
                        </Button>
                      ) : null}
                      {r.needs_review && latestReviewChange ? (
                        <div className="mt-1 max-w-md text-xs font-normal text-slate-600">
                          <p className="break-words">
                            <span className="font-medium text-slate-700">
                              Latest provider change:
                            </span>{" "}
                            {formatReviewChange(latestReviewChange)}
                          </p>
                          {r.review_changes.length > 1 ? (
                            <details className="mt-1">
                              <summary className="cursor-pointer text-sky-700 underline decoration-sky-400 underline-offset-2 focus-visible:outline-2 focus-visible:outline-sky-600">
                                All {r.review_changes.length} recorded changes
                              </summary>
                              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                                {r.review_changes.map((change, index) => (
                                  <li key={`${change.field}-${index}`} className="break-words">
                                    {formatReviewChange(change)}
                                  </li>
                                ))}
                              </ul>
                            </details>
                          ) : null}
                        </div>
                      ) : null}
                    </td>
                    <td className="px-3 py-2">
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                        {roleLabel("student")}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-xs">
                      {r.manually_added ? "—" : r.provider_user_id}
                    </td>
                    <td className="px-3 py-2 font-mono text-xs">
                      {r.sis_user_id ?? <span className="text-amber-700">missing</span>}
                    </td>
                    <td className="px-3 py-2 font-mono text-xs">
                      {r.login_id ?? <span className="text-amber-700">missing</span>}
                    </td>
                    <td className="px-3 py-2 text-slate-700">
                      {r.section || <span className="text-slate-600">—</span>}
                    </td>
                    <td className="px-3 py-2">
                      {r.state === "active" ? (
                        <span className="text-slate-700">Active</span>
                      ) : (
                        <span className="text-slate-600">Inactive</span>
                      )}
                      {missing.length > 0 ? (
                        <span className="ml-2 text-xs text-amber-700">
                          no {missing.join("/")}
                        </span>
                      ) : null}
                    </td>
                    {isInstructor || canUpdateRoster ? (
                      <td className="px-3 py-2">
                        <div className="flex justify-end gap-1">
                          {canUpdateRoster && r.manually_added ? (
                            <Button
                              variant="secondary"
                              size="xs"
                              onClick={() => setEditingEnrollment(r)}
                            >
                              Edit
                            </Button>
                          ) : null}
                          {canUpdateRoster ? (
                            <Button
                              variant="danger"
                              size="xs"
                              onClick={() => setDeleteTarget({ kind: "student", enrollment: r })}
                            >
                              Delete
                            </Button>
                          ) : null}
                        </div>
                      </td>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollRegion>
              <div className="mt-3">
                <MatrixPagination
                  page={currentLearnerPage}
                  count={filteredLearnerRows.length}
                  itemLabel="learners"
                  onPageChange={setLearnerPage}
                />
              </div>
            </>
          )}
        </>
      )}

      {editingEnrollment && courseId ? (
        <EditStudentRosterDialog
          courseId={courseId}
          enrollment={editingEnrollment}
          onCancel={() => setEditingEnrollment(null)}
          onSaved={() => {
            setEditingEnrollment(null);
            setActionError(null);
            setAddSuccess("Manual student roster row updated.");
            void load();
          }}
        />
      ) : null}

      {editingStaffRow && courseId ? (
        <EditStaffRosterDialog
          courseId={courseId}
          row={editingStaffRow}
          onCancel={() => setEditingStaffRow(null)}
          onSaved={() => {
            setEditingStaffRow(null);
            setActionError(null);
            setAddSuccess("Staff roster row updated.");
            void load();
          }}
        />
      ) : null}

      {deleteTarget && courseId ? (
        <DeleteRosterPersonDialog
          courseId={courseId}
          target={deleteTarget}
          onCancel={() => setDeleteTarget(null)}
          onDeleted={(message) => {
            setDeleteTarget(null);
            setActionError(null);
            setAddSuccess(message);
            void load();
          }}
        />
      ) : null}

      {addDialogOpen && courseId ? (
        <ManualRosterAddDialog
          courseId={courseId}
          canAddStaff={isInstructor}
          onCancel={() => setAddDialogOpen(false)}
          onAdded={(result: ManualRosterAddResponse) => {
            setAddDialogOpen(false);
            setActionError(null);
            setAddSuccess(
              result.role === "student"
                ? "Manual student roster row added. No login account was created."
                : result.account_created
                  ? `${roleLabel(result.role)} added. A password-reset email was queued for the new account.`
                  : `${roleLabel(result.role)} added using the existing account.`,
            );
            void load();
          }}
        />
      ) : null}

      {isInstructor && courseId ? (
        <ObserverRosterPanel
          courseId={courseId}
          grants={observerGrants}
          activeStudents={active}
          onChanged={() => void load()}
          onMessage={(message) => {
            setActionError(null);
            setAddSuccess(message);
          }}
        />
      ) : null}

      {isInstructor && courseId ? (
        <CourseInvitePanel courseId={courseId} hasLms={hasLms} />
      ) : null}
      {canManageStudentJoins && courseId ? (
        <StudentRegistrationQueue
          courseId={courseId}
          enrollments={rows}
          timeZone={timeZone}
          hasLms={hasLms}
          onChanged={load}
          locationHash={location.hash}
          locationKey={location.key}
        />
      ) : null}
    </div>
  );
}
