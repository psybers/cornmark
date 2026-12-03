# ADR 0105: Code-project language change before submissions

- Status: Accepted (implemented).
- Source: User request — allow instructors to change a code project's
  programming language, but only while the project has no submissions;
  warn that all tests are deleted and require explicit confirmation.
- Affected phases: P15 code projects.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0051](0051-language-abstraction-for-code-projects.md) —
  `CodeProject.language` is no longer fixed at creation; the pinning
  guarantee moves to published `ProjectVersion` snapshots and retained
  attempts. [ADR 0055](0055-superuser-managed-code-language-availability.md)
  — the enabled-language gate now also applies to language *changes*,
  not only creation.

## Context and problem

`CodeProject.language` was documented as immutable after creation
(ADR 0051): published `ProjectVersion` snapshots and retained attempts
pin the runtime they were authored against, so the draft field was
never allowed to move. Instructors occasionally pick the wrong language
at creation (or before any student work exists) and previously had to
delete and recreate the project — losing its configuration and any
draft tests — or live with the wrong runtime.

Tests (`ProjectTest` sources, structured cases, `target_function`,
matchers) are authored per language, and `required_packages` is
validated against language-specific dependency policy, so neither can
carry across a language change.

## Options considered

- **Keep language immutable; delete/recreate the project** — the
  status quo. Safe but destroys schedule/settings history and forces
  re-authoring everything for a pre-submission mistake.
- **Allow change only when the project has zero tests** — safest data
  rule, but blocks the common case (a project scaffolded with tests
  before the instructor notices the wrong language).
- **Allow change with no submissions; delete draft tests on confirm
  (chosen)** — matches the existing `can_delete`/`delete_project`
  submission rule, keeps manual criteria and schedule/settings, and
  makes the destructive part (test deletion) an explicit confirmed
  step rather than silent data loss.

## Decision

`PATCH /api/v1/courses/{id}/code-projects/{id}/` accepts optional
`language` and `confirm_language_change` fields, handled by
`services.update_project` under the project row lock:

- The target must be a registered language that is enabled per
  `ProjectLanguageConfig` (same gate as creation, ADR 0055).
- If the project has any `CodeAttempt` (any state — submissions pin
  their version's language), the change is refused with 409, mirroring
  `delete_project`.
- If the project is published (`active_version` set), the change is
  also refused with 409: submission intake validates uploads against
  `project.language` while attempts execute the pinned snapshot's
  language, so changing under a live version would split the two.
  Instructors unpublish first (versions remain as history); the
  attempts rule still applies afterwards.
- If draft tests exist and `confirm_language_change` is not true, the
  change is refused with a `language` field validation error; with the
  flag, all `ProjectTest` rows are deleted in the same transaction.
  Manual criteria, schedule, limits, and group settings are retained.
- `required_packages` resets to empty on a language change (old
  manifests are language-specific and often invalid); an explicit
  `required_packages` edit in the same PATCH is validated against the
  *new* language and kept.
- Submitting the current language is a no-op — no test deletion, no
  confirmation required.
- The project document exposes `can_change_language` /
  `language_change_blocker` alongside `can_delete` /
  `delete_blocker`.

Published `ProjectVersion` snapshots are untouched: they keep the
language they were published under. Because intake/execution would
desync under a live version, the change additionally requires the
project to be unpublished (draft state) — after unpublishing, the next
publish snapshots the new language.

## Rationale

The submission boundary is the same integrity line `delete_project`
already draws: once attempts exist, language is effectively pinned by
evidence. Before that point the only language-bound artifacts are
draft tests and the dependency manifest, both of which are cheap to
re-author and are deleted/reset rather than migrated (test cases are
language-specific source/expressions with no meaningful translation).
Requiring `confirm_language_change` server-side — not just a UI
prompt — prevents an accidental PATCH from wiping tests.

## Consequences and tradeoffs

- Instructors regain a pre-submission escape hatch without recreating
  the project; post-submission the rule is unchanged.
- Test deletion is irreversible for draft tests; the API requires an
  explicit flag and the UI shows a warning naming the test count.
- `required_packages` must be re-entered after a language change
  (deliberate — cross-language manifests are meaningless).
- Disabling a language in admin now also prevents moving projects
  *onto* it, while projects already on it keep working.
- Published projects must be unpublished before a language change;
  previously published versions remain runnable history under the old
  language.
- Affects `services.update_project`, `ProjectUpdateSerializer`,
  `project_document`, the project settings UI, and the P15 gate
  (documented in docs/PROGRESS.md).
