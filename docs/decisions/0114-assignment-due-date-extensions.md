# ADR 0114: Due-date extensions for PDF assignments and quizzes

- Status: Accepted.
- Source: PLAN.md assignment-window rules; ADR 0069 (code-project extensions); user-directed scope for unified accommodation support.
- Affected phases: PDF-assignment submission window (P22+), quiz attempt window (P25+), course Extensions surface.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0136](0136-course-staff-action-policies.md) — extension create/edit/delete is controlled by the course extension-management policy; `instructors_only` remains the default. Quiz extra-time ownership and optional grant components are amended by [ADR 0138](0138-quiz-extension-extra-time.md).

> **ADR 0138 amendment:** the quiz-specific statements below that describe quiz extensions as due-date-only and quiz extra time as a separate attempt-scoped grant are historical. Quiz extensions now own optional extra timed-attempt minutes and/or the extended due date, with at least one grant required. The PDF-assignment portions of this ADR remain unchanged.

## Context and problem

Code projects already support per-scope extensions (ADR 0069): extra attempts
plus an absolute `extended_due_at` override, targeting one roster student or
one project group. PDF assignments and quizzes had no equivalent, so
instructors could not grant a later deadline to an individual learner on
those assignment types. Quizzes additionally already support per-attempt
extra time on timed quizzes (ADRs 0112/0113), which is attempt-scoped rather
than student-scoped.

## Options considered

- **Generalize `ProjectExtension`** into a polymorphic assignment-extension
  model covering all three types. Rejected: project extensions carry
  `extra_attempts` and project-specific scope semantics; a nullable
  assignment FK plus per-type fields would complicate the shipped model,
  migrations, and enforcement for little gain.
- **Parallel per-domain models** (`PdfAssignmentExtension`,
  `QuizExtension`) mirroring the project extension service/document shape.
  Selected: each domain keeps its own invariants, enforcement points, and
  migrations while sharing the same API conventions (instructor writes,
  instructor+TA reads, target document, `effective_due_at` reporting).
- **Extend quiz extra time into a scope-based grant** that covers both
  deadline and time-limit accommodations. Deferred: per-attempt extra time
  already covers the timed-quiz accommodation with reopen/revoke semantics;
  scope-based quiz extensions only move the due date.

## Decision

Add `PdfAssignmentExtension` and `QuizExtension` models with course-level
list/create/detail endpoints (`.../pdf-assignment-extensions/`,
`.../quiz-extensions/`). Both grant a single absolute `extended_due_at`
deadline override; there is no attempt-count grant on these domains.

- PDF targets mirror projects: enrollment XOR `PdfAssignmentGroup`, so a
  grouped learner's extension applies to the whole group. Quiz targets are
  enrollment-only because quizzes have no submission groups.
- `extended_due_at` must be later than the assignment's effective due date
  and in the future; the assignment must have a due date to extend. Updates
  validate only newly supplied values. Effective due is
  `max(base due, extended_due_at)` — extensions can never shorten the
  window.
- Enforcement is server-side at every window check: PDF upload admission,
  learner submission documents, quiz attempt creation/writability, the
  attempt deadline clamp, and learner quiz/attempt documents all resolve
  the extension-aware effective due for the learner's current scope.
- The course Extensions page lists and manages all three extension kinds;
  writes remain instructor-only, reads instructor+TA.

## Rationale

Per-domain models preserve each domain's scope rules (PDF groups vs. quiz
enrollment-only) without weakening the shipped project-extension contract.
Scope-resolved effective-due lookups reuse the same pattern as
`projects.extensions`, so enforcement stays a single additional query per
request or a batched map for lists.

## Consequences and tradeoffs

- Instructors manage all accommodations from one Extensions page, but the
  three kinds remain separate tables/endpoints — a future unified view is
  possible without a data migration.
- Quiz extra time (per-attempt, timed quizzes only) and quiz due-date
  extensions (per-learner) compose: the deadline clamp uses the
  extension-aware due, then extra time may still push a timed attempt past
  it for that attempt only.
- PDF extensions apply to the whole submission group when the learner is
  grouped, matching project-extension scope rules; changing group
  membership changes which extension applies. Learner group-membership
  writes are not gated on the submission window (pre-existing behavior,
  same as code projects): a member who joins a group between the base due
  date and the group's extended due inherits that deadline. This is
  accepted — the extension was granted to the group scope, and membership
  is learner-managed anyway.
- No audit trail beyond `created_by`/`created_at`/`updated_at`, matching
  the project-extension precedent.
