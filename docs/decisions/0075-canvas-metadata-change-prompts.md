# ADR 0075: Canvas-metadata change prompts for code projects

- Status: Accepted.
- Source: User feature request (2026-11-29); PLAN.md §3 "Code projects" and §"LMS contract and sync behavior".
- Affected phases: Post-M6 enhancement; no phase gate changes.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Course metadata sync (`lms.course_metadata`) mirrors provider assignment
fields onto `lms.Assignment` rows but discarded the previous values, so
instructors had no signal when Canvas-side details changed after a code
project was configured from them. Project `open_at`/`due_at` are normally
prefilled from Canvas `unlock_at`/`due_at` at creation, and
`points_possible` drives the publish-total check — silent drift leaves
projects stale or unpublishable without explanation.

## Options considered

- **Auto-apply every change** — rejected: instructors deliberately set
  project dates/packages that may diverge from Canvas; silent overwrites
  would violate the "instructor settings win" convention used for course
  settings (ADR 0063).
- **Prompt per change with remembered decisions** — chosen: each changed
  field surfaces once per `(project, field)`; staff accept (dates) or
  dismiss per change, and the decision is bound to the provider value
  snapshot so it is not re-asked until Canvas changes again.
- **Warning-only for all fields** — rejected for dates: the mapped
  settings are directly applicable, so an explicit apply action is cheap
  and unambiguous.

## Decision

- Sync detects changes to `points_possible`, `unlock_at`, and `due_at`
  (the fields with project relevance) by comparing provider values to the
  stored `Assignment` row before upsert. `name` needs no prompt — the
  project display name derives from the assignment row and updates
  automatically; `published` has no project setting.
- A new `ProjectSyncPrompt` row per `(project, field)` records the latest
  provider value (`provider_value`), the prior provider value for context,
  and a `pending`/`accepted`/`dismissed` status. Prompts exist only for
  assignments with a linked `CodeProject`; exam-mapped assignments are
  unaffected.
- A later sync re-opens a decided prompt only when the provider value
  differs from the stored `provider_value` snapshot — i.e. Canvas changed
  again. Identical values never resurrect a decision.
- Staff (instructors and TAs, matching project-configuration rights)
  resolve prompts individually via
  `GET/POST /api/v1/courses/{id}/code-project-sync-prompts/`: `accept`
  copies the provider value onto `open_at`/`due_at` through the normal
  `update_project` path (schedule validation still applies);
  `points_possible` prompts are warnings only — `accept` is rejected and
  the UI links to the project page so staff can adjust test/criterion
  totals manually.
- Pending prompts render as a "Canvas changes to review" panel on the
  course Code Projects page and the course overview page; the staff
  course list shows a per-course badge (`pending_sync_prompt_count` on
  the course serializer) linking to the overview.

## Rationale

- Mirrors the established "provider suggests, instructor decides"
  pattern (OCR match suggestions, roster `needs_review` flags) rather
  than introducing silent mutation of instructor-owned settings.
- Binding decisions to the provider value — not to wall-clock time or
  sync count — exactly implements "don't re-ask unless Canvas changed
  again," including the case where staff later edits the project manually.
- Reusing `update_project` keeps schedule invariants (due after open),
  revision bumps, and audit behavior identical to manual edits.

## Consequences and tradeoffs

- One extra `Assignment` read per synced provider record (the pre-update
  fetch) — negligible next to provider pagination.
- Prompts for `points_possible` cannot be auto-resolved; staff must edit
  test/criterion points themselves, which is intentional because totals
  are authored configuration, not a mirrored setting.
- Accepting a date that violates `due_at > open_at` returns a validation
  error and leaves the prompt pending; staff resolve by editing the
  project or dismissing.
- Prompt rows accumulate per project/field (bounded by field count);
  decided rows are retained as decision history.
- Verification: `apps/projects/tests/test_sync_prompts.py`,
  `test_course_metadata_prompts_linked_project_changes` in
  `apps/lms/tests/test_sync.py`, and the CodeProjectsPage panel spec.
