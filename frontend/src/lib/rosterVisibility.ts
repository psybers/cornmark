import type { RosterEnrollment, StaffEnrollment } from "../api/client";

/**
 * Provider role transitions can leave active staff plus a stale/inactive
 * learner row for the same provider identity. Roster display treats the
 * current staff role as authoritative and suppresses that learner row;
 * overview counts use the same selector so linked counts and rows agree.
 */
export function visibleLearnerEnrollments(
  enrollments: RosterEnrollment[],
  staff: StaffEnrollment[],
): RosterEnrollment[] {
  const activeStaffIds = new Set(
    staff.filter((s) => s.state === "active").map((s) => s.provider_user_id),
  );
  return enrollments.filter((e) => !activeStaffIds.has(e.provider_user_id));
}
