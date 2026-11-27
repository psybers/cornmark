# ADR 0064: Group submissions for code projects

- Status: Accepted
- Source: Product request — optional group submissions with a configurable
  maximum group size for code projects.
- Affected phases: Phase 16/17 code-project submission, review, and export
  surfaces.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Instructors need students to submit code projects as groups: several
learners share one submission, see each other's attempts, and receive the
same grade. The existing pipeline scopes everything per learner
(`CodeAttempt.enrollment`): attempt limits, cooldowns, attempt numbering,
idempotency keys, best-attempt selection, review rows, and Canvas export
rows are all per-enrollment. Group work must share those scopes without
breaking solo submissions or the per-member export contract (one Canvas
grade per learner).

## Options considered

- **Submission-scope indirection** — keep `CodeAttempt.enrollment` as the
  submitting member and add a nullable `group` FK; scope rules key off the
  group when present. Rejected alternative: a separate group-attempt table
  duplicating `CodeAttempt` — it would fork the execution, results,
  regrade, and export machinery for no benefit.
- **Membership as user accounts** — rejected: roster `Enrollment` rows are
  not login users, and group membership is a course-roster concept.
- **Grade per group entity** — rejected by product decision: grading and
  export fan the group score out to every member so each learner keeps an
  individual Canvas grade.
- **Membership frozen at first submission** — rejected: membership is
  changeable anytime by learners or staff; scope rules resolve membership
  at submission time under the project row lock.

## Decision

- `CodeProject` gains `group_submissions` (bool) and `group_max_size`
  (required ≥ 2 when enabled, DB `CheckConstraint` + service validation).
- `ProjectGroup` (per project) + `ProjectGroupMember` (member = roster
  `Enrollment`; unique per `(group, enrollment)` and `(project,
  enrollment)` — one group per student per project).
- `CodeAttempt.group` (nullable, `PROTECT`). Scope-aware uniqueness:
  `attempt_number`, `submission_key`, and the pending-checksum dedup index
  are unique per `(project, enrollment)` for solo attempts and per
  `(project, group)` for group attempts.
- Submission scope = the submitter's *current* group (resolved under the
  `CodeProject` row lock shared with membership mutations); otherwise the
  individual `(project, enrollment)` scope. Attempt limit, cooldown,
  numbering, and idempotency all apply per scope. Disabling
  `group_submissions` returns everyone to individual submissions; groups
  and their attempt history are retained.
- Any active roster student may be added — including learners without a
  login account (they cannot sign in, but staff/teammates can place them).
  The caller is always a member of their own group; any current member
  may add members and remove *other* members — self-removal is rejected,
  so a member leaves only when a teammate or staff removes them (a
  one-member group cannot dissolve itself from inside).
- Learner visibility: a learner sees their own attempts plus attempts of
  groups they currently belong to; attempts they personally submitted
  remain visible after leaving a group.
- Selection/review/export: best-attempt selection is per scope; a group
  selection fans out to current members ∪ enrollments that actually
  submitted the group's attempts (a leaver who submitted keeps the grade;
  a joiner who never participated does not). Membership changes bump
  `results_revision` so approvals/exports go stale.
- Staff endpoints (instructor and TA, matching the M5 broadening) list
  groups + roster, create groups, replace rosters, and delete groups that
  have no attempts (groups with attempts are emptied instead, preserving
  attempt attribution).

## Rationale

Keying scope off a nullable group FK reuses the entire attempt lifecycle
— eligibility locking, runner dispatch, results, regrade, review, and
export — instead of forking it. Resolving membership at submission time
under the existing project lock keeps limit/cooldown/idempotency races
serialized exactly as before. Fan-out at selection time (rather than
duplicating attempts per member) keeps one authoritative attempt per
submission while preserving the one-grade-per-learner export contract.

## Consequences and tradeoffs

- Group members share attempt limits and cooldowns; a solo submitter in
  the same project keeps an independent scope — intended, but staff should
  understand "attempts remaining" differs per learner.
- A member who leaves stops seeing the group's attempts (unless they
  submitted them) but a member who *submitted* before leaving still gets
  the group's grade via the submitter-union rule — asymmetric but
  deliberate: participation earns the shared result.
- `ProjectGroup` rows are never deleted once attempts reference them;
  emptying the roster is the supported "dissolve" path.
- Group membership is editable mid-flight; the pinned `group` on each
  attempt preserves history while summaries show the *current* roster.
- New API surface: learner `group/`, `group/members/`,
  `group/members/<id>/`; staff `groups/` CRUD. OpenAPI/types regenerated.
- Affected gates: Phase 16/17 submission/review/export evidence in
  `docs/PROGRESS.md`.
