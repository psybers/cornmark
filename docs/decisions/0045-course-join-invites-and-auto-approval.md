# ADR 0045: Course join invites, per-course join requests, and roster-matched auto-approval

- Status: Accepted (product decision recorded in PLAN.md §3/§4/§8; implementation verified by the branch test suite).
- Source: [PLAN.md](../../PLAN.md) §1 (M5), §3 "Code projects — student identity and access", §4 security requirements, §6 Phase 14, §8 decision rows; [ADR 0038](0038-student-identity-and-learner-access.md).
- Affected phases: 14–18 (M5 code projects); amends the Phase 14 registration/approval surface.
- Supersedes: None (amends ADR 0038's singular-enrollment wording; ADR 0038 otherwise stands).
- Superseded by: None.
- Amended by: [ADR 0128](0128-ta-student-join-request-decisions.md) — course TAs share manual student join-request approve/reject/revoke authority; invite management and staff-membership administration remain instructor-only.

## Context and problem

ADR 0038 modeled student access as one `StudentRegistration` per email
that carried a single `enrollment` link, approved once by whichever
instructor acted first. That made one account usable in exactly one
course, forced every course's pending registrations into a single
shared queue visible to all instructors, and gave students no way to
indicate *which* course they wanted to join. Product direction
confirmed: students reuse one account across courses; each course's
instructors approve/reject/revoke for their course only; joining is
gated by per-course invite codes; and a course may opt into
auto-approval when roster data already identifies the student.

## Options considered

- **Course FK on `StudentRegistration` (one row per email×course)** —
  rejected: duplicates the credential claim per course, fragments one
  human's identity across rows, and makes "the account" ill-defined.
- **Separate link layer (`CourseJoinRequest`) under a per-email
  identity claim** — selected. `StudentRegistration` stays the
  per-email claim (credentials, claimed name, audit); access state
  lives on per-course join requests.
- **Auto-approve by claimed email/name inference generally** —
  rejected: violates ADR 0038's core invariant.
- **Auto-approve only on an exact roster match** — selected: when a
  course's invite is in `auto` mode, a join request approves
  immediately only if the registrant's claimed email matches
  **exactly one** active roster `Enrollment` in that course on
  `student.login_id` or `student.sis_user_id`; zero or multiple
  matches stay pending in the manual queue.

## Decision

- `StudentRegistration` is a per-email identity claim (one open row
  per email). `CourseJoinRequest` rows carry per-course
  pending/approved/rejected/revoked state, the approved
  `Enrollment` link, decider audit, and feed the existing
  `StudentRegistrationEvent` audit trail.
- `CourseInvite` provides one active reusable join code per course:
  instructors can view, rotate (old token dies), and disable it; the
  raw token is shown once and stored only as a SHA-256 hash. Invite
  lookup and join endpoints return uniform 404s so course existence
  is not leaked.
- Joining is invite-only for self-service: generic account creation
  remains allowed; authenticated learners enter a code on `/join` to
  request additional courses. Pending queues are course-scoped.
- Revoke deactivates the learner `User` only when no approved join
  requests remain; per-course revoke leaves other courses' access
  intact. Rejected/revoked requests do not block a fresh request for
  the same course.
- **Auto-approve relaxation (explicit ADR 0038 amendment):** a course
  invite in `auto` mode approves a join request without instructor
  action only on the exactly-one-active-roster-match rule above.
  This is inference by explicit rule, authorized here and in PLAN.md;
  it must not be extended (no name matching, no partial matching, no
  cross-course matching) without a new decision. Every auto-approval
  writes an audit event recording the match basis, and instructors
  retain the per-course revoke path.

## Rationale

The link layer matches the product semantics (one account, N
independent course decisions) while preserving ADR 0038's invariant
that a human with course authority binds the login to a roster
identity — except where the course explicitly opts into the narrow,
audited roster-match shortcut. Course-scoped queues also fix the
prior cross-course visibility of pending registrations. Invite codes
answer "which course does this student want" without exposing course
discovery.

## Consequences and tradeoffs

- **Security/authorization:** auto-approve trades a human identity
  check for a roster-data match: anyone who knows a classmate's
  institutional login/SIS ID could claim it and be auto-linked.
  Mitigations: per-course opt-in, exactly-one-match requirement,
  audit events recording the match basis, and instructor revoke.
  Institutions whose `login_id` is not email-shaped simply fall back
  to manual approval.
- **Data integrity:** uniqueness is enforced by partial constraints
  (one open join request per registration×course; one approved link
  per enrollment); transitions reuse the audited service layer and
  admin guards.
- **Verification:** tests cover per-course approve/reject isolation,
  multi-course account reuse, revoke-with-surviving-links,
  auto-approve match/no-match/ambiguous paths, invite
  rotate/disable, uniform-404 enumeration resistance, and
  concurrency on the unique constraints.
- **Operations:** instructors gain invite-code management on the
  roster page; auto-approved links appear in the decided list for
  spot-checking.
- **Documentation:** PLAN.md §3/§4/§6/§8 amended; AGENTS.md security
  note updated to reference this ADR.
