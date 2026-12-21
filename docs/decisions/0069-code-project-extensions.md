# ADR 0069: Code-project extensions for students and groups

- Status: Accepted (implemented).
- Source: User request — instructors need to grant extensions on coding projects to specific users/groups from a course "Extensions" tab; an extension may be extra attempts and/or extra time.
- Affected phases: Phase 15–18 code-project surfaces (post-gate accommodation management).
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0135](0135-course-staff-action-policies.md) — extension create/edit/delete is controlled by the course extension-management policy; `instructors_only` remains the default.

## Context and problem

Code projects already enforce availability, attempt limits, cooldowns, and group submission scopes per project (ADR 0064). Real accommodations need per-recipient relief without changing the project for everyone: a student may need more attempts, a group may need a later deadline, and instructors need one course-level place to manage those grants. PLAN.md §3 required per-scope attempt/due enforcement but did not define recipient-specific extensions.

## Options considered

- **Extend the project fields directly** — rejected: `attempt_limit`/`due_at` are project-wide and would affect every learner.
- **Extra time as "additional hours"** — rejected after product discussion: an absolute new due date/time is unambiguous across timezones and avoids recomputing from the original deadline.
- **Target only roster enrollments** — rejected: grouped submissions share limits/deadlines, so a group-scoped grant is required for the ADR 0064 group path.
- **Course-wide extension rows detached from `CodeProject`** — rejected: eligibility, learner display, and staff review all key off the project/submission scope, so the grant must pin one project and one scope.

## Decision

- `ProjectExtension` belongs to one `CodeProject` and exactly one target: either a roster `Enrollment` (individual scope) or a `ProjectGroup` (group scope). It stores optional `extra_attempts` and/or `extended_due_at`; at least one grant is required.
- `extra_attempts` is additive to the project's `attempt_limit` for that scope only; an unlimited project remains unlimited. `extended_due_at` is an absolute deadline override — the effective deadline is the later of the project `due_at` and the extension value, so an extension can never shorten the schedule.
- Enforcement reuses the ADR 0064 submission scope: a learner in a group uses the group extension, while an ungrouped learner uses the enrollment extension. Extensions do not stack across targets or projects. New group grants require the project's `group_submissions` to be enabled (matching the groups API); grants created earlier survive a temporary disable and apply again if groups are re-enabled.
- Management is course-scoped for review convenience (`/api/v1/courses/<id>/code-project-extensions/`) but instructor-only for create/update/delete; TAs may list/view. The course page gains an Extensions tab.
- The create API accepts `target_type="learner"` in addition to the stored `student`/`group` kinds: it resolves to the student's *current* submission scope — their `ProjectGroup` when `group_submissions` is enabled and they belong to one, otherwise their `Enrollment`. The Extensions tab exposes only this student picker so instructors never have to know whether a learner is grouped; explicit `student`/`group` targets remain available to API callers.
- Mutations serialize on the `CodeProject` row lock shared with submission intake, and learner project lists report the effective attempt limit/due date plus `has_extension` for the caller's current scope.

## Rationale

Per-scope additive attempts and absolute later deadlines match how instructors actually grant accommodations and preserve the existing enforcement point (`check_eligibility`) instead of adding a parallel policy layer. Targeting the same enrollment-or-current-group scope as attempt limits avoids surprising splits where a grouped student silently uses an individual grant. Course-level listing matches the requested tab UX while keeping every grant anchored to a concrete project submission scope.

## Consequences and tradeoffs

- New `projects.ProjectExtension` model/migration (`0015`) with one-target, at-least-one-grant, and per-project target uniqueness constraints.
- `check_eligibility` now resolves the scope extension under the project lock; learner project discovery returns effective limits/due dates. Contract/OpenAPI and generated TypeScript types gain extension endpoints/types; the client exposes list/create/update/delete helpers.
- Group extensions are meaningful only while the member submits through that group; disabling `group_submissions` returns everyone to individual scope and new group grants are rejected until it is re-enabled. Existing groups remain valid targets so grants survive temporary disabling, and edits tolerate an `extended_due_at` that has since elapsed (the later-of resolution makes it a harmless no-op).
- Deleting an extension affects future eligibility only; already-accepted attempts keep immutable history. Editing grants revalidates the merged state under lock.
- Verification: focused backend pytest for API authz/validation/enforcement/learner payload, Ruff/mypy, Vitest/tsc/ESLint for the Extensions tab, OpenAPI regeneration.
