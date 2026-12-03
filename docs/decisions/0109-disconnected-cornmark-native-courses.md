# ADR 0109: Disconnected CornMark-native courses

- Status: Accepted (implementation in progress on branch
  `feat/disconnected-courses`).
- Source: User request — instructors should be able to create courses
  (and assignments) without LMS/LTI so they can stay disconnected;
  scoping confirmed with the user before implementation.
- Affected phases: P02 course/LMS sync surfaces, P14–P18 student
  onboarding, all assignment-type phases (exams, quizzes, code
  projects, PDF assignments).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Every course previously entered CornMark through an LMS sync or an LTI
1.3 launch, so `Course.lms_connection` was effectively always set in
practice even though the column was already nullable and the UI already
rendered a "Not linked to an LMS" state. Instructors who do not use an
LMS — or who want a CornMark-only space — had no way to create a course.

The blocker was not course creation itself but the learner model: every
`Enrollment` hangs off a provider `Student`, whose `connection` FK to
`LmsConnection` was required, and join-request approval (ADR 0038)
required the instructor to pick a roster `Enrollment` — a row that can
only come from provider roster sync or an LTI launch.

User-approved scope:

- Learners join disconnected courses by invite code only (the existing
  `CourseJoinRequest` flow; no roster import, no LTI).
- Only non-learner accounts may create courses; the creator becomes the
  course instructor.
- All existing assignment types must work in a disconnected course.

## Options considered

- **Provider-less `Student`/`Enrollment` rows (chosen).** Make
  `Student.connection` nullable and mint a CornMark-native student per
  login user (`provider_user_id = "native-<user id>"`) when a join
  request is approved without a roster pick. Every downstream surface —
  quizzes, code projects, PDF assignments, exam matching, anonymous
  grading ids, gradebook views — already keys off `Enrollment`, so they
  work unchanged.
- **Separate native-roster tables.** Duplicate the enrollment concept
  for disconnected courses. Rejected: every grading/attempt/matching
  query would need a union or branch, doubling the surface for no
  behavioral difference.
- **Fake `LmsConnection` rows.** Give disconnected courses a sentinel
  connection so existing constraints hold. Rejected: sync, export, and
  provider code paths would treat the sentinel as real and attempt LMS
  calls; NULL already means "no LMS" throughout the schema.

## Decision

- `POST /api/v1/courses/` creates a course for any authenticated
  non-learner account; the creator becomes its instructor. The course
  has `lms_connection=NULL`, `external_course_id=NULL`, and no provider
  identity. Display fields (including the name, via `name_override`)
  are stored as instructor overrides so a later provider sync cannot
  silently replace them.
- `Student.connection` is nullable. Join-request approval accepts an
  omitted `enrollment_id` **only** when `course.lms_connection_id is
  None`; the service then find-or-creates the learner's native
  `Student` (`connection=None`, generated `native-` provider key,
  `login_id` = claimed email for display/search) and an active
  `Enrollment` in that course. LMS-linked courses still require an
  explicit roster enrollment — the ADR 0038 never-infer rule is
  unchanged there. The Django admin join-request workflow supports the
  same blank-enrollment approval for disconnected courses.
- Auto-approve invites (`approval_mode=AUTO`) can never match on a
  disconnected course: `_auto_match_enrollment` only counts
  provider-roster-backed enrollments (`student__connection` set),
  because a native student's `login_id` is the self-asserted claimed
  email — matching it would let a claim approve itself. The UI does not
  offer auto-approve for disconnected courses.
- Revoking an approved join request deactivates its native `Enrollment`
  (when no other approved link references it): unlike provider courses,
  there is no external roster to keep the row active, so revoked learners
  leave active-roster surfaces such as exam-match candidates. Re-approval
  reactivates the same row via `_native_enrollment`.
- `create_unlinked_assignment` accepts courses that are LTI-linked
  **or** have no LMS connection; credentialed-connection courses still
  must link a real provider assignment.
- `require_roster_synced` (exam template/scan-batch gate) is skipped for
  courses with no `lms_connection`; their roster is built from approved
  join requests. Once a course gains a connection (e.g. via LTI bind),
  the gate re-engages until the first roster sync.
- Roster sync reconciliation is already scoped by
  `student__connection`, so native enrollments are never marked
  inactive; a later LTI bind sets `lms_connection` on the same course
  and upgrades it normally.
- Grade export and submission import remain disabled for disconnected
  courses (no connection → no export identity, matching existing
  `lms_linked`/`connection is None` guards).

## Rationale

The nullable-connection model already existed (`Course.lms_connection`
nullable, "Not linked to an LMS" UI state), and every learner-facing and
grading surface resolves through `Enrollment`, so native enrollment
rows give disconnected courses the full product surface with minimal
new machinery. Scoping native approval to `lms_connection_id IS NULL`
keeps the ADR 0038 identity-inference prohibition intact for every
course that actually has a provider roster to pick from.

## Consequences and tradeoffs

- Disconnected courses support quizzes, code projects, PDF assignments,
  and uploaded-scan exams (roster built via join approvals); only LMS
  sync, submission import, and grade export are unavailable until the
  course is linked.
- `Student.connection=NULL` rows are invisible to connection-scoped
  queries by construction; the partial unique constraint
  `unique_native_student_provider_id` dedupes them because Postgres
  treats NULL connections as distinct in the provider-scoped constraint.
- Auto-approve invites can never fire on a disconnected course (no
  provider roster exists to supply match evidence); instructors use
  manual approval, and the invite UI reflects that.
- An instructor who later LTI-links a manual course gets roster sync
  scoped to the new connection only; native students are untouched but
  also receive no provider identity unless they launch via LTI.
- Account-enumeration, throttling, and CSRF rules for registration/join
  are unchanged; course creation itself is an ordinary authenticated
  POST behind the existing session/CSRF stack.
