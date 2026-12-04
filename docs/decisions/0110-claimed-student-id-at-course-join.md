# ADR 0110: Claimed student ID at course join

- Status: Accepted (implementation on branch `join-student-id`).
- Source: User request — learners should provide their institutional
  student ID when joining a course; confirmed scope: required on every
  join (anonymous and authenticated), feeds the ADR 0045 auto-approve
  roster match, shown to instructors in the join queue, stored as the
  native student's `sis_user_id` for exam matching on disconnected
  courses (ADR 0109), and optionally collected at standalone
  registration to pre-fill the join form.
- Affected phases: P14 student onboarding/join approvals, P02 roster
  surfaces, exam matching on native enrollments (ADR 0109).
- Supersedes: None.
- Superseded by: None.

## Context and problem

The join-request flow (ADR 0038, amended by ADR 0045) verifies a
learner's claimed identity only by email and name. Instructors
reconcile claims against the provider roster by hand, and the ADR 0045
auto-approve rule matches on `login_id`/SIS user ID equality with the
claimed *email* — but many institutions put the student ID in the SIS
user ID field rather than the login ID, so legitimate roster members
whose claimed email does not equal either identifier could never
auto-approve.

On disconnected courses (ADR 0109) there is no provider roster at all:
the native `Student` row created at approval stored the claimed email
as its identifier, which is useless for exam packet matching — exam
matching indexes `sis_user_id`/`login_id` against provider-side
identifiers.

## Options considered

- **Reuse the claimed email as the student ID (rejected).** Email is
  already collected and proven only as a claim; it is not the
  institutional identifier the roster/exam pipelines key on.
- **Require instructor entry of the ID post-approval (rejected).** Adds
  a manual step for every join and leaves the auto-approve path unable
  to use the stronger identifier at decision time.
- **Collect a self-asserted student ID at join (chosen).** Mirrors the
  existing claimed-identity model: the value is a claim, never trusted
  for authorization by itself, and only becomes meaningful through the
  same roster-match or instructor-decision paths that already govern
  email/name claims.

## Decision

- `StudentRegistration.student_id` and `CourseJoinRequest.student_id`
  store the self-asserted institutional student ID (CharField,
  blank allowed on the registration claim; required non-empty on every
  public join submission).
- The join endpoint requires `student_id` on both paths: anonymous
  joiners submit it with their registration credentials, and
  authenticated learners submit it alongside their session identity.
  Standalone `/register` accepts it as optional; when present it
  pre-fills the join form via the learner registration endpoint.
- Auto-approve (ADR 0045) extends its single-match rule: exactly one
  active provider-roster enrollment in the invited course whose
  `login_id` **or** `sis_user_id` equals the claimed email **or** the
  claimed student ID. Zero or ambiguous matches — including a split
  where email points at one enrollment and the ID at another — fall
  back to the manual queue. Native enrollments remain excluded as match
  evidence (self-asserted values cannot approve themselves).
- The instructor join-request queue displays the claimed student ID
  next to the claimed name and email, in both pending and decided
  lists; Django admin exposes the field for review/edit.
- On approval of a disconnected-course join, the claimed student ID
  becomes the native student's `sis_user_id`, giving exam packet
  matching a stable institutional identifier (`login_id` keeps the
  learner's email as before). The native `Student` row is shared
  across the learner's disconnected courses, so the latest non-empty
  approved claim wins — the same refresh rule `name`/`login_id` already
  follow; an empty value never wipes a stored ID.
- The claim-level `StudentRegistration.student_id` syncs to the latest
  proven value on each join (session or password proof); a pending
  request's resubmission with a corrected ID updates the row and
  re-runs auto-matching.

## Rationale

The student ID is the identifier institutions actually publish on
rosters and print on exam materials, so it is the right claim to feed
both instructor review and automated matching. Keeping it a claim —
required for submission but never sufficient for access — preserves
the ADR 0038/0045 trust model: nothing is inferred from self-asserted
values except the narrow, audited, single-match roster rule.

## Consequences and tradeoffs

- Auto-approve coverage improves for institutions whose SIS user IDs
  are student numbers rather than emails, without weakening the
  uniqueness requirement.
- Learners must know their institutional ID to join; the copy directs
  them to the ID their instructor verifies against the roster.
- The student ID is direct student PII handled like the existing
  claimed name/email: stored on claim/request rows, shown only to that
  course's instructors and admins, never logged. The standing
  no-real-identifiers rule still applies to tests, fixtures, docs, and
  commits — synthetic IDs only.
- A learner could claim a wrong ID; manual review sees it beside the
  roster link picker, and auto-approve still requires the roster row
  to exist and match exactly once.
- Native-course exam matching gains a real identifier where previously
  only the claimed email existed; exams matched by `sis_user_id`/
  `login_id` can now resolve native students.
- Affected docs: PLAN.md §3 learner-access bullets, this ADR index,
  `docs/PROGRESS.md`.
