# ADR 0131: Roster edit/delete and staff role overrides

- Status: Accepted.
- Source: User request and clarifications on 2026-12-14: roster people must be editable and deletable from the roster page; LMS-backed rows may be deleted even though sync can re-import them; provider-backed rows may receive a role override only; role changes are limited to instructor ↔ TA; deletion may hard-delete unused rows but must otherwise preserve history.
- Affected phases: Phase 1 authorization/account model; Phase 2 roster surfaces; downstream phases whose submissions, grading, groups, join requests, or audit history reference roster enrollments.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0135](0135-course-staff-action-policies.md) — learner enrollment edit/delete follows the course learner-roster update policy; staff/provider-staff administration remains instructor-only.

## Context and problem

ADR 0130 added instructor-entered roster rows but did not provide correction or removal paths. Typos, staff role changes, duplicate manual rows, and people who should no longer appear in the active roster otherwise require database administration. The roster page also displays provider-backed students and staff, so the management controls need explicit sync-ownership rules rather than pretending CornMark can write those people back to the LMS.

The product decision has three important boundaries. First, provider identity data remains owned by the LMS. Second, students are not converted into staff through roster editing: the only editable role transition is instructor ↔ TA. Third, deletion must not destroy grading, submission, grouping, join-request, or audit history merely because an instructor removes a person from the current roster.

## Options considered

- **Full local editing of LMS rows.** Rejected: provider sync owns provider-backed name, email/login ID, SIS ID, and enrollment state; local edits would be misleading and overwritten without a clear conflict model.
- **No management of LMS rows.** Rejected by the user: instructors need a local removal escape hatch even when a later sync may re-import the row.
- **Arbitrary student ↔ staff conversion.** Rejected by the user: role editing is limited to staff roles. Learner access and staff access remain distinct account/roster boundaries.
- **Always hard-delete roster rows.** Rejected: dependent submissions, grading state, group membership, join decisions, and audit history must survive.
- **Edit global staff login identity from a course roster.** Rejected: a course instructor must not rewrite another account's global email/profile or transfer identity implicitly. Course roster editing may change course membership role and course-scoped staff metadata only.
- **Bounded local roster management (chosen).** Manual learner rows are editable; LMS/provider identity fields are locked; staff roles are editable only within instructor/TA; deletion hard-deletes only dependency-free learner rows and otherwise deactivates them.

## Decision

- Course instructors may edit and delete roster people from the roster page. TAs and non-members cannot use these mutations.
- Manual student rows may edit `name`, `email`/login ID, and `sis_user_id`. These rows are CornMark-native, so editing them does not create a provider-sync conflict. Their role remains `student`; roster editing never converts a student into staff.
- Provider-backed student rows cannot be edited because every editable identity field is provider-owned and student ↔ staff conversion is disallowed. They can still be deleted locally.
- Course members may change role only between `instructor` and `ta`, subject to the existing final-instructor invariant. Manually added members may also edit their course-scoped `sis_user_id`. Staff account email and global display name are not editable through the roster; correcting a wrong account binding uses remove/re-add or normal account administration.
- Provider-reported staff roster rows that do not correspond to a course member may receive a local instructor/TA role override for display. This override does not itself grant CornMark access and may be overwritten by the next roster sync.
- Delete is local-only and never writes to the LMS:
  - a student enrollment with no dependent reverse records is hard-deleted; its `Student` row is also deleted when it has no remaining enrollments;
  - a student enrollment with any dependent submission, grading, exam-match, group, extension, quiz, project, join-request, or regrade-record reference is instead marked inactive, preserving history and removing active-roster/learner access;
  - course-member deletion retains the existing hard-delete membership behavior, final-instructor protection, and LMS re-grant tombstone, and atomically removes any provider-staff cache row linked by matching login email so the merged roster person is not half-deleted;
  - provider-staff cache rows without a course member may be deleted directly.
- LMS/provider-backed rows may reappear or have provider-owned values restored on a later roster sync. The local delete is an operational correction, not an LMS enrollment write.

## Rationale

This provides the requested operational control without weakening the ownership model established by ADR 0130. Provider data remains externally owned, manual native rows remain correctable, and role changes cannot cross the learner/staff account boundary. Conditional hard deletion satisfies the user's cleanup goal while append-only grading and submission history remains intact whenever the roster row has been used.

## Consequences and tradeoffs

- Roster deletion is intentionally local. Instructors must understand that an LMS-active person can reappear after sync; removing a matching CornMark membership still uses the existing tombstone that prevents provider sync from silently re-granting course access.
- Student hard deletion is available only for rows with no dependent records. Once any workflow references the enrollment, removal becomes deactivation. This preserves reproducibility of grading, exports, audit history, and learner join decisions.
- Staff account names/emails remain global identity data. A wrong staff email cannot be rewritten in place from the course roster; the safe correction is remove/re-add, which also ensures passwordless reset delivery goes to the intended account.
- Provider-only staff role overrides are display/cache state rather than access grants. Actual course access continues to require a `CourseMember` row.
- The API, generated contract, roster UI, and authorization/tests must make the manual/provider distinction visible rather than hiding why some fields are locked.
- Roster synchronization and roster mutations share a locking discipline: writers lock the course before roster child rows, and operations involving a shared provider student lock that student before enrollment rows. Sync locks present and reconciled-away provider students in provider-ID order before any enrollment writes, including reconciliation and cross-course identity propagation. This prevents parent/child lock-order deadlocks while keeping deletion and sync serialization explicit.
