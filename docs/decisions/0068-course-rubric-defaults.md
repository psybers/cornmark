# ADR 0068: Course rubric defaults for new leaf questions

- Status: Accepted (implemented).
- Source: User request — a "Rubric defaults" section on the course settings page that sets the default scoring method (additive/deductive/manual), "allow negative", and "allow over max" for new rubric-capable exam items; existing items keep their configuration.
- Affected phases: Phase 4 outline, Phase 5 rubric/publication readiness.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Rubric scoring configuration (`scoring_mode`, `manual_base`, `allow_negative`, `allow_over_max`) lives on leaf `Question` rows, not on individual `RubricEntry` items (ADR 0027). Instructors rebuilding similar exams in one course repeatedly choose the same scoring method and bounds policy for every leaf. CornMark needs course-level defaults without retroactively changing questions that already exist, and without letting a not-yet-leaf outline node trap rubric configuration that would become stranded if it later gained children (the leaf→parent guard from the stranded-config cleanup).

## Options considered

- **Store defaults on `Course` and copy them onto every new `Question`** — simple, but outline nodes are created before they are known to remain leaves. A section/parent created under non-additive defaults would look "configured" and be rejected when it later gained children.
- **Apply defaults lazily on first rubric read/write** — avoids the parent problem but cannot distinguish a brand-new leaf from an existing unconfigured leaf, so opening an old question's rubric would silently change it. Rejected: existing items must remain unchanged.
- **Apply defaults at creation and track inheritance explicitly** — chosen. `Question.rubric_defaults_inherited` marks values that came from the course defaults and have not been explicitly configured; explicit rubric-config writes and rubric copies clear the marker.

## Decision

- `Course` gains CornMark-owned `rubric_default_scoring_mode` (`additive`/`deductive`/`manual`), `rubric_default_allow_negative`, and `rubric_default_allow_over_max`, exposed on the existing course-settings GET/PATCH endpoint beside `anonymous_grading` (ADR 0063). These are not LMS overrides and are not reset by "Reset to LMS defaults".
- `create_question` initializes every new outline node's rubric fields from the course defaults and sets `rubric_defaults_inherited=True`. Existing rows keep `False` and their current values.
- The leaf→parent guard treats inherited-only configuration (marker set, no `manual_base`, no rubric entries) as not worth preserving, so a default-configured node can still become a parent. Any explicit `update_rubric_config`/`copy_rubric` write clears the marker and restores the normal guard.
- A course default of `manual` may create a leaf with `scoring_mode="manual"` and `manual_base=None`. Publication readiness and the rubric document treat manual leaves as ready only when a numeric base exists, and publish blockers name the missing base score. This keeps the existing manual invariant (manual requires a base and forbids entries) without inventing a course-level base score.

## Rationale

Copying at creation gives each new leaf a stable snapshot of the course defaults at that moment; later settings changes affect only subsequently created questions, matching "existing items don't get these." The inherited marker preserves the ADR 0027/stranded-config invariant for explicit instructor configuration while allowing default-valued nodes to organize into parents. Requiring a manual base at publish time reuses the existing `manual_base` validation instead of adding a second course-level numeric default.

## Consequences and tradeoffs

- Migrations: `courses.0013` adds three course columns; `assignments.0006` adds `Question.rubric_defaults_inherited`. No backfill is needed — existing questions are explicitly configured history (`False`) and keep current values.
- A node that inherits defaults, becomes a parent, and later becomes a leaf again keeps the values it inherited at creation; it does not re-read current course defaults.
- Manual-default courses produce publish-blocked leaves until instructors enter each leaf's base score; the outline/rubric UI surfaces this as a readiness blocker rather than failing only at publish.
- The settings API contract gains three fields; OpenAPI and generated TypeScript types are regenerated. The course settings page gains an instructor-editable "Rubric defaults" section and a TA read-only view.
- Verification: focused backend pytest for settings authz/semantics and outline/rubric defaults/readiness, strict mypy/Ruff, Vitest/tsc/ESLint for the settings UI.
