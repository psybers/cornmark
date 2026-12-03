# ADR 0055: Superuser-managed code-language availability

- Status: Accepted (implemented).
- Source: User request — language picker on project creation plus a
  superuser-only admin surface to see/manage available languages.
- Affected phases: P15 code projects.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0105](0105-code-project-language-change.md) — the enabled gate also applies to language changes on existing projects.

## Context and problem

ADR 0051 introduced a `ProjectLanguage` registry in code; adding a
language still requires shipping an adapter and (per ADR 0051 hooks)
a sandbox Dockerfile. Instructors need to choose a language when
creating a code project, and an operator needs a way to hide a
language from new projects without a deploy — e.g. while its sandbox
image is not yet built, or to retire a language.

## Options considered

- **Registry-only dropdown** — expose every registered language.
  Simplest, but offers languages with no deployed sandbox image and
  gives operators no kill switch.
- **Per-course language table** — configurable per course. Adds
  schema and UI complexity for a decision that is deployment-wide,
  not pedagogical.
- **Global DB-backed availability rows (chosen)** — a
  `ProjectLanguageConfig` row per registry name with `enabled` and an
  optional `label` override, edited only in Django admin by
  superusers. No rows are required for a language to work: the
  migration seeds `python` enabled, and missing rows are treated as
  enabled so newly registered languages appear automatically.

## Decision

`ProjectLanguageConfig` (apps.projects.models) holds `name`
(unique, must match a registered adapter — enforced by admin form
validation), `label` override, and `enabled`. Availability helpers in
`apps.projects.languages` (`enabled_language_names`,
`project_language_options`) gate the new-project surface only:

- `services.create_project` rejects a disabled/unknown language.
- `GET /api/v1/courses/{id}/code-languages/` returns enabled
  `{name, label}` options for the creation dropdown (course-scoped,
  same membership check as the rest of the project API).
- `CodeProject.language` is immutable, so disabling a language hides
  it from *new* projects while existing projects, pinned versions,
  and attempts keep resolving it — `languages.get_language` never
  consults the config table.

Admin access is restricted to `is_superuser` via a permission mixin;
staff without superuser get 403.

## Rationale

Availability is an operational/deployment concern, not per-course
configuration, so a single global table in Django admin is the
smallest mechanism that satisfies "see and manage" without adding a
React admin surface or per-course state. Keeping `get_language`
config-free preserves the immutability invariant from ADR 0051 and
means disabling can never strand existing submissions.

## Consequences and tradeoffs

- Adding a language still requires code (adapter + Dockerfile); the
  admin can only enable/configure languages that exist in the
  registry — a deliberate boundary stated by the requester.
- No config row ⇒ enabled, so registering an adapter exposes it
  everywhere immediately; operators must remember to add a disabled
  row *before* deploying a new language if it should stay hidden.
- Language `label` overrides apply only to the creation dropdown;
  other UI copy still uses the registry `label`.
