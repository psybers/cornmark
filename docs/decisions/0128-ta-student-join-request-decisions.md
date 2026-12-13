# ADR 0128: TA student join-request decisions

- Status: Accepted.
- Source: User decision on 2026-12-13 — TAs should help manage the course roster for students only: they may approve, reject, or revoke students requesting to join through invites, but may not manage TAs or instructors.
- Affected phases: Phase 14 student onboarding and course roster authorization; no staff-membership, invite-management, exam-ingestion/matching, review-approval, generic job-management, or LMS-export permission is widened.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0038](0038-student-identity-and-learner-access.md) and [ADR 0045](0045-course-join-invites-and-auto-approval.md) by broadening the human decision role for student join requests from instructors only to course instructors and TAs.

## Context and problem

Course join requests are the student-only approval queue for self-registered learners. Each request is course-scoped and, for manual approval, must be linked to a student `Enrollment` in that course (or to the CornMark-native student enrollment created on a disconnected course). Before this decision, only instructors could list or decide that queue, even though TAs already carry substantial instructional responsibility and can read the roster.

That restriction made routine student onboarding depend entirely on instructors. It did not protect staff administration: join requests cannot add or modify `CourseMember` rows, cannot link to provider staff `StaffEnrollment` rows, and do not create instructor/TA authority. Invite creation, rotation, disabling, and approval-mode management are separate instructor-only operations.

## Options considered

- **Keep student join-request decisions instructor-only** — rejected for this product policy because it prevents TAs from helping with ordinary student roster administration without adding a meaningful staff-privilege boundary.
- **Allow instructors and TAs to approve, reject, and revoke student join requests** — chosen. The queue is explicitly student-only and course-scoped.
- **Broaden course-membership or invite management to TAs** — rejected. Adding/removing/changing instructor or TA members and managing the invite code remain instructor-only.

No additional implementation was evaluated; the user decision directly selected the permission boundary above.

## Decision

Course instructors and TAs may list, approve, reject, and revoke student join requests for courses where they are members. Approval still requires an explicit student roster-enrollment choice where a provider roster exists, except for the narrow auto-approval rule in ADR 0045/0110; claimed identity is never used by itself to infer the link.

TAs must not gain authority over instructors or other TAs. Course-membership create/update/delete, role changes, final-instructor protection, invite creation/rotation/disable/mode changes, roster-change acknowledgment, exam ingestion/matching, generic job management, review approval, and LMS grade export remain under their existing permission rules. Unrelated users remain unauthorized and receive the existing hidden-course response.

## Rationale

Join-request decisions are student roster administration, not staff membership administration. The endpoint operates on `CourseJoinRequest` and student `Enrollment` records; it cannot grant a CornMark staff role or mutate the provider staff roster. Sharing this workload with TAs matches their instructional role while preserving the stronger boundary around who controls staff access and course invite policy.

## Consequences and tradeoffs

- A TA can approve a student into the course, reject a pending request, or revoke a student's approved access. These actions are audited with the acting staff member as decider.
- A mistaken or malicious TA could disrupt a student's access, but the action is visible, audited, course-scoped, and reversible through a later join/approval workflow. This is consistent with the trust already placed in TAs for grading and feedback release.
- Regression tests must cover TA list/approve/reject/revoke success, continued non-member rejection, and unchanged TA inability to manage instructor/TA membership or invites.
- Documentation must distinguish student join-request management from instructor-only staff-membership and invite management.
