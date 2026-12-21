# ADR 0130: Manual roster additions and course-staff account creation

- Status: Accepted.
- Source: User request and clarification on 2026-12-13: course staff must be able to add students, TAs, or instructors manually from the roster page using name, role, email/login ID, and optional SIS ID; the user explicitly chose instructor-created staff accounts and manual student rows on both LMS-linked and disconnected courses, visibly marked as manual.
- Affected phases: Phase 1 authorization/account model amendment; Phase 2 roster surfaces; all downstream phases that consume `Enrollment` or `CourseMember`.
- Supersedes: the account-creation portion of [0003](0003-authentication-strategy.md) only.
- Superseded by: None.
- Amended by: [ADR 0131](0131-roster-edit-delete-and-staff-role-overrides.md) — adds bounded edit/delete management while preserving provider ownership and the learner/staff boundary; [ADR 0135](0135-course-staff-action-policies.md) — manual learner-row additions follow the course learner-roster update policy; manual instructor/TA additions and account creation remain instructor-only.

## Context and problem

CornMark originally allowed only the Django superadmin to create login users. Instructors could grant course access only to pre-existing users, while students entered the roster through provider sync or learner join approval. That left instructors unable to correct or seed a roster manually, especially in disconnected courses and in operational situations where a TA/instructor account did not yet exist.

The requested interaction is intentionally small: one roster-page form collects a display name, course role (`student`, `instructor`, or `ta`), email/login ID, and optional SIS ID. It does not collect a password. The design must preserve the existing distinctions that learner roster records are not login users, staff access is course-scoped, LMS roster sync owns provider rows only, and student-login linking is never inferred from claimed identity.

## Options considered

- **Existing accounts only for staff.** Rejected by the user: the feature must be able to create staff login accounts.
- **Provider-owned roster rows for manual people.** Rejected: provider sync reconciliation owns connection-scoped rows and could overwrite or deactivate manually entered data. Manual rows must be explicitly CornMark-native.
- **Create learner login accounts when adding students.** Rejected: the existing learner boundary says roster records are not login users. Students still obtain login access only through the self-registration and per-course join approval workflow.
- **CornMark-native manual roster rows plus course-staff account creation (chosen).** Students become manual `Student`/`Enrollment` rows; instructors/TAs become `CourseMember` rows backed by a new or existing active login account.

## Decision

- Course instructors may use a course-scoped manual-roster endpoint to add a student, TA, or instructor. TAs and non-members cannot use it. The endpoint accepts exactly the requested transport fields: `name`, `role`, `email` (the login ID), and optional `sis_user_id`.
- A manual student creates a CornMark-native `Student` (`connection=NULL`, generated opaque `manual-…` provider key, `manually_added=True`) and an active `Enrollment` in the course. This is roster data only: no login user, registration claim, or course join approval is created. The same normalized email/login ID may not be duplicated on another roster row in that course; an inactive manual row is reactivated and updated instead.
- Manual student rows are allowed in disconnected and LMS-linked courses. They are outside provider roster-sync reconciliation because they have no connection, are never auto-approve evidence, and are exposed in the API/UI as manually added. If a learner later self-registers, staff must explicitly choose that enrollment during join approval; no email/name/SIS inference is added.
- A manual instructor/TA creates or reuses a login `User` with the normalized email and then creates the course `CourseMember` atomically. New users receive an unusable password and a queued password-reset email through the existing recoverable reset-delivery mechanism; no password is requested from or visible to the instructor. Existing active accounts keep their existing profile name and receive no reset email. Inactive existing accounts are rejected rather than silently granting unusable membership. Accounts that already back learner self-registration access are rejected too: staff-membership paths must not turn a learner login into course staff.
- The supplied name initializes only a newly created account's first/last-name fields. It never rewrites an existing account's global profile. The optional SIS ID is course-scoped staff metadata on the new `CourseMember`; it is not global account identity. Manual memberships are marked `manually_added=True` for display.
- Public signup remains unavailable. Django superadmins retain full account administration, but are no longer the only path by which ordinary course-staff login accounts can come into existence.

## Rationale

This gives instructors the requested operational control while keeping authority boundaries explicit. Manual students remain ordinary enrollments, so exam matching, grading, groups, extensions, and review continue to key off one roster model. Manual staff access remains a `CourseMember`, preserving final-instructor protection and course-scoped authorization. Using the existing password-reset queue avoids inventing credential handoff or storing a staff-chosen password. Marking manual rows makes sync ownership visible and avoids mistaking instructor-entered data for provider-verified roster state.

## Consequences and tradeoffs

- Instructors can now cause account-creation emails to be sent for staff roles. The endpoint is authenticated, course-instructor-only, CSRF-protected, and uses passwordless creation plus the existing signed reset flow; it is not a public account-enumeration or signup surface.
- A later LMS roster sync can import a provider representation of the same person alongside the manual row. The UI's manual marker makes the provenance visible; automatic merging is deliberately out of scope because identity inference is unsafe.
- Manual student rows have no learner access until a separate approved join request explicitly links them. On disconnected courses the approval UI must allow choosing an existing active roster row instead of always creating another native row.
- Manual additions are not provider-verified and do not create/update LMS enrollments. They are local CornMark grading/roster data and cannot be exported as new LMS people. Export batches may audit a complete manual learner as an item, but the per-write eligibility recheck terminates that item as `NOT_SENT` before any provider call; gradebook-import CSV output omits connectionless/manual people rather than emitting local generated keys as Canvas IDs.
- The account-creation rule in PLAN.md, ARCHITECTURE.md, DEVELOPMENT.md, TESTING.md, AGENTS.md, operational docs, and ADR 0003 — plus the learner-boundary cross-reference in ADR 0038 — must be amended in the implementing change. Historical progress entries remain evidence of the prior rule rather than current requirements.
