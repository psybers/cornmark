# ADR 0038: Student identity model and learner access policy for code projects

- Status: Accepted (product decision recorded in PLAN.md §8; implementation not yet verified).
- Source: [PLAN.md](../../PLAN.md) §1 (M5), §3 "Code projects — student identity and access", §4 security requirements, §5 code-projects UI contract, §6 Phase 14, §8 decision rows; [ADR 0003](0003-authentication-strategy.md); [ARCHITECTURE.md](../../ARCHITECTURE.md) authorization section.
- Affected phases: 14–18 (M5 code projects); Phase 14 gate (P14-GATE) implements the model.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0125](0125-matched-work-learner-exam-visibility.md) — exam summaries are exposed only for the learner's active matched exam work, with feedback release controlled separately; [ADR 0128](0128-ta-student-join-request-decisions.md) — course TAs share student join-request decision authority while staff-membership administration remains instructor-only; [ADR 0130](0130-manual-roster-additions-and-staff-account-creation.md) — course instructors may manually add staff with passwordless account creation, while instructor-created student accounts remain prohibited.

## Context and problem

M5 adds a course-scoped Python code-project workflow in which students
— people who are not staff and, until now, never held login accounts —
submit work for grading. PLAN.md's standing rule (and ADR 0003) is that
only the Django superadmin creates login users, there is no signup, and
Canvas roster learners never become users. Code projects require a
deliberate, bounded exception: students must be able to register
themselves, but access must remain instructor-gated and must not weaken
exam authorization.

## Options considered

- **Keep superadmin-only account creation** — rejected by PLAN.md §8:
  confirmed decision is student self-registration for code projects.
- **Instructor-created student accounts** — rejected: PLAN.md keeps
  student accounts on a separate approval workflow rather than the
  staff path. Instructors could not create users when this decision
  was recorded; ADR 0130 later added only a staff-account exception
  and did not permit instructor-created student accounts.
- **Self-registration with email verification** — rejected: PLAN.md
  explicitly confirms registration *without* email verification, with
  out-of-band identity verification performed by the instructor at
  approval time.
- **Self-registration plus explicit instructor approval linked to a
  roster enrollment** — selected. PLAN.md §8 records this as the
  confirmed product decision.

## Decision

Students may self-register for code projects without email
verification, through a CSRF-protected, throttled endpoint with uniform
anti-enumeration responses and Django framework-managed password
hashing. Each registration is a `StudentRegistration` record with
pending/approved/rejected/revoked states and audit entries. An approved
registration grants access only after an instructor explicitly approves
it **and** links the login to a specific course roster enrollment. The
link is never inferred from claimed email or name; identity is verified
out of band by the instructor because the plan cannot guarantee
identity without a separate verification process.

Approved learner accounts receive a distinct access policy: scoped
querysets limited to their linked enrollment's course, code-project
data, and (per the amendment below) read-only exam-mapped assignment
summaries, no staff/superadmin privileges, and no implicit course
access.
Exam authorization, membership management, and Canvas export
permissions are unchanged — student accounts are managed through the
approval workflow, not the superadmin-only path, and TAs cannot
self-promote.

## Rationale

This is the confirmed product decision in PLAN.md §8 and implements the
least-privilege reading of PLAN.md §3/§4: the registration surface is
open but grants nothing until a human with course authority binds the
account to a known roster identity. Anti-enumeration and throttling
address the unauthenticated attack surface; the roster-enrollment link
preserves the existing invariant that provider roster learners remain
separate from login users until an explicit, audited act connects them.

## Consequences and tradeoffs

- **Security/authorization:** a new unauthenticated write path exists
  (registration); it must be throttled, CSRF-protected, and free of
  account-enumeration signals. Approval is the only path to learner
  access; revocation must take effect on subsequent requests. Approved
  learners still cannot reach staff surfaces or other courses.
- **Data integrity:** registration state transitions and approval/
  roster-link actions are audited; uniqueness and concurrency
  protections prevent duplicate links and races between approval and
  enrollment changes.
- **Verification:** Phase 14 gate requires end-to-end
  registration → approval → linked-enrollment flow plus rejection,
  revocation, duplicate-registration, concurrency, account-enumeration,
  and privilege-escalation tests, with the exam authorization
  regression suite unchanged.
- **Operations:** instructors gain an approval workload; support
  procedures for rejected/revoked registrations belong in operational
  docs when implemented.
- **Documentation:** ARCHITECTURE.md, TESTING.md, and DEVELOPMENT.md
  are amended in the same change (this task) to record the exception
  and learner access policy. AGENTS.md still states "only the Django
  superadmin creates users"; PLAN.md governs and the contradiction is
  flagged for amendment when Phase 14 implementation lands.

## Amendment (learner exam summaries)

Approved learners may additionally read a minimal summary of
exam-mapped assignments in their approved courses — name, points
possible, due date, and release state — via the learner-scoped
coursework endpoints (`/api/v1/learner/courses/…`) only when the
learner has active matched exam work (narrowed by ADR 0125).
This is read-only metadata for the learner course page; exam
authorization for grading, review, matching, and export remains
unchanged, and no staff surfaces or other courses are exposed.
