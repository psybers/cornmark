# ADR 0065: Course-level anonymous grading with per-enrollment identifiers

- Status: Accepted (implemented).
- Source: User request — a course settings toggle for "anonymous
  grading". When enabled, staff views show a random per-student
  identifier (four characters, a space, four characters; letters or
  digits) instead of the learner's real name; student-facing views
  always show the real name.
- Affected phases: Course shell / grading surfaces (P02–P04 area).
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md deferred anonymous grading. Instructors asked for a way to
reduce bias in grading by hiding learner names on staff surfaces
(rosters, exam packets, grading matrices, answer groups, project
submissions, export details) while keeping real names visible to the
students themselves (learner-facing views, student self-registration,
join requests). The anonymization must be stable per course — the same
learner keeps the same identifier across all staff surfaces — and must
not leak through search, stored snapshots, or audit fields.

## Options considered

- **Hide names only in the frontend** — rejected: the API would still
  ship real names to staff browsers, and search/export paths would
  remain inconsistent. Python owns authoritative rules.
- **Random identifier generated per request** — rejected: the
  identifier must be stable so staff can recognize the same learner
  across packets, groups, and grading sessions.
- **Stored `anon_id` on `Enrollment`, resolved server-side** —
  chosen. `Enrollment.anon_id` (format `XXXX XXXX`, 8 chars from
  `A–Z0–9`, generated with `secrets.choice` at creation and backfilled
  per course by migration `0013`) is unique per course via a
  conditional `UniqueConstraint(course, anon_id)`. `Enrollment.
  display_name` returns `anon_id` when `course.anonymous_grading` is
  on and an `anon_id` exists, else `student.name`; every staff-facing
  serializer/dict producer
  reads `display_name`, so resolution stays in one place.
- **Real-name snapshots kept as audit record** — chosen. Stored
  `student_name` fields on grading results and project export items
  keep the real name (written at save/export time); read paths resolve
  through the enrollment's `display_name` with the snapshot as
  fallback when the enrollment link is gone.

## Decision

- `Course.anonymous_grading` is a BooleanField (default `False`), a
  plain CornMark toggle — not LMS-backed, not overridable by sync —
  exposed on `GET/PATCH /api/v1/courses/{id}/settings/` alongside the
  ADR 0063 fields. Instructors only (same authz as the rest of the
  settings write).
- `Enrollment.anon_id` is generated for every enrollment regardless of
  the toggle (cheap, avoids a flag day when the setting is enabled) and
  backfilled by migration `0013` with a per-course retry loop on
  collision. The `(course, anon_id)` unique constraint is conditional
  on `anon_id != ""` so unenrolled/legacy rows stay unconstrained.
- Staff-facing name sources (`JoinRequestEnrollmentSerializer`,
  exam packet/match serializers,
  answer-group member/recognition serializers, and the dict producers
  in grading/grouping/projects services plus project submissions and
  export reads) emit `enrollment.display_name`. Packet-list `q`
  search matches **only** `anon_id` when the setting is on — matching
  real names would be a deanonymization oracle (a grader who knows a
  name could look up the identifier). **Exception (user request):**
  the course roster page always shows real names and searches by them —
  it is the staff identity reference for *who* is enrolled; grading
  surfaces remain anonymized. Provider/SIS/login ID columns
  remain visible and searchable on the roster; they are direct
  identifiers whose display is unchanged by this decision (instructors
  need them for matching workflows). Querysets gained
  `enrollment__course` in `select_related`/`prefetch_related` so
  `display_name` stays N+1-free.
- Learner-facing surfaces (student views of own work, join requests,
  self-registration flows) keep `student.name`.
- Export CSV/detail payloads show the display name; the stored
  `student_name` audit snapshot is unchanged and is only the fallback
  when the enrollment was deleted.

## Rationale

Resolving the display name on the model keeps every current and future
staff surface consistent without per-endpoint conditionals, and keeps
real names out of staff API payloads entirely when the setting is on.
Generating `anon_id` eagerly means toggling the setting never requires
a data migration or backfill window. Keeping real names in audit
snapshots preserves the integrity record (who was actually graded)
without exposing them on staff screens.

## Consequences and tradeoffs

- Migrations `0012` (course flag) and `0013` (enrollment `anon_id` +
  constraint + backfill) touch `courses_course` and `lms_enrollment`;
  the backfill retries on the rare per-course collision.
- Staff can no longer see real names on *grading* surfaces when the
  setting is on — the roster page excepted (user-requested: it is the
  identity reference). Toggling off restores names instantly since
  nothing is overwritten.
- `anon_id` is not a secret — it is visible to staff and stable — but
  it is only 8 chars, so it is an identifier, not authentication.
- Direct identifiers (provider user ID, SIS ID, login ID) remain
  visible on staff surfaces and in join-request approval payloads —
  instructors need them to verify claimed identity, and the join
  approval workflow inherently shows the claimed registration name
  next to the enrollment. This ADR anonymizes *display names* only;
  suppressing ID columns is a separate product decision.
- Review CSV row order sorts by the displayed name so real-name
  alphabetical ordering cannot leak through row position.
- Any new staff-facing name field must use `display_name`; reviewer
  guidance and the ADR make this the contract. LMS sync, exam
  matching, and admin `__str__` correctly keep real names.
- Verification: backend tests for `anon_id` generation/format,
  per-course uniqueness, `display_name` toggle behavior, settings
  API round-trip, serializer coverage; frontend settings-page toggle
  test; OpenAPI/TS drift check.
